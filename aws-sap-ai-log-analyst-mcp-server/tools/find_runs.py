# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""find_runs tool — runs whose own log time range overlaps a window, from the run catalog.

Runs are found regardless of partition folder (contract L2) and ordered by run_start_utc (L4).
Each run carries its scope: log groups with data, zero-line and inaccessible groups, and whether
its analysis and compressed-logs files are actually in the lake.
"""

import logging

from core.errors import build_error, INVALID_INPUT
from tools import catalog
from tools._window import WindowError, catalog_runs, resolve_window

logger = logging.getLogger(__name__)
TOOL_NAME = "find_runs"


def run_summary(r: dict, include_log_groups: bool = False) -> dict:
    groups = r["groups"]
    # Same states as coverage (catalog.group_status): a missing log_lines value is unknown, never zero.
    status = {g: catalog.group_status(r, g) for g in groups}
    with_data = sorted(g for g, st in status.items() if st == "ok" and not groups[g].get("unknown"))
    unknown = sorted(g for g in groups if groups[g].get("unknown"))
    zero = sorted(g for g, st in status.items() if st == "zero_lines")
    blocked = sorted(g for g, st in status.items() if st == "inaccessible")
    out = {
        "run_timestamp": r["run_timestamp"],
        "partition_date": r["partition_date"],
        "run_start_utc": r.get("run_start_utc"),
        "log_time_range_start": r["log_time_range_start"],
        "log_time_range_end": r["log_time_range_end"],
        "log_time_range_mode": r.get("log_time_range_mode", ""),
        "lookback_days": r.get("lookback_days"),
        "has_compressed_logs": r["has_compressed_logs"],
        "has_analysis_text": r["has_analysis_text"],
        "compressed_logs_in_lake": r.get("compressed") is not None,
        "analysis_in_lake": r.get("analysis") is not None,
        "compressed_logs_bytes": (r.get("compressed") or {}).get("size"),
        "no_data": catalog.is_no_data_run(r) or None,
        "model_id": r.get("model_id", ""),
        "run_duration_seconds": r.get("run_duration_seconds"),
        "log_group_count": len(groups),
        "log_groups_with_data": len(with_data),
        "log_groups_zero_lines": len(zero) or None,
        "log_groups_inaccessible": len(blocked) or None,
        "log_groups_line_count_unknown": len(unknown) or None,
        "program_version": r.get("program_version", ""),
        "schema_version": r.get("schema_version"),
        "metadata": r.get("metadata", {}),
    }
    cg = r.get("customer_guidance") or {}
    if cg.get("focus_areas") or cg.get("ignore_areas"):
        out["customer_guidance"] = cg
    if r.get("invalid"):
        out["invalid"] = r["invalid"]
    if include_log_groups:
        out["log_group_names"] = sorted(groups)
        out["log_groups_zero_lines_names"] = zero or None
        out["log_groups_inaccessible_names"] = blocked or None
    return {k: v for k, v in out.items() if v is not None}


async def find_runs(
    workload: str,
    window_start: str,
    window_end: str,
    sort_order: str = "desc",
    max_results: int = 10,
    cursor: str | None = None,
    include_log_groups: bool = False,
) -> dict:
    """Find runs whose log time range overlaps the window, sorted by run_start_utc.

    cursor is next_cursor from the previous page (the last run's run_id).
    """
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if sort_order not in ("asc", "desc"):
        return build_error(TOOL_NAME, INVALID_INPUT, f"sort_order must be 'asc' or 'desc', got '{sort_order}'")
    if max_results < 1 or max_results > 100:
        return build_error(TOOL_NAME, INVALID_INPUT, f"max_results must be 1-100, got {max_results}")
    try:
        window = resolve_window(window_start, window_end)
        runs = catalog_runs(workload, window)
    except WindowError as e:
        return build_error(TOOL_NAME, e.code, str(e))
    if sort_order == "desc":
        runs = list(reversed(runs))
    if cursor:
        ids = [r["run_id"] for r in runs]
        tss = [r["run_timestamp"] for r in runs]
        if cursor in ids:
            runs = runs[ids.index(cursor) + 1:]
        elif cursor in tss:
            runs = runs[tss.index(cursor) + 1:]
        else:
            return build_error(TOOL_NAME, INVALID_INPUT,
                               f"cursor {cursor} is not a run in this window (it may have been deleted); start again "
                               "without a cursor")
    page = runs[:max_results]
    has_more = len(runs) > max_results
    return {
        "workload": workload,
        "window_start": window_start,
        "window_end": window_end,
        "sort_order": sort_order,
        "sorted_by": "run_start_utc",
        "count": len(page),
        "total_in_window": len(catalog_runs(workload, window)),
        "has_more": has_more,
        "next_cursor": page[-1]["run_id"] if page and has_more else None,
        "runs": [run_summary(r, include_log_groups) for r in page],
    }
