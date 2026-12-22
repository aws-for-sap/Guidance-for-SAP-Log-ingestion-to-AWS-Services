# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""compare_periods tool — what is new, gone or changed in rate between two windows.

Answers "did X introduce anything new?" without the caller having to guess error names: every
message (compressed-log template, or the masked shape of a preserved raw line) seen in either
window is compared by occurrences per hour of covered log time.

- Templates are the stable identity of a message. Preserved raw lines (rare events, no template)
  are keyed by line_shape (timestamps, ids and numbers masked).
- Counts follow the counting rule in core/ledger.py: runs over different log groups add up, runs over
  the same log group and time are counted once, and only the part of each run inside the window
  counts (events with their own timestamp exactly; template counts spread over Period or run).
- Rates divide by hours_with_data: the hours of the window that some run covered with compressed
  logs (coverage.hours_with_data), so gaps don't look like drops.
- A burst of unique preserved lines from one entry (e.g. a startup trace) would list hundreds of
  "new" messages; in the new/gone lists they are grouped into one item per entry with a line count.
- The before window is extended backward to at least min_before_hours (default 24), keeping
  before_end fixed: short baselines make routine jobs that run a few times a day look new.
- New/gone candidates are also matched by word skeleton and template wildcards, so one message in
  two formats (a raw line in one period, a template in the other) isn't new or gone.
- gone lists only messages seen in at least gone_min_hours (default 2) before-window hours.
"""

import logging
import re
from datetime import timedelta

from core.annotators import RunAnnotator, summarize
from core.errors import build_error, INVALID_INPUT
from core.ledger import Ledger, iso, seconds
from core.logblocks import SEVERITY_RANK, block_text, line_shape, parse_blocks
from core.partition import parse_window
from tools import catalog
from tools._evidence import evidence_hours, line_events, span_of, template_event, template_shape
from tools._select import hours_compact
from tools._window import WindowError, compressed_text, coverage, criteria_counting, group_matches, read_window

logger = logging.getLogger(__name__)
TOOL_NAME = "compare_periods"
_MAX_TEXT = 240
_MAX_SUMMARY = 160
_PERSISTING_SHOWN = 15


def _iso(dt):
    return iso(dt)


def _collect(workload, start, end, cats, min_rank, log_group):
    """{key: entry} for one window, plus (hours_with_data, coverage, sample_shapes)."""
    wr = read_window(workload, start, end, ("logs",))
    window = wr.window
    ledger = Ledger()
    entries: dict = {}
    sample_shapes: set = set()      # raw sample shapes of templated entries, to match preserved lines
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
                if b.severity_rank < min_rank or (cats and b.category not in cats):
                    continue
                # is_templated is a @property (core/logblocks.py), so no call is intended.
                if b.is_templated:  # nosemgrep: is-function-without-parentheses
                    sample_shapes.update(line_shape(l) for l in b.raw_lines)
                    ekey, n, span = template_event(b)
                    text = b.template or " -> ".join(b.templates) or b.description
                    units = [(f"T:{template_shape(b)}", ekey, n, span, None, text, None)]
                    all_ts = [u[5] for u in line_events(b, run_iv) if u[5] is not None]
                    seen_ts = [t for t in all_ts if window[0] <= t < window[1]]
                    outside_ts = len(all_ts) - len(seen_ts)
                else:
                    evs = line_events(b, run_iv)
                    units = [(f"L:{line_shape(l)}", ekey, w, None, point, l, (r["run_id"], group, b.description))
                             for l, w, ekey, point, _s, _seen in evs]
                    # Lines without their own time (dump fragments, stack traces) take the entry's timed lines as
                    # evidence of when they happened.
                    block_ts = [u[3] for u in evs if u[3] is not None]
                    block_in = sum(1 for t in block_ts if window[0] <= t < window[1])
                    block_out = len(block_ts) - block_in
                    if not units:                    # header without preserved lines: one event
                        units = [(f"L:{line_shape(b.description)}", ("D", line_shape(b.description)),
                                  b.occurrences, None, None, b.description, (r["run_id"], group, b.description))]
                    seen_ts, outside_ts = [], (block_out if not block_in else 0)
                for key, ekey, n, span, point, text, blk in units:
                    hours = evidence_hours(run_iv, window, point, span)
                    if not hours:
                        continue
                    e = entries.get(key)
                    if e is None:
                        entries[key] = e = {"key": key, "refs": set(), "groups": [], "severity": b.severity,
                                            "category": b.category, "summary": b.description[:_MAX_SUMMARY],
                                            "text": text[:_MAX_TEXT], "full": text, "hours": set(), "block": blk,
                                            "seen": []}
                    e["seen"].extend(seen_ts)
                    e["outside_ts"] = e.get("outside_ts", 0) + outside_ts
                    # is_templated is a @property (core/logblocks.py), so no call is intended.
                    if not b.is_templated and point is None and block_in:  # nosemgrep: is-function-without-parentheses
                        e["timed_in"] = True             # its entry has timed lines inside the window
                    e["context"] = e.get("context") or note.note(text)
                    ledger.add(group, ekey, r["run_id"], run_iv, n, span=span, point=point)
                    e["refs"].add((group, ekey))
                    e["hours"] |= hours
                    if group not in e["groups"]:
                        e["groups"].append(group)
                    if b.severity_rank > SEVERITY_RANK.get(e["severity"], 1):
                        e["severity"] = b.severity
    approx = 0
    for k in list(entries):
        e = entries[k]
        total, first, last, ap = 0.0, None, None, False
        for g, ek in e["refs"]:
            m = ledger.merge(g, ek, window)
            total += m.count
            ap |= m.approximate
            if m.first is not None:
                first = m.first if first is None or m.first < first else first
            if m.last is not None:
                last = m.last if last is None or m.last > last else last
        if total <= 0.05:
            del entries[k]
            continue
        if e["seen"]:
            first = min([first, *e["seen"]] if first else e["seen"])
            last = max([last, *e["seen"]] if last else e["seen"])
        e.update(count=total, first_ts=first, last_ts=last, approximate=ap)
        # Only an estimate puts this message in the window: its count was spread over a run that overlaps the
        # window edge, and every timestamp its sample lines carry is outside the window.
        # Or it has no time at all and its count is an estimate from a run that only partly overlaps the window.
        if ap and not e["seen"] and first is None and not e.get("timed_in"):
            e["estimated_only"] = "timestamps_outside_window" if e.get("outside_ts") else "no_timestamp_run_at_window_edge"
        approx += ap
    # Adjacent strings intentionally form one list element (a long message split over lines).
    notes = [f"{approx} messages have estimated counts (template counts spread over a run's time range, or runs "  # nosemgrep: string-concat-in-list
             "overlapping on part of their span)"] if approx else None
    cov = coverage(wr, "logs", log_group, notes)
    # Unrounded covered hours for rates (coverage.hours_with_data is rounded to 0.1 h, which distorts short windows).
    return entries, seconds(wr.covered.get("logs", [])) / 3600, cov, sample_shapes, wr


_LONG_WORD = re.compile(r"[A-Za-z_]{5,}")


def _below_filter_presence(wr, candidates: list[dict], cats, min_rank, log_group) -> dict:
    """{key: {severity, count, hours}} for candidate messages that occur in wr's window in entries the
    severity/category filters left out. Severity labels are an early, per-run classification (§5.2), so the
    same message can be WARNING in one run and ERROR in another; without this it would look new or gone.
    Entries that contain none of the candidates' longest words are skipped (a set test on each entry's words,
    which is much faster than a regex alternation of hundreds of words)."""
    want = {e["key"] for e in candidates}
    words = {max(_LONG_WORD.findall(_PLACEHOLDER.sub(" ", e["full"])) or [""], key=len) for e in candidates}
    words = {w for w in words if w}
    if not want or not words:
        return {}

    found: dict = {}
    for r in wr.runs:
        data = wr.get("logs", r)
        if data is None:
            continue
        run_iv = catalog.interval(r)
        for group, gtext in compressed_text(data):
            if not group_matches(group, log_group):
                continue
            for b in parse_blocks(gtext, group):
                if b.severity_rank >= min_rank and not (cats and b.category not in cats):
                    continue                      # already compared
                if words.isdisjoint(_LONG_WORD.findall(block_text(b))):
                    continue                      # none of the candidates' words: can't match
                # is_templated is a @property (core/logblocks.py), so no call is intended.
                if b.is_templated:  # nosemgrep: is-function-without-parentheses
                    units = [(f"T:{template_shape(b)}", b.occurrences, span_of(b), None)]
                else:
                    units = [(f"L:{line_shape(l)}", w, None, p) for l, w, _k, p, _s, _seen in line_events(b, run_iv)]
                for key, n, span, point in units:
                    if key not in want:
                        continue
                    hours = evidence_hours(run_iv, wr.window, point, span)
                    if not hours:
                        continue
                    f = found.setdefault(key, {"severity": set(), "count": 0, "hours": set()})
                    f["severity"].add(b.severity)
                    f["count"] += n
                    f["hours"] |= hours
    return found


_PLACEHOLDER = re.compile(r"<\*>|<<[A-Z]+>>|<\([^)]*\)>")


def _template_parts(entries: dict) -> dict:
    """{template key: [literal parts]}: the text between placeholders, for matching preserved raw lines.

    The parts come from lake text, so they are matched with str.find in order (linear time), not with a
    regular expression built from them."""
    out = {}
    for key, e in entries.items():
        if not key.startswith("T:"):
            continue
        parts = [p.strip() for p in _PLACEHOLDER.split(e["full"]) if len(p.strip()) >= 4]
        if len(parts) >= 1 and sum(map(len, parts)) >= 20:      # skip near-empty templates like "<*> <*>"
            out[key] = parts
    return out


def _parts_in_order(text: str, parts: list) -> bool:
    """True if every part occurs in text, in order, within one line. Same result as searching for
    'part1.*?part2.*?...' (where . does not match a newline), in linear time."""
    for segment in text.split("\n"):
        pos = 0
        for p in parts:
            i = segment.find(p, pos)
            if i < 0:
                break
            pos = i + len(p)
        else:
            return True
    return False


def _matches_template(line: str, templates: dict) -> bool:
    return any(_parts_in_order(line, parts) for parts in templates.values())


def _template_has_raw_lines(parts, entries: dict) -> bool:
    return parts is not None and any(k.startswith("L:") and _parts_in_order(e["full"], parts)
                                     for k, e in entries.items())


_WORD = re.compile(r"[A-Za-z]{3,}")
_MIN_SKELETON_WORDS = 5


def _skeleton(e: dict, is_template: bool) -> str | None:
    """Lower-case alphabetic words of a message, or None if too short to match safely.

    Templates are often cut off mid-word by the compressor, so their last word is dropped.
    """
    words = _WORD.findall(_PLACEHOLDER.sub(" ", e["full"]))
    if is_template and words:
        words = words[:-1]
    if len(words) < _MIN_SKELETON_WORDS:
        return None
    return " ".join(w.lower() for w in words)


class _SkeletonIndex:
    """Containment lookups: is a skeleton inside, or does it contain, any skeleton of a period."""

    def __init__(self, entries: dict):
        self.skeletons = [sk for k, e in entries.items() if (sk := _skeleton(e, k.startswith("T:")))]
        self.joined = "\n".join(f" {sk} " for sk in self.skeletons)

    def related(self, sk: str | None) -> bool:
        if not sk:
            return False
        if f" {sk} " in self.joined:                       # candidate inside another message
            return True
        padded = f" {sk} "
        return any(f" {o} " in padded for o in self.skeletons)   # another message inside candidate


# Word-set overlap (Jaccard) for similar_persisting. 0.9 keeps true variants (the same message with other values)
# while leaving out pairs whose difference matters (a failed vs a successful login, different exit codes).
_SIMILAR_MIN = 0.9


# Same message, different parameter: a long identical opening (masked shape, same log group) that differs only
# in its tail, such as a table name, path or ID ("... merge tokens ... : table = A" vs "... : table = B"). Word
# overlap misses these when the parameter is several words. Never linked when the differing part has a word that
# changes the meaning (failed/successful, start/stop, denied/granted, ...).
_PREFIX_MIN_TOKENS = 8
_PREFIX_MIN_SHARE = 0.75
_POLARITY = re.compile(r"\b(?:fail\w*|success\w*|succe\w*|ok|okay|error\w*|denied|deny|grant\w*|allow\w*|reject\w*|"
                       r"accept\w*|start\w*|stop\w*|up|down|true|false|enabled?|disabled?|not|no|invalid|valid|lost|"
                       r"restor\w*|recover\w*|online|offline|active|inactive|open|closed?|connected|disconnected)\b",
                       re.IGNORECASE)


_PLAIN_WORD = re.compile(r"^[(\[\"'`]*[A-Za-z][a-z]+[)\]\"'`.,;:!?]*$")   # "Gateway)", "(Bad", "word," - not "SMON_W"


def _tokens(e: dict) -> list[str]:
    return line_shape(_PLACEHOLDER.sub(" ", e["full"])).split()


def _parameter_variant(a: list[str], b: list[str]) -> float | None:
    """Share of the shorter message covered by the common opening, when the two differ only in a parameter."""
    short = min(len(a), len(b))
    p = 0
    while p < short and a[p] == b[p]:
        p += 1
    if p == short or p < _PREFIX_MIN_TOKENS or p < _PREFIX_MIN_SHARE * short:
        return None                     # identical (handled elsewhere), or too little in common
    if _POLARITY.search(" ".join(a[p:] + b[p:])):
        return None
    # The differing part must be a parameter (identifier-like tokens), not different wording: a plain word on one
    # side only ("Bad Gateway" vs "Service Unavailable") means a different message.
    # The last token is left out: compressed logs cut long lines at a fixed length ("merge" vs "mer").
    wa, wb = {t for t in a[p:-1] if _PLAIN_WORD.match(t)}, {t for t in b[p:-1] if _PLAIN_WORD.match(t)}
    if wa ^ wb:
        return None
    return p / short


def _words(e: dict) -> frozenset:
    return frozenset(w.lower() for w in _WORD.findall(_PLACEHOLDER.sub(" ", e["full"])))


class _SimilarIndex:
    """Messages of one period by word set, to link a new/gone item to a close variant in the other period."""

    def __init__(self, entries: dict):
        self.items = [(w, e) for e in entries.values() if len(w := _words(e)) >= _MIN_SKELETON_WORDS]

    def best(self, e: dict):
        """(entry, score, how) of the closest variant in the other period, or None."""
        w = _words(e)
        if len(w) < _MIN_SKELETON_WORDS:
            return None
        best, score = None, _SIMILAR_MIN
        for ow, oe in self.items:
            j = len(w & ow) / len(w | ow)
            if j >= score:
                best, score = oe, j
        if best is not None:
            return best, score, "word_overlap"
        toks, groups = _tokens(e), set(e["groups"])
        best, score = None, 0.0
        for _ow, oe in self.items:
            if not groups & set(oe["groups"]):
                continue
            share = _parameter_variant(toks, _tokens(oe))
            if share is not None and share > score:
                best, score = oe, share
        return (best, score, "parameter") if best is not None else None


def _side(e: dict | None, n_hours: int) -> dict | None:
    if e is None:
        return None
    o = {"count": round(e["count"]) if not e.get("approximate") else round(e["count"], 1),
         "count_approximate": True if e.get("approximate") else None,
         "per_hour": round(e["count"] / (n_hours or 1), 2),
         "hours": hours_compact(e["hours"]), "first_ts": _iso(e["first_ts"]),
         "last_ts": _iso(e["last_ts"]) if e["last_ts"] != e["first_ts"] else None}
    return {k: v for k, v in o.items() if v is not None}


def _group_block_lines(lst: list, side: int) -> list:
    """Merge new/gone items that are raw lines of the same block into one entry with a line count."""
    out, by_block = [], {}
    for t in lst:
        e = t[side]
        blk = e.get("block")
        if blk is None:
            out.append(t)
            continue
        g = by_block.get(blk)
        if g is None:
            g = by_block[blk] = {**e, "lines": 0, "count": 0, "hours": set(), "first_ts": None, "last_ts": None}
            out.append(tuple(g if x is e else x for x in t))   # the entry appears as its side and as sort ref
        g["lines"] += 1
        g["count"] += e["count"]
        if e["first_ts"] is not None and (g["first_ts"] is None or e["first_ts"] < g["first_ts"]):
            g["text"] = e["text"]          # the group shows its earliest line
        g["hours"] |= e["hours"]
        for k, better in (("first_ts", min), ("last_ts", max)):
            vals = [v for v in (g[k], e[k]) if v is not None]
            g[k] = better(vals) if vals else None
    return out


def _relabeled(side: str, e: dict, f: dict, nb, na) -> dict:
    """A message present in both windows whose severity label differs, so it is neither new nor gone."""
    n_other = nb if side == "before" else na
    other = {"severity": "/".join(sorted(f["severity"])), "count": round(f["count"], 1),
             "per_hour": round(f["count"] / (n_other or 1), 2), "hours": hours_compact(f["hours"]),
             "count_note": "not merged across overlapping runs"}
    this = _side(e, na if side == "before" else nb)
    o = {"severity": e["severity"], "category": e["category"], "summary": e["summary"], "message": e["text"],
         "log_group": e["groups"][0], "also_in": e["groups"][1:] or None,
         "before": other if side == "before" else this, "after": this if side == "before" else other,
         "note": f"also in the {side} window, labeled {other['severity']} there (severity labels are an early, "
                 "per-run classification), so it is not new or gone", "context": e.get("context")}
    return {k: v for k, v in o.items() if v is not None}


def _item(e_before, e_after, nb, na) -> dict:
    ref = e_after or e_before
    groups = ref["groups"]
    o = {
        "severity": ref["severity"],
        "category": ref["category"],
        "summary": ref["summary"],
        "message": ref["text"],
        "log_group": groups[0],
        "also_in": groups[1:],
        "before": _side(e_before, nb),
        "after": _side(e_after, na),
        "lines": ref.get("lines") if ref.get("lines", 0) > 1 else None,
        "context": ref.get("context"),
    }
    return {k: v for k, v in o.items() if v not in (None, [])}


async def compare_periods(
    workload: str,
    before_start: str,
    before_end: str,
    after_start: str,
    after_end: str,
    min_severity: str = "WARNING",
    categories: list[str] | None = None,
    log_group: str | None = None,
    change_factor: float = 2.0,
    max_items: int = 40,
    min_before_hours: int = 24,
    gone_min_hours: int = 2,
) -> dict:
    """Messages new, gone, increased or decreased between two windows (after compared with before)."""
    if not workload:
        return build_error(TOOL_NAME, INVALID_INPUT, "workload is required")
    if (min_severity or "").upper() not in SEVERITY_RANK:
        return build_error(TOOL_NAME, INVALID_INPUT,
                           f"min_severity must be one of {', '.join(SEVERITY_RANK)}; got '{min_severity}'")
    if change_factor <= 1:
        return build_error(TOOL_NAME, INVALID_INPUT, "change_factor must be > 1")
    if not 1 <= max_items <= 500:
        return build_error(TOOL_NAME, INVALID_INPUT, "max_items must be 1-500")
    if not 0 <= min_before_hours <= 24 * 31:
        return build_error(TOOL_NAME, INVALID_INPUT, "min_before_hours must be 0-744")
    if gone_min_hours < 1:
        return build_error(TOOL_NAME, INVALID_INPUT, "gone_min_hours must be >= 1")
    try:
        b_start_dt, b_end_dt, _, _ = parse_window(before_start, before_end)
        parse_window(after_start, after_end)
    except ValueError as e:
        return build_error(TOOL_NAME, INVALID_INPUT, str(e))
    extended_from = None
    if b_end_dt - b_start_dt < timedelta(hours=min_before_hours):
        extended_from = before_start
        before_start = (b_end_dt - timedelta(hours=min_before_hours)).isoformat().replace("+00:00", "Z")
    cats = None if not categories or any(c.lower() == "all" for c in categories) else {c.strip() for c in categories}
    min_rank = SEVERITY_RANK[min_severity.upper()]

    try:
        before, nb, cov_b, before_samples, wr_b = _collect(workload, before_start, before_end, cats, min_rank, log_group)
        after, na, cov_a, after_samples, wr_a = _collect(workload, after_start, after_end, cats, min_rank, log_group)
    except WindowError as e:
        return build_error(TOOL_NAME, e.code, str(e))

    before_templates, after_templates = _template_parts(before), _template_parts(after)
    before_skel, after_skel = _SkeletonIndex(before), _SkeletonIndex(after)
    new, gone, up, down, same = [], [], [], [], []
    gone_one_off = 0
    for key in sorted(before.keys() | after.keys()):
        b, a = before.get(key), after.get(key)
        # A message can be a template in one period and a preserved raw line in the other
        # (the compressor decides per run). A raw line matching the other period's template
        # samples is the same message, not new or gone.
        if b is None and key.startswith("L:") and key[2:] in before_samples:
            continue
        if a is None and key.startswith("L:") and key[2:] in after_samples:
            continue
        if b is None and key.startswith("L:") and _matches_template(a["full"], before_templates):
            continue
        if a is None and key.startswith("L:") and _matches_template(b["full"], after_templates):
            continue
        # ...and the template side: a template only in one period whose message appears as raw lines
        # in the other period is persisting too.
        if b is None and key.startswith("T:") and _template_has_raw_lines(after_templates.get(key), before):
            continue
        if a is None and key.startswith("T:") and _template_has_raw_lines(before_templates.get(key), after):
            continue
        # Same words in another format (e.g. a template that keeps a literal process or thread ID)
        if b is None and before_skel.related(_skeleton(a, key.startswith("T:"))):
            continue
        if a is None and after_skel.related(_skeleton(b, key.startswith("T:"))):
            continue
        if a is None and len(b["hours"]) < gone_min_hours:
            gone_one_off += 1
            continue
        if b is None:
            new.append((a, b, a))
        elif a is None:
            gone.append((a, b, b))
        else:
            rb, ra = b["count"] / (nb or 1), a["count"] / (na or 1)
            ratio = ra / rb if rb else float("inf")
            # Require a real change in volume too, so 1/hour -> 2/hour isn't flagged.
            if ratio >= change_factor and ra - rb >= 1:
                up.append((a, b, a, ratio))
            elif ratio <= 1 / change_factor and rb - ra >= 1:
                down.append((a, b, b, ratio))
            else:
                same.append((a, b, a))

    # Messages "new" or "gone" only because their severity label changed between runs.
    relabeled = []
    seen_b = _below_filter_presence(wr_b, [t[0] for t in new], cats, min_rank, log_group)
    seen_a = _below_filter_presence(wr_a, [t[1] for t in gone], cats, min_rank, log_group)
    if seen_b or seen_a:
        keep_new, keep_gone = [], []
        for t in new:
            f = seen_b.get(t[0]["key"])
            (relabeled.append(("before", t[0], f)) if f else keep_new.append(t))
        for t in gone:
            f = seen_a.get(t[1]["key"])
            (relabeled.append(("after", t[1], f)) if f else keep_gone.append(t))
        new, gone = keep_new, keep_gone

    # New only by estimate (see _collect): their own timestamps put them outside the after window, for example
    # startup messages from 01:00-01:05 in an after window that starts at 01:13. Listed apart, not as new.
    estimated_only = [t for t in new if t[0].get("estimated_only")]
    new = [t for t in new if not t[0].get("estimated_only")]

    n_new_messages, n_gone_messages = len(new), len(gone)
    new = _group_block_lines(new, 0)
    gone = _group_block_lines(gone, 1)
    sev = lambda e: -SEVERITY_RANK.get(e["severity"], 1)
    # Within a severity, messages with a timestamp inside the window come first: they are placed in
    # time and confirmed in the window. Undated fragments (e.g. stack-trace lines) follow.
    dated = lambda e: 0 if e["first_ts"] is not None else 1
    new.sort(key=lambda t: (sev(t[2]), dated(t[0]), -t[0]["count"]))
    gone.sort(key=lambda t: (sev(t[2]), dated(t[1]), -t[1]["count"]))
    up.sort(key=lambda t: (-t[3], sev(t[2])))
    down.sort(key=lambda t: (t[3], sev(t[2])))
    same.sort(key=lambda t: -(t[0]["count"] + t[1]["count"]))

    sim_before, sim_after = _SimilarIndex(before), _SimilarIndex(after)

    def items(lst, limit):
        out = []
        for t in lst[:limit]:
            it = _item(t[1], t[0], nb, na)
            # A new item may be a variant of a message seen before (and a gone one of a message still
            # present after): link the closest one so the item isn't read as the message's first or last sign.
            if t[1] is None or t[0] is None:
                hit = sim_before.best(t[0]) if t[1] is None else sim_after.best(t[1])
                if hit:
                    oe, score, how = hit
                    other_n = nb if t[1] is None else na
                    sp = {"message": oe["text"], "in": "before" if t[1] is None else "after",
                          "count": round(oe["count"], 1), "per_hour": round(oe["count"] / (other_n or 1), 2)}
                    if how == "parameter":
                        sp["same_message_other_parameter"] = True
                        sp["shared_opening"] = round(score, 2)
                        sp["note"] = ("the same message with a different parameter (table, path, ID) is in the other "
                                      "window: the issue is ongoing, not new or gone")
                    else:
                        sp["word_overlap"] = round(score, 2)
                        sp["note"] = "a close variant of this message is in the other window; it may be the same issue"
                    it["similar_persisting"] = sp
            if len(t) == 4:
                it["change"] = "x" + (f"{t[3]:.1f}" if t[3] != float("inf") else "inf")
            out.append(it)
        return out

    truncated = {name: len(lst) - limit for name, lst, limit in
                 (("new", new, max_items), ("gone", gone, max_items), ("increased", up, max_items),
                  ("decreased", down, max_items)) if len(lst) > limit}
    return {
        "workload": workload,
        "before": {"window_start": before_start, "window_end": before_end, "hours_with_data": round(nb, 2),
                   **({"extended_from": extended_from} if extended_from else {})},
        "after": {"window_start": after_start, "window_end": after_end, "hours_with_data": round(na, 2)},
        "min_severity": min_severity.upper(),
        "categories": sorted(cats) if cats else ["all"],
        "counts": {"new": len(new), "gone": len(gone), "severity_changed": len(relabeled),
                   "increased": len(up), "decreased": len(down),
                   "unchanged": len(same), "new_messages": n_new_messages, "gone_messages": n_gone_messages,
                   "gone_one_off_not_listed": gone_one_off,
                   **({"new_by_estimate_only": len(estimated_only)} if estimated_only else {})},
        "truncated": truncated or None,
        "context_notes": summarize([t[2] for t in new + gone + up + down + same] + [e for _s, e, _f in relabeled],
                                   "text"),
        "new": items(new, max_items),
        "new_by_estimate_only": [{"severity": t[0]["severity"], "message": t[0]["text"], "log_group": t[0]["groups"][0],
                                  "count": round(t[0]["count"], 1), "reason": t[0]["estimated_only"]}
                                 for t in estimated_only[:10]] or None,
        "new_by_estimate_only_note": ("not shown as new: only an estimate puts these in the after window. Their counts "
                                      "were spread over a run that only partly overlaps the window, and either every "
                                      "timestamp they carry is outside the window (timestamps_outside_window) or they "
                                      "carry none (no_timestamp_run_at_window_edge). Search their hours before calling "
                                      "them new") if estimated_only else None,
        "severity_changed": [_relabeled(side, e, f, nb, na) for side, e, f in relabeled[:max_items]],
        "gone": items(gone, max_items),
        "increased": items(up, max_items),
        "decreased": items(down, max_items),
        "persisting_top": items(same, _PERSISTING_SHOWN),
        "coverage": {"before": cov_b, "after": cov_a},
        "criteria": {
            "rate": "occurrences per hour of covered log time (coverage.hours_with_data) in each window",
            "change_factor": change_factor, "min_change_per_hour": 1,
            "min_before_hours": min_before_hours, "gone_min_hours": gone_min_hours,
            "min_severity": min_severity.upper(),
            "severity_source": "compressed-log labels (early classification); final severity is in the reports",
            "counting": criteria_counting(),
        },
    }
