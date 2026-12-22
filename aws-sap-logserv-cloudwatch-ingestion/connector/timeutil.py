# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Datetime parsing helpers."""

from datetime import datetime, timezone


def parse_utc_datetime(text):
    """Parse an ISO 8601 datetime and return a timezone-aware UTC datetime.

    A value with an offset (for example 2026-12-21T10:00+02:00) is converted to
    UTC. A value without an offset is read as UTC. Raises ValueError for text
    that is not an ISO 8601 datetime.
    """
    dt = datetime.fromisoformat(text.strip())
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
