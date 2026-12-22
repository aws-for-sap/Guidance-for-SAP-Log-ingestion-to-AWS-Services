# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""S3 conditional-write lock — one lock per source, cross-tier."""

import dataclasses
import json
import logging
import time
from datetime import datetime, timezone

from botocore.exceptions import ClientError

log = logging.getLogger("logserv-cw-connector")


class LockLostError(Exception):
    """Raised when this run no longer owns the source lock."""


@dataclasses.dataclass
class LockHandle:
    ws_bucket: str
    lock_key: str
    owner_id: str
    etag: str
    acquired_body: dict = dataclasses.field(default_factory=dict)
    last_refresh_monotonic: float = 0.0


def _lock_key(ws_prefix, source_id):
    return f"{ws_prefix}/locks/{source_id}.lock"


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lock_body(owner_id, host_tier):
    now = _now_iso()
    return {
        "owner_id": owner_id,
        "host_tier": host_tier,
        "acquired_at": now,
        "heartbeat_at": now,
    }


def _parse_lock(body_bytes):
    """Return the lock as a dict. Raises ValueError when the body is not a lock."""
    data = json.loads(body_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("lock body is not a JSON object")
    return data


def _is_stale(lock_data, stale_ttl_seconds):
    hb = lock_data.get("heartbeat_at", lock_data.get("acquired_at"))
    if not hb:
        return True
    try:
        hb_dt = datetime.fromisoformat(hb.replace("Z", "+00:00"))
        if hb_dt.tzinfo is None:
            hb_dt = hb_dt.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - hb_dt).total_seconds()
    except (ValueError, TypeError, AttributeError):
        log.warning("Lock has an invalid timestamp — treating as stale")
        return True
    return age > stale_ttl_seconds


def _is_precondition_or_conflict(code):
    return code in ("PreconditionFailed", "412", "ConditionalRequestConflict", "409")


def acquire(ws_s3, ws_bucket, ws_prefix, source_id, owner_id, host_tier,
            stale_ttl_seconds=1200):
    """Try to acquire the lock. Returns LockHandle on success, None if already held."""
    key = _lock_key(ws_prefix, source_id)
    body_dict = _lock_body(owner_id, host_tier)
    body = json.dumps(body_dict)
    now_mono = time.monotonic()

    try:
        resp = ws_s3.put_object(
            Bucket=ws_bucket, Key=key, Body=body.encode("utf-8"),
            IfNoneMatch="*",
        )
        etag = resp.get("ETag")
        log.info("Lock acquired: s3://%s/%s (owner=%s)", ws_bucket, key, owner_id)
        return LockHandle(ws_bucket=ws_bucket, lock_key=key,
                          owner_id=owner_id, etag=etag,
                          acquired_body=body_dict,
                          last_refresh_monotonic=now_mono)
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if not _is_precondition_or_conflict(code):
            raise

    # Lock exists — read it and keep the ETag
    try:
        resp = ws_s3.get_object(Bucket=ws_bucket, Key=key)
        raw_body = resp["Body"].read()
        stale_etag = resp.get("ETag")
    except ClientError:
        log.warning("Lock exists but unreadable — treating as held")
        return None

    try:
        lock_data = _parse_lock(raw_body)
    except ValueError:
        # Corrupt lock file (not JSON, not UTF-8, or not an object): take it over.
        log.warning("Lock file is corrupt — treating as stale and replacing it")
        lock_data = {}

    if not _is_stale(lock_data, stale_ttl_seconds):
        log.info("Lock held by %s (fresh) — already-running", lock_data.get("owner_id"))
        return None

    # Stale — conditional takeover
    log.warning("Lock stale (owner=%s) — taking over", lock_data.get("owner_id"))
    try:
        ws_s3.delete_object(Bucket=ws_bucket, Key=key, IfMatch=stale_etag)
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if _is_precondition_or_conflict(code):
            log.info("Lock takeover raced — another runner won")
            return None
        if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
            pass  # already gone, continue to create
        else:
            raise

    try:
        resp = ws_s3.put_object(
            Bucket=ws_bucket, Key=key, Body=body.encode("utf-8"),
            IfNoneMatch="*",
        )
        etag = resp.get("ETag")
        log.info("Lock taken over: s3://%s/%s (owner=%s)", ws_bucket, key, owner_id)
        return LockHandle(ws_bucket=ws_bucket, lock_key=key,
                          owner_id=owner_id, etag=etag,
                          acquired_body=body_dict,
                          last_refresh_monotonic=now_mono)
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if _is_precondition_or_conflict(code):
            log.info("Lock takeover raced — another runner won")
            return None
        raise


def refresh(ws_s3, handle):
    """Refresh heartbeat_at with a conditional PUT. May raise LockLostError."""
    if handle is None:
        return handle
    body_dict = dict(handle.acquired_body)
    body_dict["heartbeat_at"] = _now_iso()
    body = json.dumps(body_dict)
    try:
        resp = ws_s3.put_object(
            Bucket=handle.ws_bucket, Key=handle.lock_key,
            Body=body.encode("utf-8"), IfMatch=handle.etag,
        )
        handle.etag = resp.get("ETag")
        handle.last_refresh_monotonic = time.monotonic()
        return handle
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if _is_precondition_or_conflict(code) or code in ("NoSuchKey", "404"):
            raise LockLostError(f"Lock lost during refresh: {code}")
        # Transient error — warn but don't raise
        log.warning("Lock refresh failed (will retry): %s", e)
        return handle


def release(ws_s3, handle):
    """Release the lock with a conditional delete. Best-effort — never raises."""
    if handle is None:
        return
    try:
        ws_s3.delete_object(Bucket=handle.ws_bucket, Key=handle.lock_key,
                            IfMatch=handle.etag)
        log.info("Lock released: s3://%s/%s", handle.ws_bucket, handle.lock_key)
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if _is_precondition_or_conflict(code) or code in ("NoSuchKey", "404"):
            log.info("Lock no longer ours — skipping release")
        else:
            log.warning("Lock release failed (will expire via TTL): %s", e)
