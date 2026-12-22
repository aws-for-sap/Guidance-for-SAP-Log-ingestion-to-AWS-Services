# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Shared helpers for tools that work across every run overlapping a time window.

- Runs come from the run catalog (tools/catalog.py): every run whose own time range overlaps the
  window, whatever its partition, span or log groups, ordered by run_start_utc.
- Work is budgeted by data size (bytes listed for each object), not by run count. When the budget
  runs out, the newest data is read first and the rest is reported as a coverage gap.
- Objects are read only if they still match the fingerprint (ETag) they were listed with; the
  in-memory cache is keyed by that fingerprint, so replaced objects are never served stale.
- coverage() reports, per log group, which parts of the window the answer covers and why the
  rest is missing (contract S3/S4/G1/G9), plus overlaps, scoping and run warnings (S5/S6).
"""

import os
import re
from collections import defaultdict
from dataclasses import dataclass, field

from core.cache import object_cache
from core import s3_client
from botocore.exceptions import BotoCoreError, ClientError
from core.s3_client import s3_failure
from core.ledger import compact, intersect, iso, seconds, subtract, union
from core.logblocks import is_no_data_report
from core.partition import parse_window
from tools import catalog

_RECORD = {"analysis": "analysis", "logs": "compressed"}


def _mb(name: str, default: float) -> int:
    return int(float(os.environ.get(name, str(default))) * 1024 * 1024)


def log_budget_bytes() -> int:
    return _mb("LOG_READ_BUDGET_MB", 160)


def analysis_budget_bytes() -> int:
    return _mb("ANALYSIS_READ_BUDGET_MB", 96)


def max_object_bytes() -> int:
    return _mb("MAX_OBJECT_MB", 256)


GAP_REASONS = {
    "no_run": "no run covers this log group for this time",
    "zero_lines": "runs covered this log group but retrieved 0 log lines (no logs in the window, or no access)",
    "inaccessible": "cross-account access failed (account_id 'unknown'); the log group was skipped",
    "no_data_run": "the run found no log lines at all (no data, not 'no issues')",
    "not_in_compressed_logs": "log lines were retrieved but this group has no compressed output (no lines or "
                              "compression did not complete)",
    "not_written": "the run did not write this file (output disabled, or too large: >= 4.5 GB)",
    "object_missing": "the manifest says the file exists but it is not in the lake (deleted)",
    "too_large": "file is larger than MAX_OBJECT_MB; not read in a tool call",
    "budget": "not read: the data in the window exceeds this call's read budget; narrow the window",
    "changed": "the file was replaced while being read; call again",
    "missing": "the file was deleted while being read",
    "error": "the file could not be read or parsed",
    "index_pending": "not yet in the local message index; it is being built in the background, call again shortly",
}


class WindowError(ValueError):
    """Raised with an (error_code, message) pair for the caller to turn into a tool error."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def group_matches(name: str, log_group: str | None) -> bool:
    return not log_group or name == log_group or (log_group.endswith("/") and name.startswith(log_group))


MAX_WINDOW_DAYS = 400      # a little over a year; longer windows only add budget gaps and memory


def resolve_window(window_start: str, window_end: str):
    try:
        ws, we, _, _ = parse_window(window_start, window_end)
    except ValueError as e:
        raise WindowError("invalid_input", str(e))
    if (we - ws).total_seconds() > MAX_WINDOW_DAYS * 86400:
        raise WindowError("invalid_input", f"window is longer than {MAX_WINDOW_DAYS} days; narrow it")
    return ws, we


def catalog_runs(workload: str, window) -> list[dict]:
    if not workload:
        raise WindowError("invalid_input", "workload is required")
    try:
        return catalog.overlapping(catalog.resolve_name(workload), window)
    except catalog.WorkloadNotFound as e:
        raise WindowError("workload_not_found", str(e))
    except ValueError as e:
        raise WindowError("invalid_input", str(e))
    except (ClientError, BotoCoreError) as e:
        raise WindowError("s3_error", s3_failure(e))


@dataclass
class WindowRead:
    workload: str
    window_start: str
    window_end: str
    window: tuple
    kinds: tuple
    runs: list                                   # every overlapping run, by run_start_utc
    data: dict = field(default_factory=dict)     # kind -> {run_id: json}
    status: dict = field(default_factory=dict)   # kind -> {run_id: reason not read}
    budget_bytes: dict = field(default_factory=dict)
    bytes_read: dict = field(default_factory=dict)
    covered: dict = field(default_factory=dict)  # kind -> union of covered intervals (set by coverage())

    def get(self, kind: str, run: dict):
        return self.data.get(kind, {}).get(run["run_id"])


def read_window(workload: str, window_start: str, window_end: str, kinds=("logs",),
                budget_bytes: dict | None = None, runs: list | None = None) -> WindowRead:
    """Find every run overlapping the window and read the requested record kinds within budget."""
    window = resolve_window(window_start, window_end)
    if runs is None:
        runs = catalog_runs(workload, window)
        try:
            workload = catalog.resolve_name(workload)
        except (catalog.WorkloadNotFound, ValueError):
            pass
    wr = WindowRead(workload, window_start, window_end, window, tuple(kinds), runs)
    for kind in kinds:
        budget = (budget_bytes or {}).get(kind) or (log_budget_bytes() if kind == "logs" else analysis_budget_bytes())
        wr.budget_bytes[kind] = budget
        wr.data[kind], wr.status[kind], wr.bytes_read[kind] = _read(runs, kind, budget)
    return wr


def _read(runs: list, kind: str, budget: int):
    status, plan = {}, []
    for r in runs:
        obj = r.get(_RECORD[kind])
        has = r["has_compressed_logs"] if kind == "logs" else r["has_analysis_text"]
        if obj is None:
            if catalog.is_no_data_run(r) and kind == "logs":
                status[r["run_id"]] = "no_data_run"
            else:
                status[r["run_id"]] = "object_missing" if has else "not_written"
            continue
        if obj["size"] > max_object_bytes():
            status[r["run_id"]] = "too_large"
            continue
        plan.append((r, obj))
    # Newest data first, so a partial answer covers the most recent part of the window.
    plan.sort(key=lambda t: (catalog.interval(t[0])[1], t[0].get("run_start_utc") or ""), reverse=True)
    used, todo, data = 0, [], {}
    for r, obj in plan:
        ck = f"{obj['key']}#{obj['etag']}"
        # The budget applies to cached and uncached objects alike, so the answer doesn't depend on cache state.
        if used + obj["size"] > budget and (used or todo):
            status[r["run_id"]] = "budget"
            continue
        hit = object_cache.get(ck)
        if hit is not None:
            data[r["run_id"]] = hit
            used += obj["size"]
            continue
        used += obj["size"]
        todo.append((r, obj))
    if todo:
        fetched, failures = s3_client.parallel_get_json_checked([(o["key"], o["etag"]) for _, o in todo])
        for r, obj in todo:
            d = fetched.get(obj["key"])
            if d is None:
                status[r["run_id"]] = failures.get(obj["key"], "error")
                continue
            object_cache.set(f"{obj['key']}#{obj['etag']}", d, obj["size"] * 3)   # parsed JSON ~3x bytes
            data[r["run_id"]] = d
    return data, status, used


def compressed_text(data: dict) -> list[tuple[str, str]]:
    """[(log_group, text)] sorted by group."""
    groups = (data or {}).get("compressed_logs_by_group", {}) or {}
    return sorted(groups.items())


def is_empty_report(text: str) -> bool:
    return is_no_data_report(text)


def run_label(run: dict) -> dict:
    """Compact run identity used in every window-tool result."""
    return {
        "run_timestamp": run["run_timestamp"],
        "partition_date": run["partition_date"],
        "run_start_utc": run.get("run_start_utc"),
        "log_time_range_start": run["log_time_range_start"],
        "log_time_range_end": run["log_time_range_end"],
    }


def run_window(run: dict, window) -> tuple | None:
    iv = catalog.interval(run)
    if iv is None:
        return None
    clipped = intersect([iv], window)
    return clipped[0] if clipped else None


_FOOT_NUM = re.compile(r"\d+(?:\.\d+)?")
_FOOT_SKIP = re.compile(r"^(CloudWatch Log groups included|-\s|/)")


def coverage(wr: WindowRead, kind: str, log_group: str | None = None, approximate: list[str] | None = None,
             max_gaps: int = 25) -> dict:
    """Coverage of the answer: per log group, which parts of the window were analyzed and why not."""
    window = wr.window
    status = wr.status.get(kind, {})
    data = wr.data.get(kind, {})
    groups = sorted({g for r in wr.runs for g in r["groups"] if group_matches(g, log_group)})
    covered_all, gap_map, overlap_groups = [], defaultdict(list), 0
    fully = 0
    for g in groups:
        covered, claims, by_reason = [], [], defaultdict(list)
        for r in wr.runs:
            iv = run_window(r, window)
            if iv is None:
                continue
            st = catalog.group_status(r, g)
            if st == "not_in_run":
                continue
            claims.append(iv)
            if catalog.is_no_data_run(r):
                by_reason["no_data_run"].append(iv)
                continue
            if st != "ok":
                by_reason[st].append(iv)
                continue
            reason = status.get(r["run_id"])
            if reason:
                by_reason[reason].append(iv)
                continue
            d = data.get(r["run_id"])
            if kind == "logs" and g not in ((d or {}).get("compressed_logs_by_group") or {}):
                by_reason["not_in_compressed_logs"].append(iv)
                continue
            if kind == "analysis" and is_no_data_report((d or {}).get("analysis_text", "") or ""):
                by_reason["no_data_run"].append(iv)
                continue
            covered.append(iv)
        cu = union(covered)
        if sum((b - a).total_seconds() for a, b in covered) > seconds(cu) + 1:
            overlap_groups += 1
        covered_all.extend(cu)
        has_gap = False
        none = subtract([window], claims)
        if none:
            gap_map[("no_run", tuple(none))].append(g)
            has_gap = True
        for reason, ivs in by_reason.items():
            rest = subtract(ivs, cu)
            if rest:
                gap_map[(reason, tuple(rest))].append(g)
                has_gap = True
        fully += not has_gap
    if not groups:
        # No run lists a matching log group: nothing in the window is covered (never "complete").
        gap_map[("no_run", (window,))].append(log_group or "(any log group)")
    gaps = []
    for (reason, ivs), names in gap_map.items():
        gaps.append({"reason": reason, "time": compact(list(ivs), 6), "hours": round(seconds(ivs) / 3600, 1),
                     "log_group_count": len(names), "log_groups": names[:8] + ([f"... {len(names) - 8} more"]
                                                                               if len(names) > 8 else [])})
    gaps.sort(key=lambda x: (-x["hours"] * x["log_group_count"], x["reason"]))
    wr.covered[kind] = intersect(union(covered_all), window)
    window_h = (window[1] - window[0]).total_seconds() / 3600
    not_read = defaultdict(int)
    for reason in status.values():
        not_read[reason] += 1
    out = {
        "source": "compressed logs" if kind == "logs" else "analysis reports",
        "window": {"start": iso(window[0]), "end": iso(window[1]), "hours": round(window_h, 1)},
        "complete": not gaps,
        "runs_overlapping": len(wr.runs),
        "runs_read": len(data),
        "runs_not_read": dict(not_read) or None,
        "time_with_data": compact(covered_all, 8) or None,
        "hours_with_data": round(seconds(intersect(union(covered_all), window)) / 3600, 1),
        "log_groups": {"total": len(groups), "fully_covered": fully, "with_gaps": len(groups) - fully},
        "gaps": gaps[:max_gaps] or None,
        "gaps_omitted": max(len(gaps) - max_gaps, 0) or None,
        "gap_reasons": {r: GAP_REASONS[r] for r in sorted({g["reason"] for g in gaps[:max_gaps]})} or None,
    }
    if "budget" in not_read:
        out["partial"] = (f"PARTIAL: {not_read['budget']} runs were not read because the window holds more data "
                          f"than one call reads ({wr.budget_bytes.get(kind, 0) // (1024 * 1024)} MB). The newest data "
                          "was read first; gaps with reason 'budget' show what is missing. Tell the user, and narrow "
                          "the window for full coverage.")
    if overlap_groups:
        out["overlapping_runs"] = {"log_groups": overlap_groups,
                                   "note": "Several runs cover the same log group and time; each event is counted "
                                           "once (see criteria.counting)."}
    if approximate:
        out["approximate"] = approximate
    out.update(_scoping(wr, kind))
    changes = (catalog._state.get(wr.workload) or {}).get("changes") or {}
    if any(changes.values()):
        out["lake_changes_since_last_listing"] = changes
    return {k: v for k, v in out.items() if v is not None}


def _scoping(wr: WindowRead, kind: str) -> dict:
    out = {}
    guidance = defaultdict(int)
    schema = defaultdict(int)
    invalid = 0
    for r in wr.runs:
        cg = r.get("customer_guidance") or {}
        if cg.get("focus_areas") or cg.get("ignore_areas"):
            guidance[(tuple(cg.get("focus_areas") or ()), tuple(cg.get("ignore_areas") or ()))] += 1
        sv = r.get("schema_version")
        if sv and sv != catalog.EXPECTED_SCHEMA:
            schema[sv] += 1
        invalid += bool(r.get("invalid"))
    if guidance:
        out["customer_guidance"] = [
            {"focus_areas": list(f), "ignore_areas": list(i), "runs": n,
             "meaning": "the analysis was intentionally scoped; issues in ignore_areas are left out of reports "
                        "except CRITICAL ones labeled 'OUT OF SCOPE - CRITICAL'"} for (f, i), n in guidance.items()]
    if schema:
        out["schema_versions_unexpected"] = {k: v for k, v in schema.items()}
    if invalid:
        out["runs_with_invalid_manifest"] = invalid
    if any(r.get("duplicate_run_timestamp") for r in wr.runs):
        out["duplicate_run_timestamps"] = True
    analyses = wr.data.get("analysis", {})
    if analyses:
        notes = defaultdict(lambda: {"runs": 0, "example": ""})
        for d in analyses.values():
            seen = set()
            for line in (d.get("footnotes") or "").splitlines():
                s = line.strip()
                if not s or _FOOT_SKIP.match(s):
                    continue
                k = _FOOT_NUM.sub("#", s)[:120]
                if k in seen:
                    continue
                seen.add(k)
                notes[k]["runs"] += 1
                notes[k]["example"] = notes[k]["example"] or s[:300]
        if notes:
            out["run_footnotes"] = sorted(({"note": v["example"], "runs": v["runs"]} for v in notes.values()),
                                          key=lambda x: -x["runs"])[:10]
    return out


def criteria_counting() -> str:
    return ("Runs over different log groups add up. Where several runs cover the same log group and time, each "
            "event is counted once: events with their own timestamp are matched exactly, and template counts take "
            "the maximum over runs for each stretch of time (not the sum). Template counts without a Period are "
            "spread evenly over the run's time range when clipped to the window or bucketed by hour, which is "
            "flagged in coverage.approximate.")
