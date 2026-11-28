# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Cursor management — load, validate, delete, source_id derivation."""

import hashlib
import json
import logging
from datetime import datetime, timezone

from botocore.exceptions import ClientError

log = logging.getLogger("logserv-cw-connector")


class CursorConflictError(Exception):
    """Raised when an If-Match or If-None-Match CAS write fails (412/409)."""
    pass


def derive_source_id(bucket, prefix):
    raw = f"{bucket}/{prefix}"
    short_hash = hashlib.sha256(raw.encode()).hexdigest()[:12]
    return f"{bucket}_{prefix}_{short_hash}"


def _cursor_key(ws_prefix, source_id):
    return f"{ws_prefix}/cursors/cursor-{source_id}.json"


def _is_precondition_or_conflict(code):
    return code in ("PreconditionFailed", "412", "ConditionalRequestConflict", "409")


def load_cursor(ws_s3, ws_bucket, ws_prefix, source_id):
    """Load cursor and return (cursor_data, etag) or (None, None)."""
    key = _cursor_key(ws_prefix, source_id)
    try:
        resp = ws_s3.get_object(Bucket=ws_bucket, Key=key)
        data = json.loads(resp["Body"].read().decode("utf-8"))
        etag = resp.get("ETag")
        return data, etag
    except ClientError as e:
        if e.response["Error"]["Code"] == "NoSuchKey":
            return None, None
        raise


def validate_cursor(cursor, bucket, prefix):
    if not cursor:
        return
    cb = cursor.get("source_bucket", "")
    cp = cursor.get("source_prefix", "")
    if cb != bucket or cp != prefix:
        raise RuntimeError(
            f"Source path changed (cursor has s3://{cb}/{cp}, "
            f"config has s3://{bucket}/{prefix}). "
            f"Cursor is invalid. Use --reset-cursor to start fresh."
        )


def delete_cursor(ws_s3, ws_bucket, ws_prefix, source_id):
    key = _cursor_key(ws_prefix, source_id)
    try:
        ws_s3.delete_object(Bucket=ws_bucket, Key=key)
        log.info("Cursor deleted: s3://%s/%s", ws_bucket, key)
    except ClientError:
        log.warning("Failed to delete cursor: s3://%s/%s", ws_bucket, key)


def delete_all_cursors(ws_s3, ws_bucket, ws_prefix):
    prefix = f"{ws_prefix}/cursors/"
    paginator = ws_s3.get_paginator("list_objects_v2")
    deleted = 0
    for page in paginator.paginate(Bucket=ws_bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            ws_s3.delete_object(Bucket=ws_bucket, Key=obj["Key"])
            deleted += 1
    log.info("Deleted %d cursor(s) from s3://%s/%s", deleted, ws_bucket, prefix)
    return deleted


def build_cursor_data(source_id, bucket, prefix, mode, last_modified_after,
                      files_processed, records_accepted, records_skipped_pre_creation,
                      failed_keys, last_run_utc, status="complete", checkpoint_utc=None):
    data = {
        "source_id": source_id,
        "source_bucket": bucket,
        "source_prefix": prefix,
        "mode": mode,
        "last_modified_after": last_modified_after,
        "last_run_utc": last_run_utc,
        "files_processed": files_processed,
        "records_accepted": records_accepted,
        "records_skipped_pre_creation": records_skipped_pre_creation,
        "failed_keys": failed_keys,
        "status": status,
    }
    if checkpoint_utc is not None:
        data["checkpoint_utc"] = checkpoint_utc
    return data


def _put_cursor_cas(ws_s3, ws_bucket, ws_prefix, source_id, cursor_data, etag=None):
    """Write cursor with CAS. etag set → IfMatch; etag None → IfNoneMatch='*'. Returns new ETag."""
    key = _cursor_key(ws_prefix, source_id)
    body = json.dumps(cursor_data, indent=2, default=str)
    kwargs = {"Bucket": ws_bucket, "Key": key, "Body": body.encode("utf-8")}
    if etag:
        kwargs["IfMatch"] = etag
    else:
        kwargs["IfNoneMatch"] = "*"
    try:
        resp = ws_s3.put_object(**kwargs)
        log.info("Cursor written: s3://%s/%s", ws_bucket, key)
        return resp.get("ETag")
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if _is_precondition_or_conflict(code):
            if etag:
                msg = f"Cursor CAS conflict on s3://{ws_bucket}/{key} — another run has taken over"
            else:
                msg = f"Cursor already exists at s3://{ws_bucket}/{key} — another run created it"
            raise CursorConflictError(msg) from e
        raise


def flush_checkpoint(ws_s3, ws_bucket, ws_prefix, source_id, source_bucket, source_prefix,
                     watermark, failed_keys, etag, now_utc,
                     files_processed=0, records_accepted=0, records_skipped_pre_creation=0):
    """Write cursor mid-run with status=interrupted. Returns new ETag."""
    cursor_data = build_cursor_data(
        source_id=source_id,
        bucket=source_bucket,
        prefix=source_prefix,
        mode="live",
        last_modified_after=watermark,
        files_processed=files_processed,
        records_accepted=records_accepted,
        records_skipped_pre_creation=records_skipped_pre_creation,
        failed_keys=failed_keys,
        last_run_utc=now_utc,
        status="interrupted",
        checkpoint_utc=now_utc,
    )
    return _put_cursor_cas(ws_s3, ws_bucket, ws_prefix, source_id, cursor_data, etag)


def finalize_cursor(ws_s3, ws_bucket, ws_prefix, source_id, source_bucket, source_prefix,
                    watermark, failed_keys, files_processed, records_accepted,
                    records_skipped_pre_creation, etag, now_utc):
    """Write final cursor with status=complete. Returns new ETag."""
    cursor_data = build_cursor_data(
        source_id=source_id,
        bucket=source_bucket,
        prefix=source_prefix,
        mode="live",
        last_modified_after=watermark,
        files_processed=files_processed,
        records_accepted=records_accepted,
        records_skipped_pre_creation=records_skipped_pre_creation,
        failed_keys=failed_keys,
        last_run_utc=now_utc,
        status="complete",
    )
    return _put_cursor_cas(ws_s3, ws_bucket, ws_prefix, source_id, cursor_data, etag)


def update_failed_keys(existing_failed, new_failed_keys, succeeded_keys, max_retries):
    """Merge failed keys: increment counts for new failures, remove succeeded, drop exhausted."""
    by_key = {fk["key"]: fk for fk in (existing_failed or [])}

    for k in succeeded_keys:
        by_key.pop(k, None)

    for k, last_modified in new_failed_keys:
        if k in by_key:
            by_key[k]["fail_count"] += 1
        else:
            by_key[k] = {"key": k, "last_modified": str(last_modified), "fail_count": 1}

    result = []
    for fk in by_key.values():
        if fk["fail_count"] > max_retries:
            log.warning("Permanently skipping %s after %d failures", fk["key"], fk["fail_count"])
        else:
            result.append(fk)

    return result
