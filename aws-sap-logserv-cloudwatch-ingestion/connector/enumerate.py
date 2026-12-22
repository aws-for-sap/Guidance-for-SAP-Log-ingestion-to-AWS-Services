# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""S3 object enumeration with BFS folder discovery."""

import logging
import re
from datetime import timedelta

from botocore.exceptions import ClientError

log = logging.getLogger("logserv-cw-connector")

PROGRESS = 60

# head_object error codes that mean the object is gone.
MISSING_OBJECT_CODES = ("NoSuchKey", "404", "NotFound")


def log_progress(msg, *args):
    log.log(PROGRESS, msg, *args)


def fmt_elapsed(t0):
    import time
    elapsed = int(time.monotonic() - t0)
    h, remainder = divmod(elapsed, 3600)
    m, s = divmod(remainder, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def is_year_folder(name):
    return re.fullmatch(r"\d{4}", name) is not None


def discover_subfolders(s3, bucket, prefix):
    subfolders = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix, Delimiter="/"):
        for cp in page.get("CommonPrefixes", []):
            subfolders.append(cp["Prefix"])
    return subfolders


def enumerate_s3_objects(s3, bucket, prefix, start_dt, end_dt, max_files, t0,
                         cursor=None, file_extensions=(".json",)):
    """Enumerate S3 objects filtered by LastModified datetime range.

    start_dt/end_dt are timezone-aware UTC datetimes. Objects are included when
    start_dt <= LastModified < end_dt (start-inclusive, end-exclusive).
    Day-prefixes (YYYY/MM/DD) are derived from the date range.

    Returns list of (key, last_modified) tuples and total_bytes.
    When cursor is provided, skips objects with LastModified <= cursor.last_modified_after.
    Also includes cursor.failed_keys for retry regardless of timestamp.
    """
    start_date = start_dt.date()
    end_date = end_dt.date()
    results = []
    total_bytes = 0
    cursor_cutoff = None
    retry_keys = set()

    if cursor:
        lma = cursor.get("last_modified_after")
        if lma:
            from datetime import datetime, timezone
            if isinstance(lma, str):
                cursor_cutoff = datetime.fromisoformat(lma.replace("Z", "+00:00"))
            else:
                cursor_cutoff = lma
        for fk in cursor.get("failed_keys", []):
            retry_keys.add(fk["key"])

    if not prefix.endswith("/"):
        prefix += "/"

    queue = [prefix]
    folders_explored = 0

    while queue:
        if max_files and len(results) >= max_files:
            break

        current = queue.pop(0)
        folders_explored += 1
        log_progress("Exploring: %s", current)

        files_before = len(results)
        d = start_date
        while d <= end_date:
            if max_files and len(results) >= max_files:
                break
            day_prefix = f"{current}{d.strftime('%Y/%m/%d')}/"
            day_count = 0
            paginator = s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=bucket, Prefix=day_prefix):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    if not any(key.endswith(ext) for ext in file_extensions):
                        continue
                    last_modified = obj["LastModified"]

                    # Skip objects outside the requested datetime window
                    if last_modified < start_dt or last_modified >= end_dt:
                        log.debug("  SKIP (outside window): %s  LastModified=%s", key, last_modified.isoformat())
                        continue

                    # Skip if already processed (cursor filter)
                    if cursor_cutoff and key not in retry_keys:
                        if last_modified <= cursor_cutoff:
                            log.debug("  SKIP (cursor): %s  LastModified=%s", key, last_modified.isoformat())
                            continue

                    log.debug("  SELECTED: %s  LastModified=%s", key, last_modified.isoformat())
                    results.append((key, last_modified))
                    total_bytes += obj.get("Size", 0)
                    day_count += 1
                    if max_files and len(results) >= max_files:
                        log_progress("  Found %d files in %s", day_count, day_prefix)
                        results.sort(key=lambda r: r[1])
                        return results, total_bytes, []
            if day_count > 0:
                log_progress("  Found %d files in %s", day_count, day_prefix)
            d += timedelta(days=1)

        if len(results) > files_before:
            log_progress("Discovery progress: %d files found across %d folders",
                         len(results), folders_explored)

        if folders_explored % 10 == 0:
            log_progress("Discovery elapsed: %s (%d folders explored)",
                         fmt_elapsed(t0), folders_explored)

        subfolders = discover_subfolders(s3, bucket, current)
        for sf in subfolders:
            folder_name = sf.rstrip("/").rsplit("/", 1)[-1]
            if is_year_folder(folder_name):
                log.debug("Skipping year-like folder: %s", sf)
                continue
            queue.append(sf)

    # Add retry keys that weren't already found in enumeration.
    # A key is dropped from the cursor only when S3 confirms it is gone
    # (NoSuchKey or 404). Any other error (throttling, 5xx, timeout, access)
    # keeps the key in the cursor so the next run retries it.
    missing_retry_keys = []
    if retry_keys:
        found_keys = {r[0] for r in results}
        for rk in retry_keys:
            if rk not in found_keys:
                # Fetch metadata for retry key
                try:
                    resp = s3.head_object(Bucket=bucket, Key=rk)
                    results.append((rk, resp["LastModified"]))
                    total_bytes += resp.get("ContentLength", 0)
                except ClientError as e:
                    code = str(e.response.get("Error", {}).get("Code", ""))
                    if code in MISSING_OBJECT_CODES:
                        log.warning("Retry key no longer exists — removed: %s", rk)
                        missing_retry_keys.append(rk)
                    else:
                        log.warning("Retry key check failed (%s) — kept for the next run: %s",
                                    code or "unknown", rk)
                except Exception as e:
                    log.warning("Retry key check failed (%s) — kept for the next run: %s",
                                type(e).__name__, rk)

    results.sort(key=lambda r: r[1])
    return results, total_bytes, missing_retry_keys
