# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""CW Insights pre-creation timestamp filter."""

import logging
import sys

from botocore.exceptions import ClientError
from connector.routing import LOG_GROUP_PREFIX

log = logging.getLogger("logserv-cw-connector")


def load_creation_times(cw, prefix=LOG_GROUP_PREFIX + "/"):
    """Load log group creation times via paginated DescribeLogGroups.

    Returns dict: {log_group_name: creation_time_ms}.
    Fatal error if the API call fails.
    """
    creation_times = {}
    try:
        paginator = cw.get_paginator("describe_log_groups")
        for page in paginator.paginate(logGroupNamePrefix=prefix):
            for group in page.get("logGroups", []):
                creation_times[group["logGroupName"]] = group["creationTime"]
    except (ClientError, Exception) as e:
        log.error("FATAL: DescribeLogGroups failed: %s", e)
        log.error("The pre-creation filter cannot operate without the creation-time cache. "
                   "An empty cache would skip ALL records while the cursor advances — silent data loss.")
        sys.exit(1)

    log.info("Loaded creation times for %d log groups", len(creation_times))
    return creation_times


def filter_pre_creation(events, creation_times, assume_now_ms=None, new_groups=None):
    """Filter out events where timestamp < log group creation time.

    Args:
        events: dict of {(log_group, log_stream): [(ts_ms, message, msg_bytes), ...]}
        creation_times: dict of {log_group_name: creation_time_ms}
        assume_now_ms: if set (dry-run/preview), treat unknown groups as created at this time
        new_groups: set of groups created this run; their skips count as skipped_new

    Returns:
        (filtered_events, skipped_existing, skipped_new)
    """
    if new_groups is None:
        new_groups = set()

    filtered = {}
    skipped_existing = 0
    skipped_new = 0
    skipped_per_group = {}

    for (log_group, log_stream), event_list in events.items():
        creation_ms = creation_times.get(log_group)

        if creation_ms is None:
            if assume_now_ms is not None:
                # Dry-run/preview: filter against now, count as new group skips
                creation_ms = assume_now_ms
                is_assumed_new = True
            else:
                # Live mode, group not in cache after ensure_groups_for_events — fail safe
                log.error("No creation time for %s — dropping all %d events",
                          log_group, len(event_list))
                skipped_new += len(event_list)
                skipped_per_group[log_group] = skipped_per_group.get(log_group, 0) + len(event_list)
                continue
        else:
            is_assumed_new = False

        kept = []
        for evt in event_list:
            ts_ms = evt[0]
            if ts_ms < creation_ms:
                if log_group in new_groups or is_assumed_new:
                    skipped_new += 1
                else:
                    skipped_existing += 1
                skipped_per_group[log_group] = skipped_per_group.get(log_group, 0) + 1
            else:
                kept.append(evt)

        if kept:
            filtered[(log_group, log_stream)] = kept

    # Log one warning per affected group
    for lg, count in skipped_per_group.items():
        creation_ms = creation_times.get(lg)
        if creation_ms:
            from datetime import datetime, timezone
            creation_str = datetime.fromtimestamp(creation_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if lg in new_groups:
                log.warning("New log group %s created at %s: skipped %d records older than the group "
                            "(not queryable in Logs Insights)", lg, creation_str, count)
            else:
                log.warning("Skipped %d records for %s — record timestamps predate log group creation (%s)",
                            count, lg, creation_str)
        elif assume_now_ms is not None:
            log.warning("Would create %s: %d records older than now would be skipped", lg, count)
        else:
            log.warning("Skipped %d records for %s — no creation time available", count, lg)

    return filtered, skipped_existing, skipped_new
