# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""get_compressed_logs tool — retrieve SAP AI Log Analyst compressed log templates with filtering and chunking."""

import logging

from core.errors import (build_error, RUN_NOT_FOUND, NO_COMPRESSED_LOGS, LOG_GROUP_NOT_FOUND, INVALID_INPUT, INVALID_OFFSET,
                    WORKLOAD_NOT_FOUND)
from tools import catalog
from tools._resolve import fetch_record, resolve_run
from tools._window import max_object_bytes
from core.logblocks import SEVERITY_RANK, parse_blocks, block_matches, render_block, compile_pattern

logger = logging.getLogger(__name__)


def group_ok(name: str, log_group: str | None) -> bool:
    return not log_group or name == log_group or (log_group.endswith("/") and name.startswith(log_group))
TOOL_NAME = "get_compressed_logs"


async def get_compressed_logs(
    workload: str,
    run_timestamp: str,
    partition_date: str | None = None,
    log_group: str | None = None,
    max_chars: int = 50000,
    offset: int = 0,
    categories: list[str] | None = None,
    min_severity: str | None = None,
    pattern: str | None = None,
) -> dict:
    """Retrieve compressed log templates for a run, optionally filtered.

    Filters (all optional, combined with AND) work on template blocks:
      categories   - block categories, e.g. ["system_lifecycle", "database"]
      min_severity - NOISE < INFO < WARNING < ERROR < CRITICAL
      pattern      - case-insensitive regex; matching blocks keep only matching raw lines
    """
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if not run_timestamp:
        return build_error(TOOL_NAME, INVALID_INPUT, "run_timestamp is required")
    if not 1 <= max_chars <= 1_000_000:
        return build_error(TOOL_NAME, INVALID_INPUT, f"max_chars must be 1-1000000, got {max_chars}; page with offset")
    if offset < 0:
        return build_error(TOOL_NAME, INVALID_INPUT, f"offset must be >= 0, got {offset}")
    if min_severity is not None and min_severity.upper() not in SEVERITY_RANK:
        return build_error(TOOL_NAME, INVALID_INPUT,
                           f"min_severity must be one of {', '.join(SEVERITY_RANK)}; got '{min_severity}'")
    try:
        regex = compile_pattern(pattern)
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    filtering = bool(categories) or min_severity is not None or regex is not None

    try:
        run = resolve_run(workload, run_timestamp, partition_date)
    except catalog.WorkloadNotFound as e:
        return build_error(TOOL_NAME, WORKLOAD_NOT_FOUND, str(e))
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    if run is None:
        return build_error(TOOL_NAME, RUN_NOT_FOUND,
                           f"No run with timestamp {run_timestamp} found for workload {workload}")
    obj = run.get("compressed")
    if obj is not None and obj["size"] > max_object_bytes():
        return build_error(TOOL_NAME, NO_COMPRESSED_LOGS,
                           f"The compressed-logs file is {obj['size'] // (1024 * 1024)} MB, above MAX_OBJECT_MB; "
                           "it is not read in a tool call.")
    data, reason, run = fetch_record(workload, run, "logs")
    if data is None and reason == "too_large":
        return build_error(TOOL_NAME, NO_COMPRESSED_LOGS, "The compressed-logs file is above MAX_OBJECT_MB; "
                           "it is not read in a tool call.")
    if data is None:
        return build_error(TOOL_NAME, NO_COMPRESSED_LOGS,
                           "This run has no compressed-logs file in the lake (has_compressed_logs="
                           f"{run.get('has_compressed_logs')}; {reason}). It is written only when compression "
                           "produced output and the file is under 4.5 GB.")
    logs_by_group = data.get("compressed_logs_by_group", {})
    available_groups = sorted(logs_by_group.keys())

    # Determine filter mode and match groups
    if log_group is None:
        filter_mode = "all"
        matched_keys = available_groups
    elif log_group.endswith("/"):
        filter_mode = "prefix"
        matched_keys = [k for k in available_groups if k.startswith(log_group)]
    else:
        filter_mode = "exact"
        matched_keys = [k for k in available_groups if k == log_group]

    if not matched_keys:
        available_str = ", ".join(available_groups)
        if filter_mode == "exact":
            msg = f"Log group {log_group} not found in this run. Available groups: {available_str}"
        else:
            msg = f"No log groups match prefix {log_group} in this run. Available groups: {available_str}"
        status = {g: catalog.group_status(run, g) for g in run["groups"] if g == log_group
                  or (log_group.endswith("/") and g.startswith(log_group))}
        if status:
            msg += (". In this run's manifest: " + ", ".join(f"{g}: {st}" for g, st in sorted(status.items()))
                    + " (zero_lines = no logs or no access; inaccessible = cross-account access failed; ok = lines "
                    "were retrieved but compression produced no output)")
        return build_error(TOOL_NAME, LOG_GROUP_NOT_FOUND, msg)

    # Assemble text
    matched_keys.sort()
    blocks_matched = None
    if filtering:
        cats = {c.strip() for c in categories} if categories else None
        min_rank = SEVERITY_RANK[min_severity.upper()] if min_severity else 0
        parts, blocks_matched = [], 0
        for gname in matched_keys:
            hits = [b for b in parse_blocks(logs_by_group[gname], gname) if block_matches(b, cats, min_rank, regex)]
            if hits:
                blocks_matched += len(hits)
                parts.append(f"=== {gname} ===\n" + "\n\n".join(render_block(b, regex) for b in hits))
        matched_keys = [g for g in matched_keys if any(p.startswith(f"=== {g} ===") for p in parts)]
        assembled_text = "\n\n".join(parts)
    elif len(matched_keys) == 1:
        assembled_text = logs_by_group[matched_keys[0]]
    else:
        parts = []
        for gname in matched_keys:
            parts.append(f"=== {gname} ===\n{logs_by_group[gname]}")
        assembled_text = "\n\n".join(parts)

    total_chars = len(assembled_text)

    if offset > total_chars:
        return build_error(TOOL_NAME, INVALID_OFFSET,
                           f"Offset {offset} exceeds total_chars {total_chars}")

    chunk = assembled_text[offset:offset + max_chars]
    chars_returned = len(chunk)
    end_pos = offset + chars_returned
    truncated = end_pos < total_chars
    next_offset = end_pos if truncated else None

    return {
        "workload": workload,
        "run_timestamp": run_timestamp,
        "log_time_range_start": data.get("log_time_range_start", ""),
        "log_time_range_end": data.get("log_time_range_end", ""),
        "log_group_filter": log_group,
        "log_group_filter_mode": filter_mode,
        "log_groups_matched": matched_keys,
        "compressed_logs_text": chunk,
        "total_chars": total_chars,
        "offset": offset,
        "chars_returned": chars_returned,
        "next_offset": next_offset,
        "truncated": truncated,
        "blocks_matched": blocks_matched,
        "log_groups_without_output": sorted(g for g in run["groups"] if group_ok(g, log_group)
                                            and g not in logs_by_group) or None,
    }
