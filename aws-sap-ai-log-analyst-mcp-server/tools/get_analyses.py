# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""get_analyses tool — one section of every analysis report overlapping a window, in one call.

Every overlapping report is returned (contract C4), ordered by run_start_utc, each with its scope:
its own time range, the log groups it analyzed (and those with no data), customer_guidance, the
run's footnotes, and the other reports it overlaps (same log group and overlapping time). Where
reports overlap, the most recent by run_start_utc is the current status for that scope (C2).
"""

import logging

from core.errors import build_error, INVALID_INPUT
from core.ledger import intersect
from core.logblocks import REPORT_SECTIONS, extract_section, is_no_data_report
from tools import catalog
from tools._window import WindowError, coverage, read_window, run_label

logger = logging.getLogger(__name__)
TOOL_NAME = "get_analyses"
_MAX_GROUPS_LISTED = 12
MAX_TOTAL_CHARS = 2_000_000     # report text per response, newest reports first


def _scope_groups(run: dict) -> tuple[list[str], list[str]]:
    # A missing log_lines value is unknown, so the group counts as analyzed (coverage treats it the same way).
    ok = sorted(g for g in run["groups"] if catalog.group_status(run, g) == "ok")
    none = sorted(g for g in run["groups"] if catalog.group_status(run, g) != "ok")
    return ok, none


def _overlaps(runs: list[dict]) -> dict[str, list[str]]:
    """{run_id: [other run_ids sharing a log group with data and overlapping in time]}."""
    out = {r["run_id"]: [] for r in runs}
    info = [(r, catalog.interval(r), {g for g in r["groups"] if catalog.group_status(r, g) == "ok"}) for r in runs]
    for i, (a, ia, ga) in enumerate(info):
        for b, ib, gb in info[i + 1:]:
            if ia and ib and ia[0] < ib[1] and ib[0] < ia[1] and ga & gb:
                out[a["run_id"]].append(b["run_id"])
                out[b["run_id"]].append(a["run_id"])
    return out


async def get_analyses(
    workload: str,
    window_start: str,
    window_end: str,
    section: str = "significant_observations",
    max_chars_per_run: int = 15000,
) -> dict:
    """Return the chosen section of each overlapping run's report, ordered by run_start_utc.

    section="all" returns whole reports. Runs with no input logs are listed with no_data=true
    and no text, so they show as gaps rather than as healthy periods.
    """
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if section != "all" and section not in REPORT_SECTIONS:
        return build_error(TOOL_NAME, INVALID_INPUT,
                           f"section must be 'all' or one of {', '.join(REPORT_SECTIONS)}; got '{section}'")
    if not 100 <= max_chars_per_run <= 100_000:
        return build_error(TOOL_NAME, INVALID_INPUT, "max_chars_per_run must be 100-100000")

    try:
        wr = read_window(workload, window_start, window_end, ("analysis",))
    except WindowError as e:
        return build_error(TOOL_NAME, e.code, str(e))

    overlaps = _overlaps(wr.runs)
    order = {r["run_id"]: i for i, r in enumerate(wr.runs)}      # by run_start_utc
    reports, no_data, not_read = [], [], {}
    status = wr.status.get("analysis", {})
    for r in wr.runs:
        rid = r["run_id"]
        if rid in status:
            not_read[r["run_timestamp"]] = status[rid]
            continue
        data = wr.get("analysis", r) or {}
        full = data.get("analysis_text", "") or ""
        ok, none = _scope_groups(r)
        entry = run_label(r)
        entry["log_groups_analyzed"] = len(ok)
        if len(ok) <= _MAX_GROUPS_LISTED:
            entry["log_group_names"] = ok
        entry["log_groups_without_data"] = len(none) or None
        cg = r.get("customer_guidance") or {}
        if cg.get("focus_areas") or cg.get("ignore_areas"):
            entry["customer_guidance"] = cg
        clipped = intersect([catalog.interval(r)], wr.window)
        entry["partly_outside_window"] = (clipped[0] != catalog.interval(r)) or None
        ov = overlaps.get(rid) or []
        if ov:
            entry["overlaps_with"] = sorted(ov, key=lambda x: order.get(x, 0))[:20]
            entry["most_recent_in_overlap"] = all(order.get(o, -1) < order[rid] for o in ov)
        if is_no_data_report(full) or catalog.is_no_data_run(r):
            entry["no_data"] = True
            no_data.append(r["log_time_range_start"])
            reports.append({k: v for k, v in entry.items() if v is not None})
            continue
        text = full if section == "all" else extract_section(full, section)
        entry["report_chars"] = len(full)
        if text is None:
            entry["section_missing"] = True
            entry["note"] = "Section not found; the report may be incomplete. Use get_analysis for the full text."
            text = ""
        if "<analysis>" in full and "</analysis>" not in full:
            entry["report_incomplete"] = True
        if section != "all" and text and f"</{section}>" not in full:
            entry["section_incomplete"] = True      # unclosed tag: the report was cut off (structure reference §4.2, contract A1)
        entry["truncated"] = len(text) > max_chars_per_run
        entry["text"] = text[:max_chars_per_run]
        foot = (data.get("footnotes") or "").strip()
        if foot:
            entry["footnotes"] = foot[:2000]
        reports.append({k: v for k, v in entry.items() if v is not None})

    # Response cap: keep the newest reports' text, and flag (never silently drop) the text left out.
    omitted, total = 0, 0
    for entry in reversed(reports):
        n = len(entry.get("text", ""))
        if total + n > MAX_TOTAL_CHARS and n:
            entry["text"], entry["text_omitted"] = "", True
            omitted += 1
        else:
            total += n

    result = {
        "workload": workload,
        "window_start": window_start,
        "window_end": window_end,
        "section": section,
        "texts_omitted": omitted or None,
        "texts_omitted_note": (f"{omitted} older reports' text was left out to keep the response under "
                               f"{MAX_TOTAL_CHARS:,} characters (text_omitted=true). Narrow the window, choose a "
                               "section, or use get_issues for issues across many runs.") if omitted else None,
        "run_count": len(wr.runs),
        "reports_returned": len(reports),
        "no_data_run_count": len(no_data),
        "no_data_runs": no_data or None,
        "runs_not_read": not_read or None,
        "reports": reports,
        "coverage": coverage(wr, "analysis"),
        "criteria": {
            "order": "reports are ordered by run_start_utc",
            "current_status": "where reports overlap (same log group, overlapping time), the one with "
                              "most_recent_in_overlap=true is the current status for that scope; reports over "
                              "different log groups complement each other",
            "severity": "report severities (CRITICAL/HIGH/MEDIUM/LOW/NOISE) are AI-assessed; counts in reports are "
                        "approximate",
        },
    }
    return {k: v for k, v in result.items() if v is not None}
