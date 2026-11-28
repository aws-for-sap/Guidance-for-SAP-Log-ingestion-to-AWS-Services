# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""CloudWatch Logs writer — group/stream creation, batch writing."""

import logging
import time

from botocore.exceptions import ClientError

log = logging.getLogger("logserv-cw-connector")

PROGRESS = 60


def log_progress(msg, *args):
    log.log(PROGRESS, msg, *args)


def fmt_elapsed(t0):
    elapsed = int(time.monotonic() - t0)
    h, remainder = divmod(elapsed, 3600)
    m, s = divmod(remainder, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def ensure_log_group(cw, log_group, created_groups, retention_days=30,
                     retention_mode="enforce", created_this_run=None,
                     creation_times=None):
    if log_group in created_groups:
        return
    is_new = False
    try:
        cw.create_log_group(logGroupName=log_group)
        log_progress("Created log group: %s", log_group)
        is_new = True
    except cw.exceptions.ResourceAlreadyExistsException:
        pass
    except ClientError as e:
        log.error("Failed to create log group %s: %s", log_group, e)
        raise

    if created_this_run is not None and is_new:
        created_this_run.add(log_group)

    should_set_retention = (
        retention_days > 0 and
        (retention_mode == "enforce" or
         (retention_mode == "respect" and is_new))
    )
    if should_set_retention:
        cw.put_retention_policy(logGroupName=log_group, retentionInDays=retention_days)

    created_groups.add(log_group)


def _describe_creation_time(cw, group_name, retries=3):
    """Read the creationTime for an exact group name from CloudWatch. Retries on lag."""
    backoffs = [0.5, 1.0, 2.0]
    for attempt in range(retries):
        try:
            resp = cw.describe_log_groups(logGroupNamePrefix=group_name)
            for g in resp.get("logGroups", []):
                if g["logGroupName"] == group_name:
                    return g["creationTime"]
        except ClientError as e:
            log.warning("describe_log_groups failed for %s (attempt %d): %s",
                        group_name, attempt + 1, e)
        if attempt < retries - 1:
            time.sleep(backoffs[attempt])
    raise RuntimeError(f"Could not read creationTime for {group_name} after {retries} attempts")


def ensure_groups_for_events(cw, group_names, created_groups, creation_times,
                             retention_days, retention_mode, created_this_run):
    """Create any group not in creation_times. Reads creationTime from CloudWatch.

    Returns the set of group names created by this call.
    """
    newly_created = set()
    for name in group_names:
        if name in creation_times:
            continue
        ensure_log_group(cw, name, created_groups, retention_days,
                         retention_mode, created_this_run)
        ct = _describe_creation_time(cw, name)
        creation_times[name] = ct
        newly_created.add(name)
    return newly_created


def ensure_log_stream(cw, log_group, log_stream, created_streams,
                      created_streams_this_run=None):
    key = (log_group, log_stream)
    if key in created_streams:
        return
    is_new = False
    try:
        cw.create_log_stream(logGroupName=log_group, logStreamName=log_stream)
        log.info("Created log stream: %s / %s", log_group, log_stream)
        is_new = True
    except cw.exceptions.ResourceAlreadyExistsException:
        pass
    except ClientError as e:
        log.error("Failed to create log stream %s / %s: %s", log_group, log_stream, e)
        raise
    if created_streams_this_run is not None and is_new:
        created_streams_this_run.add(key)
    created_streams.add(key)


def put_batch(cw, log_group, log_stream, batch, retries=5):
    for attempt in range(retries):
        try:
            resp = cw.put_log_events(
                logGroupName=log_group,
                logStreamName=log_stream,
                logEvents=batch,
            )
            rejected = resp.get("rejectedLogEventsInfo")
            server_rejected = 0
            if rejected:
                old_idx = rejected.get("tooOldLogEventEndIndex")
                new_idx = rejected.get("tooNewLogEventStartIndex")
                if old_idx is not None:
                    server_rejected += old_idx + 1
                if new_idx is not None:
                    server_rejected += len(batch) - new_idx
                if server_rejected:
                    log.warning("Server rejected %d events for %s / %s",
                                server_rejected, log_group, log_stream)
            return True, server_rejected
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code == "ThrottlingException" and attempt < retries - 1:
                wait = 2 ** attempt
                log.warning("Throttled, retrying in %ds (attempt %d/%d)",
                            wait, attempt + 1, retries)
                time.sleep(wait)
            else:
                log.error("put_log_events failed for %s / %s: %s",
                          log_group, log_stream, e)
                return False, 0
    return False, 0


def write_batches(cw, batches, created_groups, created_streams, live_stats, t0,
                  retention_days=30, retention_mode="enforce", created_this_run=None,
                  creation_times=None, created_streams_this_run=None):
    """Write batches to CloudWatch. Returns the number of failed batches."""
    total_batches = len(batches)
    failed_this_call = 0
    for batch_idx, (log_group, log_stream, batch, _) in enumerate(batches, 1):
        try:
            ensure_log_group(cw, log_group, created_groups, retention_days,
                             retention_mode, created_this_run, creation_times)
            ensure_log_stream(cw, log_group, log_stream, created_streams,
                             created_streams_this_run)
        except ClientError:
            log_progress("Batch failed for %s / %s", log_group, log_stream)
            live_stats["failed"] += 1
            failed_this_call += 1
            continue

        ok, rejected = put_batch(cw, log_group, log_stream, batch)
        if ok:
            live_stats["sent"] += 1
            live_stats["server_rejections"] += rejected
        else:
            live_stats["failed"] += 1
            failed_this_call += 1

        if batch_idx % 10 == 0 or batch_idx == total_batches:
            log_progress("Batch progress: %d/%d sent (%d failed) [elapsed %s]",
                         batch_idx, total_batches, live_stats["failed"],
                         fmt_elapsed(t0))

    return failed_this_call
