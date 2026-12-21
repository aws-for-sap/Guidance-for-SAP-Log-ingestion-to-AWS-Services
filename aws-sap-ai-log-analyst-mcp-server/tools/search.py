# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""search tool — regex search across analysis reports and/or compressed logs of every run in a window.

Matching lines are merged by shape (timestamps, ids and numbers masked), so a line repeated every
few minutes, or report boilerplate repeated in every run, is one match with hours_seen and first/
last hour. Counts follow the counting rule in core/ledger.py: runs over different log groups add up,
runs over the same log group and time are counted once. When truncated, tools/_select.py keeps
the unusual matches (seen in only one hour) and spreads the rest by where unusual activity is.
"""

import logging
from collections import defaultdict

from core.annotators import RunAnnotator, summarize
from core.errors import build_error, INVALID_INPUT
from core.ledger import Ledger, iso
from core.logblocks import (SEVERITY_RANK, block_text, compile_pattern, extract_host, line_shape, looks_like_table_row,
                       parse_blocks, section_at, section_starts, split_alternatives)
from tools import catalog
from tools._evidence import evidence_hours, line_events, template_event
from tools._related import MIN_OVERLAP, link
from tools._select import RECURRING_LIMIT, busiest_hours_hint, hours_compact, recurring, select, unusual_by_hour
from tools._window import (WindowError, compressed_text, coverage, criteria_counting, group_matches,
                           is_empty_report, read_window, run_window)

logger = logging.getLogger(__name__)
TOOL_NAME = "search"
_SOURCES = ("analysis", "logs", "both")
_MAX_LINE = 300
_MAX_TERMS = 20
_REPS_PER_TERM = 2
_DAY_BUCKETS_AFTER_H = 72


def _new_item(source, line, run, meta):
    return {"source": source, "line": line[:_MAX_LINE], "hours": set(), "count": 0, "refs": set(),
            "first_ts": None, "last_ts": None, "run_timestamp": run["run_timestamp"],
            "partition_date": run["partition_date"], "runs": set(), "groups": [],
            "severity": meta.get("severity", "INFO"), "table_dump": looks_like_table_row(line),
            "terms": set(), "category": meta.get("category"), "section": meta.get("section"), "hosts": set(),
            "context": None, "approximate": False, "times": []}


def _touch(it, run, hours, terms, meta):
    it["hours"] |= hours
    it["runs"].add(run["run_id"])
    it["terms"].update(terms)
    g = meta.get("log_group")
    if g and g not in it["groups"]:
        it["groups"].append(g)
    if SEVERITY_RANK.get(meta.get("severity", "INFO"), 1) > SEVERITY_RANK.get(it["severity"], 1):
        it["severity"] = meta["severity"]


def _seen(it, ts, window):
    if ts is not None and window[0] <= ts < window[1]:
        if len(it["times"]) < 5000:
            it["times"].append(ts)
        it["seen"] = (min(it["seen"][0], ts), max(it["seen"][1], ts)) if it.get("seen") else (ts, ts)


def _prefer_line(it, line, ts, window):
    """Show the earliest sample line whose own time is inside the window. Identical-looking lines from several
    runs are merged, and the first one met can come from an earlier run (its time outside the window), which
    reads as if the event happened then."""
    inside = ts is not None and window[0] <= ts < window[1]
    if inside and (it.get("line_ts") is None or ts < it["line_ts"]):
        it["line"], it["line_ts"] = line[:_MAX_LINE], ts
    elif ts is not None and not inside and it.get("line_ts") is None and line[:_MAX_LINE] == it["line"]:
        it["line_time_outside"] = True        # the line shown carries a time outside the window


def _out(it: dict, is_recurring: bool = False) -> dict:
    hours = sorted(it["hours"])
    o = {
        "recurring": True if is_recurring else None,
        "first_ts": iso(it["first_ts"]),
        "last_ts": iso(it["last_ts"]) if it["last_ts"] != it["first_ts"] else None,
        "first_hour": hours[0] if hours else None,
        "last_hour": hours[-1] if len(hours) > 1 else None,
        "hours_seen": len(hours),
        "hours": hours_compact(hours),
        "count": round(it["count"]) if not it["approximate"] else round(it["count"], 1),
        "count_approximate": True if it["approximate"] else None,
        "source": it["source"],
        "run_timestamp": it["run_timestamp"],
        "partition_date": it["partition_date"],
        "runs": len(it["runs"]) if len(it["runs"]) > 1 else None,
        "line": it["line"],
        # The time written in the line shown is outside the window (no in-window sample of this message has its
        # own time): use first_ts/hours for when it happened in the window, not the time in the line.
        "line_time_outside_window": True if it.get("line_time_outside") and it.get("line_ts") is None else None,
        "section": it.get("section"),
        "hosts": sorted(it["hosts"])[:12] if it.get("hosts") else None,
        "log_group": it["groups"][0] if it["groups"] else None,
        "also_in": it["groups"][1:],
        "severity": it["severity"] if it["source"] == "logs" else None,
        "category": it.get("category"),
        "terms": sorted(it["terms"]) if it["terms"] else None,
        "context": it.get("context"),
        "later_related": it.get("later_related"),
    }
    return {k: v for k, v in o.items() if v not in (None, [], "")}


async def search(
    workload: str,
    window_start: str,
    window_end: str,
    pattern: str,
    source: str = "both",
    log_group: str | None = None,
    max_matches: int = 100,
) -> dict:
    """Find lines matching a case-insensitive regex in every run overlapping a window."""
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if source not in _SOURCES:
        return build_error(TOOL_NAME, INVALID_INPUT, f"source must be one of {', '.join(_SOURCES)}")
    if not 1 <= max_matches <= 1000:
        return build_error(TOOL_NAME, INVALID_INPUT, "max_matches must be 1-1000")
    try:
        regex = compile_pattern(pattern)
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    if regex is None:
        return build_error(TOOL_NAME, INVALID_INPUT, "pattern is required")
    terms = []
    alts = split_alternatives(pattern)
    if len(alts) > 1:
        for t in alts[:_MAX_TERMS]:
            try:
                terms.append((t, compile_pattern(t)))
            except ValueError:
                pass                       # a fragment that isn't valid alone; the full pattern still applies
    which = (lambda l: [t for t, rx in terms if rx.search(l)]) if terms else (lambda l: ())

    kinds = {"analysis": ("analysis",), "logs": ("logs",), "both": ("analysis", "logs")}[source]
    try:
        wr = read_window(workload, window_start, window_end, kinds)
    except WindowError as e:
        return build_error(TOOL_NAME, e.code, str(e))
    window = wr.window

    items: dict = {}
    ledger = Ledger()
    no_data_runs = []

    if "analysis" in kinds:
        for r in wr.runs:
            data = wr.get("analysis", r)
            text = (data or {}).get("analysis_text", "") or ""
            if not text:
                continue
            if is_empty_report(text):
                no_data_runs.append(r["run_timestamp"])
                continue
            riv = run_window(r, window)
            if riv is None:
                continue
            hours = evidence_hours(catalog.interval(r), window)
            starts = section_starts(text)
            pos = 0
            for line in text.splitlines(keepends=True):
                if regex.search(line):
                    s = line.strip()
                    meta = {"section": section_at(text, pos, starts)}
                    key = ("analysis", line_shape(s))
                    it = items.get(key) or items.setdefault(key, _new_item("analysis", s, r, meta))
                    it["count"] += 1               # report mentions, not log events
                    _touch(it, r, hours, which(s), meta)
                pos += len(line)

    if "logs" in kinds:
        for r in wr.runs:
            data = wr.get("logs", r)
            if data is None:
                continue
            run_iv = catalog.interval(r)
            groups = [(g, t) for g, t in compressed_text(data) if group_matches(g, log_group)]
            note = RunAnnotator([t for _, t in groups])
            for group, gtext in groups:
                for b in parse_blocks(gtext, group):
                    if not regex.search(block_text(b)):
                        continue                   # nothing in this entry can match
                    meta = {"severity": b.severity, "category": b.category or None, "log_group": group}
                    hit = False
                    for line, w, ekey, point, span, seen in line_events(b, run_iv):
                        if not regex.search(line):
                            continue
                        hit = True
                        key = ("logs", line_shape(line))
                        it = items.get(key) or items.setdefault(key, _new_item("logs", line, r, meta))
                        ledger.add(group, ekey, r["run_id"], run_iv, w, span=span, point=point, ends=ekey[0] != "S")
                        _seen(it, seen, window)
                        _prefer_line(it, line, seen, window)
                        it["refs"].add((group, ekey))
                        _touch(it, r, evidence_hours(run_iv, window, point, span), which(line), meta)
                        it["context"] = it["context"] or note.note(line)
                        host = extract_host(line)
                        if host and (seen is None or window[0] <= seen < window[1]):
                            it["hosts"].add(host)
                    if hit:
                        continue
                    # No preserved line matched: fall back to the template, then the analyzer's summary,
                    # each carrying the entry's full count.
                    if b.template and regex.search(b.template):
                        line = f"[template] {b.template}"
                    elif b.templates and any(regex.search(t) for t in b.templates):
                        line = f"[template] {' -> '.join(b.templates)}"
                    elif b.description and regex.search(b.description):
                        line = f"[summary] {b.description}"
                    else:
                        continue
                    # is_templated is a @property (core/logblocks.py), so no call is intended.
                    if b.is_templated:  # nosemgrep: is-function-without-parentheses
                        ekey, n, span = template_event(b)
                    else:
                        ekey, n, span = ("D", group, line_shape(b.description)), b.occurrences, None
                    key = ("logs", line_shape(line))
                    it = items.get(key) or items.setdefault(key, _new_item("logs", line, r, meta))
                    ledger.add(group, ekey, r["run_id"], run_iv, n, span=span)
                    it["refs"].add((group, ekey))
                    _touch(it, r, evidence_hours(run_iv, window, None, span), which(line), meta)

    # Combine runs per the counting rule.
    approx_items = 0
    for it in items.values():
        if it["source"] != "logs":
            continue
        total, first, last, approx = 0.0, None, None, False
        for g, k in it["refs"]:
            m = ledger.merge(g, k, window)
            total += m.count
            approx |= m.approximate
            if m.first is not None:
                first = m.first if first is None or m.first < first else first
            if m.last is not None:
                last = m.last if last is None or m.last > last else last
        if it.get("seen"):
            first = min(first, it["seen"][0]) if first else it["seen"][0]
            last = max(last, it["seen"][1]) if last else it["seen"][1]
        it.update(count=total, first_ts=first, last_ts=last, approximate=approx)
        approx_items += approx
    all_items = [it for it in items.values() if it["hours"] and (it["count"] > 0.05 or it["source"] == "analysis")]

    kept, _ = select(all_items, max_matches)
    # Each term keeps its most widespread matches, unflagged, so a broad term can't crowd out a specific one.
    chosen = {id(i) for i in kept}
    for t, _rx in terms:
        cands = sorted((i for i in all_items if t in i["terms"] and not i["table_dump"] and id(i) not in chosen),
                       key=lambda i: (-len(i["hours"]), -i["count"]))
        have = sum(1 for i in kept if t in i["terms"])
        for i in cands[: max(_REPS_PER_TERM - have, 0)]:
            kept.append(i)
            chosen.add(id(i))
    extra = recurring(all_items, kept)
    flagged = {id(i) for i in extra}
    linked = link([i for i in kept if i["source"] == "logs"], [i for i in all_items if i["source"] == "logs"],
                  "line", "groups", iso)
    merged = sorted(kept + extra, key=lambda it: (min(it["hours"]), it["source"], it["line"]))

    long_window = (window[1] - window[0]).total_seconds() > _DAY_BUCKETS_AFTER_H * 3600
    by_time = _by_time(all_items, ledger, window, long_window)
    approx_notes = []
    if approx_items:
        approx_notes.append(f"{approx_items} log matches have estimated counts (template counts spread over a run's "
                            "time range, or runs overlapping on part of their span)")
    result = {
        "workload": workload,
        "window_start": window_start,
        "window_end": window_end,
        "pattern": pattern,
        "source": source,
        "runs_searched": len(set().union(*(set(v) for v in wr.data.values()))),
        "no_data_runs": no_data_runs,
        "distinct_matches": len(all_items),
        "matches_returned": len(merged),
        "recurring_added": len(extra),
        "later_related_links": linked,
        "truncated": len(all_items) > len(merged),
        "context_notes": summarize(all_items, "line"),
        "hint": busiest_hours_hint(all_items),
        ("matches_by_day" if long_window else "matches_by_hour"): by_time,
        "unusual_matches_by_hour": dict(sorted(unusual_by_hour(all_items).items())),
        "matches_by_term": _by_term(terms, all_items),
        "matches": [_out(it, id(it) in flagged) for it in merged],
        "coverage": {k: coverage(wr, k, log_group if k == "logs" else None,
                                 approx_notes if k == "logs" else None) for k in kinds},
        "criteria": {
            "count": "log matches: real occurrences in the compressed logs (each preserved sample line stands for "
                     "its share of its template's count); analysis matches: number of report lines that match",
            "counting": criteria_counting(),
            "unusual": "a match seen in only one UTC hour; kept first when truncated",
            "recurring_added_limit": RECURRING_LIMIT,
            "per_term_representatives": _REPS_PER_TERM,
            "later_related": f"one-off log matches link the recurring match from the same log group with word "
                             f"overlap >= {MIN_OVERLAP} that continues after them",
        },
    }
    return result


def _by_time(items, ledger, window, by_day: bool) -> dict:
    """Occurrences per UTC hour (or day for long windows); report matches count one per report line."""
    out = defaultdict(float)
    for it in items:
        if it["source"] == "analysis":
            for h in it["hours"]:
                out[h[:10] if by_day else h] += it["count"] / max(len(it["hours"]), 1)
            continue
        for g, k in it["refs"]:
            dist, _ = ledger.distribute(g, k, window)
            for h, n in dist.items():
                out[h.strftime("%Y-%m-%d" if by_day else "%Y-%m-%dT%H")] += n
    return {k: round(v, 1) if v % 1 else int(v) for k, v in sorted(out.items()) if v >= 0.05}


def _by_term(terms, items) -> dict | None:
    """Complete per-term summary: unaffected by truncation of `matches`."""
    if not terms:
        return None
    out = {}
    for t, _rx in terms:
        hits = [i for i in items if t in i["terms"]]
        hours = set().union(*(i["hours"] for i in hits)) if hits else set()
        firsts = [i["first_ts"] for i in hits if i["first_ts"]]
        lasts = [i["last_ts"] for i in hits if i["last_ts"]]
        count = sum(i["count"] for i in hits)
        o = {"count": round(count, 1) if count % 1 else int(count), "distinct": len(hits),
             "hours_seen": len(hours), "hours": hours_compact(hours),
             "first_ts": iso(min(firsts)) if firsts else None, "last_ts": iso(max(lasts)) if lasts else None}
        out[t] = {k: v for k, v in o.items() if v not in (None, "")}
    return out
