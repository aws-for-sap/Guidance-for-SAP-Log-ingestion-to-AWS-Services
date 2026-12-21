# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""get_timeline tool — time-ordered events from the compressed logs of every run in a window.

Preserved lines are collapsed by message shape (timestamps, ids and numbers masked) across runs
and log groups, so a message repeated every few seconds becomes one event with a count, first/last
time, hosts and the hours it was seen in. Template-only entries (one-liners, noise) appear with
their template and Period. Counts follow the counting rule in core/ledger.py. When there are more
events than max_events, tools/_select.py keeps the unusual ones (seen in only one hour).
"""

import logging
from collections import Counter, defaultdict
from datetime import timedelta

from core.annotators import RunAnnotator, summarize
from core.errors import build_error, INVALID_INPUT
from core.ledger import Ledger, iso
from core.logblocks import SEVERITY_RANK, block_matches, compile_pattern, extract_host, line_shape, \
    looks_like_table_row, parse_blocks
from tools import catalog
from tools._evidence import evidence_hours, line_events, template_event
from tools._select import RECURRING_LIMIT, busiest_hours_hint, distinct_by_hour, hours_compact, recurring, select, \
    unusual_by_hour
from tools._related import MIN_OVERLAP, link
from tools._window import WindowError, compressed_text, coverage, criteria_counting, group_matches, read_window

logger = logging.getLogger(__name__)
TOOL_NAME = "get_timeline"
_MAX_LINE = 240
_MAX_SUMMARY = 120
_MAX_UNTIMED = 20
MIN_BEFORE = 3


def _event_out(e: dict, is_recurring: bool = False) -> dict:
    groups = sorted(e["by_group"])
    hours = sorted(e["hours"])
    o = {
        "recurring": True if is_recurring else None,
        "first_ts": iso(e["first"]),
        "last_ts": iso(e["last"]) if e["last"] and e["last"] != e["first"] else None,
        "count": round(e["count"]) if not e["approximate"] else round(e["count"], 1),
        "count_approximate": True if e["approximate"] else None,
        "hours_seen": len(hours),
        "hours": hours_compact(hours),
        "hosts": sorted(e["hosts"]),
        "log_group": e["first_group"],
        "also_in": [g for g in groups if g != e["first_group"]],
        "by_group": ({g: round(n, 1) for g, n in sorted(e["by_group"].items())} if len(e["by_group"]) > 1 else None),
        "runs": len(e["runs"]) if len(e["runs"]) > 1 else None,
        "severity": e["severity"],
        "category": e["category"] or None,
        "summary": e["summary"] or None,
        "sample": e["sample"],
        "later_related": e.get("later_related"),
        "context": e.get("context"),
    }
    if e["first"] is None and hours:
        o["hour"] = hours[0]
    return {k: v for k, v in o.items() if v not in (None, [])}


async def get_timeline(
    workload: str,
    window_start: str,
    window_end: str,
    categories: list[str] | None = None,
    min_severity: str = "INFO",
    pattern: str | None = None,
    log_group: str | None = None,
    max_events: int = 100,
    _peek_before: bool = True,
) -> dict:
    """Collapsed, time-ordered events from matching entries. categories None or ["all"] = every category."""
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if (min_severity or "").upper() not in SEVERITY_RANK:
        return build_error(TOOL_NAME, INVALID_INPUT,
                           f"min_severity must be one of {', '.join(SEVERITY_RANK)}; got '{min_severity}'")
    if not 1 <= max_events <= 1000:
        return build_error(TOOL_NAME, INVALID_INPUT, "max_events must be 1-1000")
    try:
        regex = compile_pattern(pattern)
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    cat_set = None if not categories or any(c.lower() == "all" for c in categories) else {c.strip() for c in categories}
    min_rank = SEVERITY_RANK[min_severity.upper()]

    try:
        wr = read_window(workload, window_start, window_end, ("logs",))
    except WindowError as e:
        return build_error(TOOL_NAME, e.code, str(e))
    window = wr.window

    ledger = Ledger()
    events: dict[str, dict] = {}
    cats_seen = Counter()
    lines_matched = 0
    for r in wr.runs:
        data = wr.get("logs", r)
        if data is None:
            continue
        run_iv = catalog.interval(r)
        texts = compressed_text(data)
        note = RunAnnotator([t for _, t in texts])
        for group, gtext in texts:
            if not group_matches(group, log_group):
                continue
            for b in parse_blocks(gtext, group):
                if b.severity_rank >= min_rank:
                    cats_seen[b.category or "(none)"] += 1
                if not block_matches(b, cat_set, min_rank, regex):
                    continue
                units = [u for u in line_events(b, run_iv) if not regex or regex.search(u[0])]
                # The entry matched (block_matches) but no preserved line did, or it has none: the match is in its
                # explanation or template, so show the entry as one event with its whole count (as search does).
                if not units and (not b.raw_lines or regex):
                    # is_templated is a @property (core/logblocks.py), so no call is intended.
                    if b.is_templated:  # nosemgrep: is-function-without-parentheses
                        ekey, n, span = template_event(b)
                        units = [(f"[template] {b.template or ' -> '.join(b.templates)}", n, ekey, None, span, None)]
                    else:                            # header without preserved lines: one event
                        units = [(f"[summary] {b.description}", b.occurrences, ("D", line_shape(b.description)),
                                  None, None, None)]
                for line, weight, ekey, point, span, seen in units:
                    hours = evidence_hours(run_iv, window, point, span)
                    if not hours:
                        continue
                    lines_matched += 1
                    key = line_shape(line)
                    ev = events.get(key)
                    if ev is None:
                        events[key] = ev = {
                            "refs": set(), "hosts": set(), "hours": set(), "runs": set(), "by_group": {},
                            "first_group": group, "severity": b.severity, "category": b.category,
                            "summary": b.description[:_MAX_SUMMARY], "sample": line[:_MAX_LINE],
                            "sample_ts": None, "table_dump": looks_like_table_row(line), "seen": None,
                            "times": [], "context": None,
                        }
                    ev["context"] = ev["context"] or note.note(line)
                    ledger.add(group, ekey, r["run_id"], run_iv, weight, span=span, point=point, ends=ekey[0] != "S")
                    ev["refs"].add((group, ekey))
                    ev["hours"] |= hours
                    ev["runs"].add(r["run_id"])
                    ev["by_group"].setdefault(group, 0)
                    host = extract_host(line)
                    if host:
                        ev["hosts"].add(host)
                    if seen is not None and window[0] <= seen < window[1]:
                        if len(ev["times"]) < 5000:
                            ev["times"].append(seen)
                        ev["seen"] = (min(ev["seen"][0], seen), max(ev["seen"][1], seen)) if ev["seen"] else (seen, seen)
                        if ev["sample_ts"] is None or seen < ev["sample_ts"]:
                            ev.update(sample=line[:_MAX_LINE], sample_ts=seen, first_group=group)
                    if b.severity_rank > SEVERITY_RANK.get(ev["severity"], 1):
                        ev["severity"] = b.severity

    approx_events = 0
    for ev in events.values():
        total, first, last, approx = 0.0, None, None, False
        by_group = defaultdict(float)
        for g, k in ev["refs"]:
            m = ledger.merge(g, k, window)
            total += m.count
            by_group[g] += m.count
            approx |= m.approximate
            if m.first is not None:
                first = m.first if first is None or m.first < first else first
            if m.last is not None:
                last = m.last if last is None or m.last > last else last
        if ev["seen"]:
            first = min(first, ev["seen"][0]) if first else ev["seen"][0]
            last = max(last, ev["seen"][1]) if last else ev["seen"][1]
        ev.update(count=total, first=first, last=last, approximate=approx, by_group=dict(by_group))
        approx_events += approx
    all_events = [e for e in events.values() if e["count"] > 0.05]

    kept, dropped = select(all_events, max_events)
    extra = recurring(all_events, kept)
    flagged = {id(e) for e in extra}
    dropped = [e for e in dropped if id(e) not in flagged]
    pool = all_events + _outside_filters(wr, kept, events, log_group, window)
    linked = link(kept, pool, "sample", "by_group", iso)
    timed = sorted((e for e in kept + extra if e["first"] is not None), key=lambda e: (e["first"], e["sample"]))
    untimed = sorted((e for e in kept + extra if e["first"] is None),
                     key=lambda e: (min(e["hours"]), len(e["hours"]), e["count"]))[:_MAX_UNTIMED]
    dropped.sort(key=lambda e: -e["count"])

    before = None
    if _peek_before:
        before = await _peek(workload, window, events, categories, min_severity, pattern, log_group)
    # Adjacent strings intentionally form one list element (a long message split over lines).
    notes = [f"{approx_events} events have estimated counts (template counts spread over a run's time range, "  # nosemgrep: string-concat-in-list
             "or runs overlapping on part of their span)"] if approx_events else None
    return {
        "workload": workload,
        "window_start": window_start,
        "window_end": window_end,
        "categories": sorted(cat_set) if cat_set else ["all"],
        "min_severity": min_severity.upper(),
        "pattern": pattern,
        "runs_scanned": len(wr.data.get("logs", {})),
        "lines_matched": lines_matched,
        "distinct_events": len(all_events),
        "events_returned": len(timed),
        "recurring_added": sum(1 for e in timed if id(e) in flagged),
        "truncated": bool(dropped),
        "context_notes": summarize(all_events, "sample"),
        "before_window": before,
        "hint": busiest_hours_hint(all_events),
        "unusual_events_by_hour": dict(sorted(unusual_by_hour(all_events).items())),
        "distinct_events_by_hour": dict(sorted(distinct_by_hour(all_events).items())),
        "categories_seen": dict(cats_seen.most_common(30)),
        "later_related_links": linked,
        "most_frequent_dropped": [
            {"count": round(e["count"], 1), "log_group": e["first_group"], "summary": e["summary"]}
            for e in dropped[:10]
        ],
        "events": [_event_out(e, id(e) in flagged) for e in timed],
        "untimed_events": [_event_out(e, id(e) in flagged) for e in untimed],
        "coverage": coverage(wr, "logs", log_group, notes),
        "criteria": {"counting": criteria_counting(),
                     "unusual": "an event seen in only one UTC hour; kept first when truncated",
                     "recurring_added_limit": RECURRING_LIMIT,
                     "later_related": f"one-off events link the recurring message from the same log group with word "
                                      f"overlap >= {MIN_OVERLAP} that continues after them"},
    }


def _outside_filters(wr, kept, events, log_group, window) -> list[dict]:
    """Recurring messages in the log groups of kept one-off events that the category/severity/pattern filters
    left out, so later_related can show what came next whatever the caller filtered on (for example, a
    recovery line in another category than the failure the caller filtered on). Counts are not merged across runs here, so they
    are left out."""
    groups = {g for e in kept if len(e["hours"]) == 1 for g in e["by_group"]}
    if not groups:
        return []
    side: dict = {}
    for r in wr.runs:
        data = wr.get("logs", r)
        if data is None:
            continue
        run_iv = catalog.interval(r)
        for group, gtext in compressed_text(data):
            if group not in groups:
                continue
            for b in parse_blocks(gtext, group):
                for line, _w, _k, point, span, seen in line_events(b, run_iv):
                    key = line_shape(line)
                    if key in events:
                        continue
                    hours = evidence_hours(run_iv, window, point, span)
                    if not hours:
                        continue
                    e = side.setdefault(key, {"sample": line[:_MAX_LINE], "by_group": {}, "hours": set(),
                                              "times": [], "first": None, "last": None, "count": None,
                                              "outside_filters": True})
                    e["by_group"][group] = 0
                    e["hours"] |= hours
                    if seen is not None and window[0] <= seen < window[1]:
                        if len(e["times"]) < 5000:
                            e["times"].append(seen)
                        e["first"] = seen if e["first"] is None or seen < e["first"] else e["first"]
                        e["last"] = seen if e["last"] is None or seen > e["last"] else e["last"]
    return [e for e in side.values() if len(e["hours"]) > 1 and e["last"] is not None]


async def _peek(workload, window, events, categories, min_severity, pattern, log_group) -> dict | None:
    """If the window opens in the middle of activity, look at the hour before it with the same filters.

    Example: a whole-day timeline that begins at 00:07 misses a stop sequence that started at 23:57 the
    day before. Triggered when an event seen in only one hour falls in the window's first hour;
    reported only when the hour before has at least MIN_BEFORE events that never occur inside the window.
    """
    first_hour = window[0].strftime("%Y-%m-%dT%H")
    if not any(len(e["hours"]) == 1 and first_hour in e["hours"] for e in events.values()):
        return None
    start = window[0] - timedelta(hours=1)
    r = await get_timeline(workload, iso(start), iso(window[0]), categories, min_severity, pattern, log_group,
                           max_events=200, _peek_before=False)
    if "error" in r:
        return None
    # Compare the same truncated samples on both sides (event keys use the full line).
    inside = {line_shape(e["sample"]) for e in events.values()}
    only_before = [e for e in r["events"] + r["untimed_events"] if line_shape(e["sample"]) not in inside]
    if len(only_before) < MIN_BEFORE:
        return None
    only_before.sort(key=lambda e: e.get("first_ts") or "")
    return {
        "window_start": iso(start), "window_end": iso(window[0]),
        "events_not_in_window": len(only_before),
        "first_events": [{k: e.get(k) for k in ("first_ts", "sample") if e.get(k)} for e in only_before[:5]],
        "hint": (f"{len(only_before)} matching events in the hour before window_start never occur inside the window, "
                 "and the window's first hour already has one-off events: the sequence may have started earlier. "
                 "Call again with an earlier window_start to see it."),
    }
