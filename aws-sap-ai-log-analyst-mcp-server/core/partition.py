# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Partition date math, enumeration, path construction, and overlap logic."""

import re
from datetime import date, datetime, timedelta, timezone

MONTH_ABBREVS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
MONTH_NUM_TO_ABBREV = {v: k for k, v in MONTH_ABBREVS.items()}

_TS_PATTERN = re.compile(r"^(\d{4})([A-Z]{3})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-\d+)?$")


def parse_run_timestamp(ts: str) -> datetime:
    """Parse a run_timestamp (YYYYMONDD-HHMMSS-ffffff, e.g. 2026AUG15-143022-418903) to a UTC datetime."""
    m = _TS_PATTERN.match(ts)
    if not m:
        raise ValueError(f"Invalid run_timestamp format: '{ts}'. Expected YYYYMONDD-HHMMSS-ffffff (e.g. 2026AUG15-143022-418903)")
    year, mon_str, day, hour, minute, sec = m.groups()
    month = MONTH_ABBREVS.get(mon_str)
    if month is None:
        raise ValueError(f"Invalid month abbreviation: '{mon_str}' in timestamp '{ts}'")
    return datetime(int(year), month, int(day), int(hour), int(minute), int(sec), tzinfo=timezone.utc)


def run_timestamp_to_date(ts: str) -> date:
    """Extract just the date portion from a run_timestamp string."""
    return parse_run_timestamp(ts).date()


def enumerate_day_partitions(start: date, end: date) -> list[tuple[int, int, int]]:
    """Generate all (year, month, day) tuples from start to end inclusive."""
    result = []
    current = start
    while current <= end:
        result.append((current.year, current.month, current.day))
        current += timedelta(days=1)
    return result


def build_partition_prefix(prefix: str, record_type: str, workload: str, year: int, month: int, day: int) -> str:
    """Build S3 key prefix for a specific day partition."""
    return f"{prefix}{record_type}/workload={workload}/year={year}/month={month:02d}/day={day:02d}/"


def build_object_key(prefix: str, record_type: str, workload: str, year: int, month: int, day: int, run_timestamp: str) -> str:
    """Build full S3 object key for a specific file."""
    return f"{prefix}{record_type}/workload={workload}/year={year}/month={month:02d}/day={day:02d}/run_{run_timestamp}.json"


def partition_date_from_key(key: str) -> str:
    """Extract YYYY-MM-DD partition date from a Hive-style S3 key."""
    year_match = re.search(r"/year=(\d{4})/", key)
    month_match = re.search(r"/month=(\d{2})/", key)
    day_match = re.search(r"/day=(\d{2})/", key)
    if not (year_match and month_match and day_match):
        raise ValueError(f"Cannot extract partition date from key: '{key}'")
    return f"{year_match.group(1)}-{month_match.group(1)}-{day_match.group(1)}"


def run_timestamp_from_key(key: str) -> str:
    """Extract run_timestamp from an S3 key like .../run_2026AUG15-143022-418903.json."""
    m = re.search(r"/run_([^/]+)\.json$", key)
    if not m:
        raise ValueError(f"Cannot extract run_timestamp from key: '{key}'")
    return m.group(1)


def parse_date_str(d: str) -> date:
    """Parse YYYY-MM-DD string to date."""
    try:
        return date.fromisoformat(d)
    except (ValueError, TypeError) as e:
        raise ValueError(f"Invalid date format: '{d}'. Expected YYYY-MM-DD") from e


def window_to_datetimes(window_start: str, window_end: str) -> tuple[datetime, datetime]:
    """Convert window strings to (start_inclusive_dt, end_exclusive_dt) in UTC.

    end_exclusive is window_end + 1 day at T00:00:00Z (exclusive upper bound).
    Date-only (YYYY-MM-DD). For datetime windows use parse_window.
    """
    start_d = parse_date_str(window_start)
    end_d = parse_date_str(window_end)
    if end_d < start_d:
        raise ValueError(f"window_end ({window_end}) is before window_start ({window_start})")
    start_dt = datetime(start_d.year, start_d.month, start_d.day, tzinfo=timezone.utc)
    end_exclusive_dt = datetime(end_d.year, end_d.month, end_d.day, tzinfo=timezone.utc) + timedelta(days=1)
    return start_dt, end_exclusive_dt


def _parse_bound(s: str, is_end: bool) -> datetime:
    """YYYY-MM-DD -> start of day (start) or start of next day (end, exclusive).
    ISO datetime -> that instant in UTC (end is exclusive)."""
    s = (s or "").strip()
    try:
        if len(s) == 10:
            d = parse_date_str(s)
            dt = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
            dt = dt + timedelta(days=1) if is_end else dt
        else:
            dt = parse_iso_datetime(s).astimezone(timezone.utc)
        if not 2000 <= dt.year <= 2200:
            raise ValueError("year out of range")
        return dt
    except (ValueError, TypeError, OverflowError) as e:
        raise ValueError(
            f"Invalid window value: '{s}'. Use YYYY-MM-DD (whole day) or an ISO datetime "
            "such as 2026-11-04T00:00:00Z"
        ) from e


def parse_window(window_start: str, window_end: str) -> tuple[datetime, datetime, date, date]:
    """Parse a window given as dates or ISO datetimes.

    Returns (start_inclusive_dt, end_exclusive_dt, first_partition_day, last_partition_day).
    A date-only end includes that whole day; a datetime end is exclusive, so
    2026-11-04T00:00:00Z .. 2026-11-04T03:00:00Z covers the 00, 01 and 02 UTC hours.
    """
    start_dt = _parse_bound(window_start, is_end=False)
    end_excl = _parse_bound(window_end, is_end=True)
    if end_excl <= start_dt:
        raise ValueError(f"window_end ({window_end}) must be after window_start ({window_start})")
    return start_dt, end_excl, start_dt.date(), (end_excl - timedelta(microseconds=1)).date()


def overlaps(run_start: datetime, run_end: datetime, window_start: datetime, window_end_exclusive: datetime) -> bool:
    """Check if a run's log time range overlaps the query window.

    Overlap: run_start < window_end_exclusive AND run_end >= window_start
    """
    return run_start < window_end_exclusive and run_end >= window_start


def parse_iso_datetime(s: str) -> datetime:
    """Parse ISO 8601 datetime string to UTC datetime."""
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def partition_date_to_ymd(partition_date: str) -> tuple[int, int, int]:
    """Convert YYYY-MM-DD to (year, month, day) ints."""
    d = parse_date_str(partition_date)
    return d.year, d.month, d.day
