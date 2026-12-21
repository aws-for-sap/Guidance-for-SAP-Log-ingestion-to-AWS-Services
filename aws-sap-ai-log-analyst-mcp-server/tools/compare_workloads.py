# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""compare_workloads tool — compare run coverage across workloads for the same window.

Coverage comes from each run's own time range (any span, any partition). Time covered only by
runs that retrieved no log lines is a gap: no data, not "no issues" (contract S4).
"""

import logging
from datetime import timedelta

from core.errors import build_error, INVALID_INPUT
from core.ledger import compact, intersect, iso, seconds, subtract, union
from tools import catalog
from tools._window import WindowError, catalog_runs, resolve_window

logger = logging.getLogger(__name__)
TOOL_NAME = "compare_workloads"


async def compare_workloads(
    workloads: list[str],
    window_start: str,
    window_end: str,
    max_window_days: int = 31,
) -> dict:
    """Compare run coverage across two or more workloads."""
    if not isinstance(workloads, list) or not 2 <= len(workloads) <= 10:
        return build_error(TOOL_NAME, INVALID_INPUT, "compare_workloads takes 2 to 10 workload names")
    if max_window_days < 1 or max_window_days > 366:
        return build_error(TOOL_NAME, INVALID_INPUT, f"max_window_days must be 1-366, got {max_window_days}")
    try:
        window = resolve_window(window_start, window_end)
    except WindowError as e:
        return build_error(TOOL_NAME, e.code, str(e))
    days = (window[1] - window[0]).total_seconds() / 86400
    if days > max_window_days:
        return build_error(TOOL_NAME, INVALID_INPUT,
                           f"Window of {days:.1f} days exceeds max_window_days ({max_window_days}). "
                           f"Pass max_window_days={min(int(days) + 1, 366)} or narrow the window.")
    results, all_gaps = {}, []
    for wl in workloads:
        try:
            runs = catalog_runs(wl, window)
        except WindowError as e:
            results[wl] = {"error": e.code, "message": str(e)}
            continue
        summary, gaps = _analyze(wl, runs, window)
        results[wl] = summary
        all_gaps.extend(gaps)
    return {"window_start": window_start, "window_end": window_end, "workloads": results,
            "coverage_gaps": all_gaps}


def _analyze(workload, runs, window):
    with_data = [catalog.interval(r) for r in runs if not catalog.is_no_data_run(r) and catalog.interval(r)]
    no_data = [catalog.interval(r) for r in runs if catalog.is_no_data_run(r) and catalog.interval(r)]
    covered = intersect(union(with_data), window)
    no_data_gaps = subtract(intersect(union(no_data), window), covered)
    no_run = subtract([window], [catalog.interval(r) for r in runs if catalog.interval(r)])
    gaps = ([{"workload": workload, "reason": "no_run", "gap_start": iso(a), "gap_end": iso(b),
              "gap_hours": round((b - a).total_seconds() / 3600, 2)} for a, b in no_run] +
            [{"workload": workload, "reason": "no_data_run", "gap_start": iso(a), "gap_end": iso(b),
              "gap_hours": round((b - a).total_seconds() / 3600, 2)} for a, b in no_data_gaps])
    gaps.sort(key=lambda g: g["gap_start"])
    days = set()
    for a, b in covered:
        d, last = a.date(), (b - timedelta(microseconds=1)).date()
        while d <= last:
            days.add(d)
            d += timedelta(days=1)
    # UTC dates the window touches (a 12:00-12:00 window touches two dates).
    total_days = ((window[1] - timedelta(microseconds=1)).date() - window[0].date()).days + 1
    groups = sorted({g for r in runs for g in r["groups"]})
    return {
        "total_runs": len(runs),
        "first_run_timestamp": runs[0]["run_timestamp"] if runs else None,
        "last_run_timestamp": runs[-1]["run_timestamp"] if runs else None,
        "first_log_time_range_start": min((r["log_time_range_start"] for r in runs), default=None),
        "last_log_time_range_end": max((r["log_time_range_end"] for r in runs), default=None),
        "hours_with_data": round(seconds(covered) / 3600, 1),
        "window_hours": round((window[1] - window[0]).total_seconds() / 3600, 1),
        "time_with_data": compact(covered, 8) or None,
        "days_with_coverage": len(days),
        "days_without_coverage": max(total_days - len(days), 0),
        "runs_with_no_data": sum(1 for r in runs if catalog.is_no_data_run(r)),
        "log_groups": groups,
    }, gaps
