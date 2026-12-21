# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""S3 wrapper — all boto3 interactions. Tools never call boto3 directly."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from botocore.exceptions import ClientError

from core import config
from core.errors import build_error, S3_ERROR

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=50)

# Error codes meaning the client's credentials are stale. They come either from S3
# itself or from the AssumeRole call botocore makes when it refreshes a role
# profile whose source credentials have since been replaced.
_EXPIRED_CREDENTIAL_CODES = frozenset({"ExpiredToken", "ExpiredTokenException", "TokenRefreshRequired"})


def s3_failure(error: Exception) -> str:
    """A client-safe description of an S3 or credentials failure: the error code only, never ARNs or keys.

    The full error is logged on the server."""
    logger.warning("S3 request failed: %s", error)
    code = getattr(error, "response", {}).get("Error", {}).get("Code") if hasattr(error, "response") else None
    code = code or type(error).__name__
    return (f"S3 request failed ({code}). Check the server's credentials and its read access to the data lake; "
            "the server log has the details.")


def _is_expired_credentials(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") in _EXPIRED_CREDENTIAL_CODES


def _with_fresh_credentials(operation):
    """Run operation(client). On an expired-credentials error, rebuild the client and retry once.

    Rebuilding re-reads ~/.aws/credentials, so a long-running server recovers after
    a credential refresh without a restart. If the credentials on disk are also
    expired, the second attempt raises and the caller sees the original error type.
    """
    client = config.get_s3_client()
    try:
        return operation(client)
    except ClientError as e:
        if not _is_expired_credentials(e):
            raise
        # Logs only the AWS error code of an expired-credentials error; no secret is logged.
        logger.warning("S3 credentials expired (%s); rebuilding client and retrying once", e.response["Error"]["Code"])  # nosemgrep: python-logger-credential-disclosure
        config.reset_s3_client(stale_client=client)
        return operation(config.get_s3_client())


def list_prefixes(prefix: str, delimiter: str = "/") -> list[str]:
    """List common prefixes under an S3 prefix (like listing subdirectories)."""
    def op(client):
        prefixes = []
        kwargs = {"Bucket": config.DATALAKE_BUCKET, "Prefix": prefix, "Delimiter": delimiter}
        while True:
            resp = client.list_objects_v2(**kwargs)
            for cp in resp.get("CommonPrefixes", []):
                prefixes.append(cp["Prefix"])
            if not resp.get("IsTruncated"):
                break
            kwargs["ContinuationToken"] = resp["NextContinuationToken"]
        return prefixes
    return _with_fresh_credentials(op)


def list_keys(prefix: str, start_after: str | None = None, max_keys: int | None = None) -> list[str]:
    """List all object keys under an S3 prefix, optionally starting after a key."""
    def op(client):
        keys = []
        kwargs = {"Bucket": config.DATALAKE_BUCKET, "Prefix": prefix}
        if start_after:
            kwargs["StartAfter"] = start_after
        while True:
            resp = client.list_objects_v2(**kwargs)
            for obj in resp.get("Contents", []):
                keys.append(obj["Key"])
                if max_keys and len(keys) >= max_keys:
                    return keys
            if not resp.get("IsTruncated"):
                break
            kwargs["ContinuationToken"] = resp["NextContinuationToken"]
        return keys
    return _with_fresh_credentials(op)


def get_json(key: str) -> dict | None:
    """Fetch an S3 object and parse as JSON. Returns None on 404."""
    def op(client):
        try:
            resp = client.get_object(Bucket=config.DATALAKE_BUCKET, Key=key)
            body = resp["Body"].read()
            return json.loads(body)
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("NoSuchKey", "404"):
                return None
            raise
    return _with_fresh_credentials(op)


def _fetch_one(key: str) -> tuple[str, dict | None]:
    """Fetch a single key — used as the parallel worker."""
    return key, get_json(key)


def parallel_get_json(keys: list[str]) -> dict[str, dict]:
    """Fetch multiple S3 objects in parallel. Returns {key: parsed_json} for non-404 results."""
    if not keys:
        return {}
    results = {}
    futures = {_executor.submit(_fetch_one, k): k for k in keys}
    for future in as_completed(futures):
        try:
            key, data = future.result()
            if data is not None:
                results[key] = data
        except ClientError as e:
            logger.warning("S3 error fetching %s: %s", futures[future], e)
        except Exception:
            logger.exception("Unexpected error fetching %s", futures[future])
    return results


def list_objects(prefix: str) -> list[dict]:
    """Every object under prefix with its fingerprint: [{key, etag, size, last_modified}]."""
    def op(client):
        out = []
        kwargs = {"Bucket": config.DATALAKE_BUCKET, "Prefix": prefix}
        while True:
            resp = client.list_objects_v2(**kwargs)
            for obj in resp.get("Contents", []):
                lm = obj.get("LastModified")
                out.append({"key": obj["Key"], "etag": (obj.get("ETag") or "").strip('"'),
                            "size": int(obj.get("Size") or 0),
                            "last_modified": lm.isoformat() if hasattr(lm, "isoformat") else str(lm or "")})
            if not resp.get("IsTruncated"):
                break
            kwargs["ContinuationToken"] = resp["NextContinuationToken"]
        return out
    return _with_fresh_credentials(op)


class ObjectChanged(Exception):
    """The object no longer matches the fingerprint it was listed with (replaced or deleted)."""


def get_json_if_match(key: str, etag: str | None) -> dict | None:
    """GET and parse an object only if it still has `etag`. None on 404; ObjectChanged on mismatch."""
    def op(client):
        kwargs = {"Bucket": config.DATALAKE_BUCKET, "Key": key}
        if etag:
            kwargs["IfMatch"] = f'"{etag}"'
        try:
            resp = client.get_object(**kwargs)
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("NoSuchKey", "404"):
                return None
            if code in ("PreconditionFailed", "412"):
                raise ObjectChanged(key) from e
            raise
        got = (resp.get("ETag") or "").strip('"')
        body = resp["Body"].read()
        if etag and got and got != etag:
            raise ObjectChanged(key)
        return json.loads(body)
    return _with_fresh_credentials(op)


def parallel_get_json_checked(items: list[tuple[str, str | None]]) -> tuple[dict[str, dict], dict[str, str]]:
    """Fetch [(key, etag)] in parallel. Returns ({key: data}, {key: failure_reason}).

    failure_reason: "missing" (deleted since listing), "changed" (replaced since listing),
    "error" (S3 or JSON error).
    """
    results, failures = {}, {}
    if not items:
        return results, failures
    futures = {_executor.submit(get_json_if_match, k, e): k for k, e in items}
    for future in as_completed(futures):
        key = futures[future]
        try:
            data = future.result()
            if data is None:
                failures[key] = "missing"
            else:
                results[key] = data
        except ObjectChanged:
            failures[key] = "changed"
        except Exception as e:      # noqa: BLE001 - reported per object, never fails the whole call
            logger.warning("Error fetching %s: %s", key, e)
            failures[key] = "error"
    return results, failures


def list_keys_across_partitions(partition_prefixes: list[str], sort_order: str = "desc") -> list[str]:
    """List keys across multiple partition prefixes, merged and sorted."""
    all_keys = []
    for pp in partition_prefixes:
        all_keys.extend(list_keys(pp))
    all_keys.sort(reverse=(sort_order == "desc"))
    return all_keys


def check_bucket_access() -> tuple[bool, str]:
    """Quick check that we can list objects in the bucket. Returns (accessible, error_msg)."""
    def op(client):
        client.list_objects_v2(
            Bucket=config.DATALAKE_BUCKET,
            Prefix=f"{config.DATALAKE_PREFIX}manifests/workload=",
            MaxKeys=1,
        )
    try:
        _with_fresh_credentials(op)
        return True, ""
    except ClientError as e:
        return False, str(e)
    except Exception as e:
        return False, str(e)
