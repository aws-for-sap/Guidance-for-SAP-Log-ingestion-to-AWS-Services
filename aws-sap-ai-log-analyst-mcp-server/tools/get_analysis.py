# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""get_analysis tool — retrieve LLM analysis report with character-offset chunking."""

import logging

from core.errors import build_error, RUN_NOT_FOUND, NO_ANALYSIS, INVALID_INPUT, INVALID_OFFSET, WORKLOAD_NOT_FOUND
from core.logblocks import REPORT_SECTIONS, extract_section, is_no_data_report, sections_present
from tools import catalog
from tools._resolve import fetch_record, resolve_run

logger = logging.getLogger(__name__)
TOOL_NAME = "get_analysis"


async def get_analysis(
    workload: str,
    run_timestamp: str,
    partition_date: str | None = None,
    max_chars: int = 100000,
    offset: int = 0,
    section: str | None = None,
) -> dict:
    """Retrieve the analysis report text for a specific run with chunking.

    section: return only one report section (e.g. significant_observations) instead of
    the whole report. Chunking applies to the selected text.
    """
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if not run_timestamp:
        return build_error(TOOL_NAME, INVALID_INPUT, "run_timestamp is required")
    if not 1 <= max_chars <= 1_000_000:
        return build_error(TOOL_NAME, INVALID_INPUT, f"max_chars must be 1-1000000, got {max_chars}; page with offset")
    if offset < 0:
        return build_error(TOOL_NAME, INVALID_INPUT, f"offset must be >= 0, got {offset}")
    if section is not None and section not in REPORT_SECTIONS:
        return build_error(TOOL_NAME, INVALID_INPUT,
                           f"section must be one of {', '.join(REPORT_SECTIONS)}; got '{section}'")

    try:
        run = resolve_run(workload, run_timestamp, partition_date)
    except catalog.WorkloadNotFound as e:
        return build_error(TOOL_NAME, WORKLOAD_NOT_FOUND, str(e))
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    if run is None:
        return build_error(TOOL_NAME, RUN_NOT_FOUND,
                           f"No run with timestamp {run_timestamp} found for workload {workload}")
    data, reason, run = fetch_record(workload, run, "analysis")
    if data is None and reason == "too_large":
        return build_error(TOOL_NAME, NO_ANALYSIS, "The analysis file for this run is larger than MAX_OBJECT_MB; "
                           "it is not read in a tool call.")
    if data is None:
        return build_error(TOOL_NAME, NO_ANALYSIS if reason == "not_in_lake" else RUN_NOT_FOUND,
                           "This run has no analysis file in the lake (has_analysis_text="
                           f"{run.get('has_analysis_text')}; {reason}).")
    resolved_date = run["partition_date"]
    analysis_text = data.get("analysis_text", "")
    footnotes = data.get("footnotes", "")
    available = sections_present(analysis_text)
    if section is not None:
        selected = extract_section(analysis_text, section)
        if selected is None:
            return build_error(TOOL_NAME, INVALID_INPUT,
                               f"Section '{section}' is not in this report. Available: {', '.join(available) or 'none'}")
        analysis_text = selected
    total_chars = len(analysis_text)

    if offset > total_chars:
        return build_error(TOOL_NAME, INVALID_OFFSET,
                           f"Offset {offset} exceeds total_chars {total_chars}")

    chunk = analysis_text[offset:offset + max_chars]
    chars_returned = len(chunk)
    end_pos = offset + chars_returned
    truncated = end_pos < total_chars
    next_offset = end_pos if truncated else None

    result = {
        "workload": workload,
        "run_timestamp": run_timestamp,
        "partition_date": resolved_date,
        "log_time_range_start": data.get("log_time_range_start", ""),
        "log_time_range_end": data.get("log_time_range_end", ""),
        "run_start_utc": run.get("run_start_utc"),
        "no_data": True if is_no_data_report(data.get("analysis_text", "") or "") else None,
        "customer_guidance": run.get("customer_guidance") if any((run.get("customer_guidance") or {}).values())
        else None,
        "analysis_text": chunk,
        "total_chars": total_chars,
        "offset": offset,
        "chars_returned": chars_returned,
        "next_offset": next_offset,
        "truncated": truncated,
        "section": section,
        "sections_available": available,
    }

    # Footnotes only on first chunk
    if offset == 0:
        result["footnotes"] = footnotes

    return result
