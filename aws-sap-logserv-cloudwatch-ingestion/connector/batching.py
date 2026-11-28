# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Batch building for CloudWatch PutLogEvents."""

from collections import defaultdict

MAX_BATCH_BYTES = 1_048_576
MAX_BATCH_EVENTS = 10_000
EVENT_OVERHEAD = 26


def build_batches(events):
    all_batches = []
    for (log_group, log_stream), event_list in events.items():
        event_list.sort(key=lambda e: e[0])

        day_buckets = defaultdict(list)
        for ts_ms, msg, msg_bytes in event_list:
            day_key = ts_ms // (24 * 3600 * 1000)
            day_buckets[day_key].append((ts_ms, msg, msg_bytes))

        for day_key in sorted(day_buckets):
            day_events = day_buckets[day_key]
            batch = []
            batch_bytes = 0

            for ts_ms, msg, msg_bytes in day_events:
                event_size = msg_bytes + EVENT_OVERHEAD
                if batch and (len(batch) >= MAX_BATCH_EVENTS
                              or batch_bytes + event_size > MAX_BATCH_BYTES):
                    all_batches.append((log_group, log_stream, batch, batch_bytes))
                    batch = []
                    batch_bytes = 0
                batch.append({"timestamp": ts_ms, "message": msg})
                batch_bytes += event_size

            if batch:
                all_batches.append((log_group, log_stream, batch, batch_bytes))

    return all_batches
