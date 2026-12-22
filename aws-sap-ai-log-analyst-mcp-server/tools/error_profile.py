# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""error_profile tool — patterns across days from the per-run message index (and optionally the reports).

Answers "is there an error at the same time every day?", "errors by hour of day", "how often / since
when" in one call over long windows, by reading small per-run summaries instead of raw logs.

Counts are combined across runs with the counting rule in core/ledger.py and bucketed by UTC hour:
events with their own timestamp go to their hour; template counts go to their Period, or are
spread over the run's time range when no Period is given (flagged in coverage.approximate, since
a multi-hour run then can't say which hour a template occurred in).

- fixed_time_messages: messages concentrated in one hour of day on several days. A message
  qualifies when it is seen on >= min_days days and >= min_day_fraction of the days with data, at the
  same UTC hour of day on >= same_hour_fraction of those days, and >= concentration of all hours it
  was seen in are that hour of day (so a message seen every hour doesn't qualify). All four are
  parameters and are echoed in criteria.
- top_messages: the most frequent messages, with how they spread over hours of day and days.
- hour_of_day_totals: occurrences per UTC hour of day, summed over the window.
- term_profiles (when pattern has alternatives): per term, which days and hours of day it appears in.
"""

import logging
import time
from collections import Counter, defaultdict
from datetime import timedelta

from core.errors import build_error, INVALID_INPUT
from core.ledger import Ledger, parse_iso
from core.logblocks import SEVERITY_RANK, compile_pattern, is_no_data_report, split_alternatives
from tools import catalog, hour_index
from tools._window import (WindowError, WindowRead, catalog_runs, coverage, criteria_counting, group_matches,
                           read_window, resolve_window)

logger = logging.getLogger(__name__)
TOOL_NAME = "error_profile"
_SOURCES = ("logs", "analysis", "both")


def _days_compact(days) -> str:
    return ", ".join(d[5:] for d in sorted(days))


def _spread(hod_counts: Counter) -> str:
    hours = [h for h, n in hod_counts.items() if n > 0.05]
    if len(hours) >= 24:
        return "all 24"
    return ", ".join(sorted(hours, key=lambda h: (-hod_counts[h], h)))


def _n(x: float):
    return int(round(x)) if abs(x - round(x)) < 0.05 else round(x, 1)


async def error_profile(
    workload: str,
    window_start: str,
    window_end: str,
    pattern: str | None = None,
    min_severity: str = "WARNING",
    categories: list[str] | None = None,
    source: str = "logs",
    top: int = 25,
    log_group: str | None = None,
    min_days: int = 3,
    min_day_fraction: float = 0.3,
    same_hour_fraction: float = 0.8,
    concentration: float = 0.7,
) -> dict:
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if source not in _SOURCES:
        return build_error(TOOL_NAME, INVALID_INPUT, f"source must be one of {', '.join(_SOURCES)}")
    if (min_severity or "").upper() not in SEVERITY_RANK or \
            SEVERITY_RANK[min_severity.upper()] < SEVERITY_RANK[hour_index.INDEX_MIN_SEVERITY]:
        return build_error(TOOL_NAME, INVALID_INPUT,
                           f"min_severity must be {hour_index.INDEX_MIN_SEVERITY}, ERROR or CRITICAL (the index holds "
                           f"{hour_index.INDEX_MIN_SEVERITY}+); use search or get_timeline for lower severities")
    if not 1 <= top <= 200:
        return build_error(TOOL_NAME, INVALID_INPUT, "top must be 1-200")
    if source in ("analysis", "both") and not pattern:
        return build_error(TOOL_NAME, INVALID_INPUT, "pattern is required when source includes analysis")
    if min_days < 1 or not all(0 < x <= 1 for x in (min_day_fraction, same_hour_fraction, concentration)):
        return build_error(TOOL_NAME, INVALID_INPUT,
                           "min_days must be >= 1 and min_day_fraction, same_hour_fraction, concentration in (0, 1]")
    try:
        regex = compile_pattern(pattern)
        terms = [(t, compile_pattern(t)) for t in (split_alternatives(pattern) if pattern else [])]
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    cats = None if not categories or any(c.lower() == "all" for c in categories) else {c.strip() for c in categories}
    min_rank = SEVERITY_RANK[min_severity.upper()]
    try:
        window = resolve_window(window_start, window_end)
        runs = catalog_runs(workload, window)
        # The full name: the index and coverage are keyed by it, so a short name ("PRD") reuses the warm index.
        workload = catalog.resolve_name(workload)
    except WindowError as e:
        return build_error(TOOL_NAME, e.code, str(e))
    criteria = {"min_days": min_days, "min_day_fraction": min_day_fraction,
                "same_hour_fraction": same_hour_fraction, "concentration": concentration,
                "min_severity": min_severity.upper(), "hours": "UTC", "counting": criteria_counting(),
                "severity_source": "compressed-log labels (early classification); final severity is in the reports"}
    result = {"workload": workload, "window_start": window_start, "window_end": window_end,
              "source": source, "pattern": pattern, "min_severity": min_severity.upper(),
              "categories": sorted(cats) if cats else ["all"], "runs": len(runs)}
    cov = {}

    if source in ("logs", "both"):
        t0 = time.monotonic()
        summaries, status, stats = hour_index.load(workload, runs)
        result["index"] = {**stats, "seconds": round(time.monotonic() - t0, 1)}
        wr = WindowRead(workload, window_start, window_end, window, ("logs",), runs,
                        data={"logs": {rid: {"compressed_logs_by_group": {g: "" for g in s["groups_present"]}}
                                       for rid, s in summaries.items()}},
                        status={"logs": status})
        prof, spread = _profile_logs(runs, summaries, window, regex, terms, cats, min_rank, top, log_group, criteria)
        # Adjacent strings intentionally form one list element (a long message split over lines).
        notes = [f"{spread} messages have counts spread over multi-hour run ranges or Periods, so their hour of "  # nosemgrep: string-concat-in-list
                 "day is estimated"] if spread else None
        cov["logs"] = coverage(wr, "logs", log_group, notes)
        prof["hours_with_data"] = cov["logs"]["hours_with_data"]
        prof["days_with_data"] = len(_days(wr.covered.get("logs", [])))
        _fixed_time(prof, criteria, top)
        result.update(prof)
        if stats["pending"]:
            result["partial"] = (f"PARTIAL: {stats['pending']} runs are still being indexed; results cover the "
                                 "others (coverage.logs gaps with reason index_pending). Call again in a minute, and "
                                 "tell the user the answer is partial until then.")
    if source in ("analysis", "both"):
        wra = read_window(workload, window_start, window_end, ("analysis",), runs=runs)
        result["analysis_term_profiles"] = _profile_analysis(wra, terms or [(pattern, regex)])
        cov["analysis"] = coverage(wra, "analysis")
    result["coverage"] = cov
    result["criteria"] = criteria
    result["note"] = ("Compressed logs keep samples of each message, so a message can be missing in some runs in "
                      "source='logs'; the reports saw the full logs (source='analysis' or 'both' with a pattern) "
                      "but are LLM-written. Confirm details with search on the hours found.")
    return result


def _days(ivs) -> set[str]:
    """UTC dates touched by half-open intervals."""
    out = set()
    for a, b in ivs:
        d, last = a.date(), (b - timedelta(microseconds=1)).date()
        while d <= last:
            out.add(d.isoformat())
            d += timedelta(days=1)
    return out


def _profile_logs(runs, summaries, window, regex, terms, cats, min_rank, top, log_group, criteria):
    ledger = Ledger()
    msgs: dict = {}
    by_id = {r["run_id"]: r for r in runs}
    for rid, s in summaries.items():
        r = by_id[rid]
        run_iv = catalog.interval(r)
        for m in s["messages"]:
            if SEVERITY_RANK.get(m["s"], 1) < min_rank or (cats and m["c"] not in cats):
                continue
            if not group_matches(m["g"], log_group):
                continue
            hay = [m["t"], *m.get("x", [])]
            if regex is not None and not any(regex.search(h) for h in hay):
                continue
            e = msgs.get(m["k"])
            if e is None:
                e = msgs[m["k"]] = {"text": m["t"], "severity": m["s"], "category": m["c"], "groups": set(),
                                    "refs": set(), "terms": {t for t, rx in terms if any(rx.search(h) for h in hay)}}
            e["groups"].add(m["g"])
            if SEVERITY_RANK.get(m["s"], 1) > SEVERITY_RANK.get(e["severity"], 1):
                e["severity"] = m["s"]
            for n, a, b in m.get("spans", []):
                k = ("T", m["k"])
                ledger.add(m["g"], k, rid, run_iv, n, span=(parse_iso(a), parse_iso(b)))
                e["refs"].add((m["g"], k))
            for ts, w, h in m.get("pts", []):
                k = ("R", m["k"], h)
                ledger.add(m["g"], k, rid, run_iv, w, point=parse_iso(ts))
                e["refs"].add((m["g"], k))

    hod_totals = Counter()
    spread_msgs = 0
    for e in msgs.values():
        hours = defaultdict(float)
        spread = False
        for g, k in e["refs"]:
            dist, sp = ledger.distribute(g, k, window)
            spread |= sp
            for h, n in dist.items():
                hours[h] += n
        hours = {h: n for h, n in hours.items() if n > 0.05}
        e["hour_counts"] = hours
        e["points"] = sorted(ts for g, k in e["refs"] for ts in ledger.points(g, k, window))
        e["count"] = sum(hours.values())
        e["spread"] = spread
        spread_msgs += spread
        e["days"] = {h.date().isoformat() for h in hours}
        e["hod"] = Counter()
        e["hod_days"] = defaultdict(set)
        for h, n in hours.items():
            e["hod"][f"{h.hour:02d}"] += n
            e["hod_days"][f"{h.hour:02d}"].add(h.date().isoformat())
            hod_totals[f"{h.hour:02d}"] += n
    msgs = {k: e for k, e in msgs.items() if e["count"] > 0.05}

    def base(e):
        groups = sorted(e["groups"])
        o = {"message": e["text"], "severity": e["severity"], "category": e["category"], "log_group": groups[0],
             "also_in": groups[1:] or None, "count": _n(e["count"]), "count_approximate": True if e["spread"] else None,
             "days_seen": len(e["days"]), "hours_seen": len(e["hour_counts"]), "hours_of_day": _spread(e["hod"]),
             "terms": sorted(e["terms"]) or None}
        return {k: v for k, v in o.items() if v is not None}

    out = {
        "hour_of_day_totals": {h: _n(hod_totals.get(h, 0)) for h in (f"{i:02d}" for i in range(24))},
        "distinct_messages": len(msgs),
        "_msgs": msgs,
        "_base": base,
        "top_messages": [base(e) for e in sorted(msgs.values(), key=lambda e: -e["count"])[:top]],
    }
    if terms:
        out["term_profiles"] = _term_profiles(terms, msgs.values())
    return out, spread_msgs


def _fixed_time(prof: dict, criteria: dict, top: int) -> None:
    msgs, base = prof.pop("_msgs"), prof.pop("_base")
    n_days = prof["days_with_data"]
    fixed = []
    for e in msgs.values():
        if not e["hod_days"]:
            continue
        peak_hod, peak_days = max(e["hod_days"].items(), key=lambda kv: (len(kv[1]), kv[0]))
        days = len(e["days"])
        conc = len(peak_days) / max(len(e["hour_counts"]), 1)
        if (days >= criteria["min_days"] and days >= criteria["min_day_fraction"] * n_days
                and len(peak_days) >= criteria["same_hour_fraction"] * days and conc >= criteria["concentration"]):
            fixed.append((e, peak_hod, peak_days))
    fixed.sort(key=lambda t: (-len(t[2]), -SEVERITY_RANK.get(t[0]["severity"], 1), -t[0]["count"]))
    out = []
    for e, hod, days in fixed[:top]:
        o = {**base(e), "hour_of_day": hod, "days_at_that_hour": len(days), "dates": _days_compact(days)}
        at = sorted(ts.strftime("%H:%M:%S") for ts in e["points"] if f"{ts.hour:02d}" == hod)
        if at:
            o["time_range"] = f"{at[0]}–{at[-1]}" if at[0] != at[-1] else at[0]
        if e["spread"]:
            o["note"] = "part of this count is spread over multi-hour spans; the hour of day is estimated"
        out.append(o)
    prof["fixed_time_messages"] = out
    for p in prof.get("term_profiles", {}).values():
        p["of_days"] = n_days


def _term_profiles(terms, items) -> dict:
    res = {}
    for t, _rx in terms:
        days, hod_days, hod, count = set(), defaultdict(set), Counter(), 0.0
        for e in items:
            if t not in e["terms"]:
                continue
            for h, n in e["hour_counts"].items():
                days.add(h.date().isoformat())
                hod_days[f"{h.hour:02d}"].add(h.date().isoformat())
                hod[f"{h.hour:02d}"] += n
                count += n
        res[t] = _term_summary(days, hod_days, hod, count)
    return res


def _term_summary(days, hod_days, hod, count) -> dict:
    o = {"count": _n(count), "days_seen": len(days), "hours_of_day": _spread(hod) if hod else None}
    if hod_days:
        peak, pdays = max(hod_days.items(), key=lambda kv: (len(kv[1]), kv[0]))
        o.update(peak_hour_of_day=peak, days_at_peak_hour=len(pdays), dates_at_peak_hour=_days_compact(pdays))
    return {k: v for k, v in o.items() if v is not None}


def _profile_analysis(wr, terms) -> dict:
    """Per term: reports that mention it. A report's hour is known only when it covers <= 1 hour."""
    days_with = set()
    acc = {t: {"days": set(), "hod_days": defaultdict(set), "hod": Counter(), "count": 0, "no_hour": 0}
           for t, _ in terms}
    for r in wr.runs:
        text = (wr.get("analysis", r) or {}).get("analysis_text", "") or ""
        if not text or is_no_data_report(text):
            continue
        a, b = catalog.interval(r)
        days = _days([(max(a, wr.window[0]), min(b, wr.window[1]))])
        days_with |= days
        one_hour = (b - a).total_seconds() <= 3600 + 1
        for t, rx in terms:
            if rx.search(text):
                x = acc[t]
                x["days"] |= days
                x["count"] += 1
                if one_hour:
                    hod = f"{a.hour:02d}"
                    x["hod_days"][hod].add(a.date().isoformat())
                    x["hod"][hod] += 1
                else:
                    x["no_hour"] += 1
    out = {}
    for t, x in acc.items():
        o = {**_term_summary(x["days"], x["hod_days"], x["hod"], x["count"]), "of_days": len(days_with),
             "count_meaning": "reports mentioning the term"}
        if x["no_hour"]:
            o["reports_spanning_several_hours"] = x["no_hour"]
        out[t] = o
    return out
