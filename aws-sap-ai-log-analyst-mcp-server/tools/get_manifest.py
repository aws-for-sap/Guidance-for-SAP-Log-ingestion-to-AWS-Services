# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""get_manifest tool — the full manifest of one run, plus its scope grouped by log group name."""

import logging

from core.errors import build_error, RUN_NOT_FOUND, INVALID_INPUT, WORKLOAD_NOT_FOUND
from tools import catalog
from tools._resolve import fetch_record, resolve_run

logger = logging.getLogger(__name__)
TOOL_NAME = "get_manifest"


async def get_manifest(
    workload: str,
    run_timestamp: str,
    partition_date: str | None = None,
) -> dict:
    """Retrieve the full manifest for a specific run."""
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if not run_timestamp:
        return build_error(TOOL_NAME, INVALID_INPUT, "run_timestamp is required")
    try:
        run = resolve_run(workload, run_timestamp, partition_date)
    except catalog.WorkloadNotFound as e:
        return build_error(TOOL_NAME, WORKLOAD_NOT_FOUND, str(e))
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    if run is None:
        return build_error(TOOL_NAME, RUN_NOT_FOUND,
                           f"No run with timestamp {run_timestamp} found for workload {workload}")
    manifest, reason, run = fetch_record(workload, run, "manifest")
    if manifest is None:
        if reason == "too_large":
            return build_error(TOOL_NAME, RUN_NOT_FOUND, f"The manifest for run {run_timestamp} is larger than "
                               "MAX_OBJECT_MB; it is not read in a tool call.")
        return build_error(TOOL_NAME, RUN_NOT_FOUND, f"The manifest for run {run_timestamp} is gone ({reason}).")
    by_name = {g: {"log_lines": v["lines"], "total_chars": v["chars"], "entries": v["entries"],
                   "status": catalog.group_status(run, g)} for g, v in sorted(run["groups"].items())}
    out = {
        "workload": workload,
        "run_timestamp": run["run_timestamp"],
        "partition_date": run["partition_date"],
        "schema_version": manifest.get("schema_version"),
        "log_time_range_start": manifest.get("log_time_range_start", ""),
        "log_time_range_end": manifest.get("log_time_range_end", ""),
        "log_time_range_mode": manifest.get("log_time_range_mode", ""),
        "lookback_days": manifest.get("lookback_days"),
        "run_start_utc": manifest.get("run_start_utc"),
        "run_end_utc": manifest.get("run_end_utc"),
        "has_compressed_logs": manifest.get("has_compressed_logs", False),
        "has_analysis_text": manifest.get("has_analysis_text", False),
        "compressed_logs_in_lake": run.get("compressed") is not None,
        "analysis_in_lake": run.get("analysis") is not None,
        "no_data": catalog.is_no_data_run(run),
        "model_id": manifest.get("model_id", ""),
        "run_duration_seconds": manifest.get("run_duration_seconds", 0),
        "total_llm_input_chars": manifest.get("total_llm_input_chars"),
        "customer_guidance": manifest.get("customer_guidance"),
        "log_groups_by_name": by_name,
        "log_groups": manifest.get("log_groups", []),
        "program_version": manifest.get("program_version", ""),
        "metadata": manifest.get("metadata", {}),
    }
    if out["schema_version"] and out["schema_version"] != catalog.EXPECTED_SCHEMA:
        out["schema_warning"] = (f"schema_version {out['schema_version']} differs from the documented "
                                 f"{catalog.EXPECTED_SCHEMA}; fields may have changed")
    return out
