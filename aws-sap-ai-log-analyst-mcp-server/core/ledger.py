# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Time intervals and the counting rule for combining runs (contract C1/C2).

Runs can have any span and can overlap. Counting rule, per log group and event key:

- Within one run, contributions add up.
- Across runs, each stretch of time is counted once: for every elementary time segment the
  estimate is the MAXIMUM over the runs that report the event there, not the sum. Runs over
  consecutive (disjoint) time therefore add up, and runs over the same time are not double counted.
- Different log groups are different sources and always add up.

A contribution is either a point (an event with its own timestamp, e.g. a preserved raw line) or
a count spread uniformly over a span (a template's Period, or the run's whole time range when the
file gives no Period). Points are exact. A spread count is exact only when its span lies wholly
inside the window or bucket being counted and no other run covers part of it; otherwise the
result is flagged approximate.

Run time ranges are inclusive at the end (log_time_range_end = ...:59:59), so they are turned
into half-open intervals [start, end + 1s).
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

ONE_SECOND = timedelta(seconds=1)
POINT_TOLERANCE = timedelta(hours=1)   # a line's own timestamp may sit slightly outside its run's range


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    s = dt.astimezone(timezone.utc).isoformat()
    return s.replace("+00:00", "Z")


def run_interval(start: str | datetime, end: str | datetime) -> tuple[datetime, datetime] | None:
    """Half-open interval for a run's inclusive [log_time_range_start, log_time_range_end]."""
    s = start if isinstance(start, datetime) else parse_iso(start)
    e = end if isinstance(end, datetime) else parse_iso(end)
    if s is None or e is None or e < s:
        return None
    try:
        return s, e + (ONE_SECOND if e.microsecond == 0 else timedelta(microseconds=1))
    except OverflowError:       # an end at 9999-12-31T23:59:59Z can't take one more second
        return None


# --- interval lists (sorted, disjoint, half-open) ---

def union(ivs) -> list[tuple[datetime, datetime]]:
    out = []
    for a, b in sorted(i for i in ivs if i and i[1] > i[0]):
        if out and a <= out[-1][1]:
            if b > out[-1][1]:
                out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def intersect(ivs, window) -> list[tuple[datetime, datetime]]:
    ws, we = window
    return [(max(a, ws), min(b, we)) for a, b in ivs if a < we and b > ws]


def subtract(ivs, minus) -> list[tuple[datetime, datetime]]:
    """ivs minus the union of minus (both need not be normalized)."""
    out, minus = [], union(minus)
    for a, b in union(ivs):
        cur = a
        for c, d in minus:
            if d <= cur or c >= b:
                continue
            if c > cur:
                out.append((cur, c))
            cur = max(cur, d)
            if cur >= b:
                break
        if cur < b:
            out.append((cur, b))
    return out


def seconds(ivs) -> float:
    return sum((b - a).total_seconds() for a, b in union(ivs))


def compact(ivs, limit: int = 12) -> str:
    """'2026-10-22T00:00–2026-10-23T05:00, ...' (UTC, minutes), at most `limit` ranges."""
    ivs = union(ivs)
    parts = []
    for a, b in ivs[:limit]:
        left = a.strftime("%Y-%m-%dT%H:%M")
        right = b.strftime("%H:%M") if a.date() == b.date() else b.strftime("%Y-%m-%dT%H:%M")
        parts.append(f"{left}–{right}")
    if len(ivs) > limit:
        parts.append(f"… {len(ivs) - limit} more ranges")
    return ", ".join(parts)


def hour_floor(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def hours_touched(a: datetime, b: datetime, cap: int = 24 * 400) -> list[datetime]:
    """Hour buckets intersecting [a, b) (b exclusive); a point (a == b) touches its own hour."""
    h = hour_floor(a)
    out = [h]
    if b <= a:
        return out
    h += timedelta(hours=1)
    while h < b and len(out) < cap:
        out.append(h)
        h += timedelta(hours=1)
    return out


# --- counting ---

@dataclass
class Merge:
    count: float = 0.0
    approximate: bool = False
    runs: set = field(default_factory=set)
    first: datetime | None = None          # exact first/last seen (points and Period spans only)
    last: datetime | None = None


class Ledger:
    """Contributions per (log_group, event_key), combined with the counting rule above."""

    def __init__(self):
        self._points = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))  # gk -> ts -> run -> n
        self._spans = defaultdict(list)          # gk -> [(a, b, run, n, exact_ends)]

    def add(self, group: str, key, run_id: str, run_iv: tuple[datetime, datetime], count: float,
            span: tuple[datetime | None, datetime | None] | None = None, point: datetime | None = None,
            ends: bool = True) -> None:
        """Record `count` occurrences of `key` in `group` reported by run `run_id`.

        point: the event's own timestamp (exact). span: the template's Period; empty or invalid
        parts fall back to the run's range. A Period with first == last is a point.
        ends=False: the span places the count but its first/last are not this key's first/last seen
        (a template sample line: the Period belongs to the template, whose variable parts differ).
        """
        if count <= 0 or run_iv is None:
            return
        gk = (group, key)
        rs, re_ = run_iv
        if point is not None and rs - POINT_TOLERANCE <= point < re_ + POINT_TOLERANCE:
            self._points[gk][point][run_id] += count
            return
        s0, s1 = (span or (None, None))
        a = s0 if s0 is not None and rs - POINT_TOLERANCE <= s0 < re_ + POINT_TOLERANCE else rs
        b = s1 if s1 is not None and a <= s1 <= re_ + POINT_TOLERANCE else re_
        # Exact only when both Period ends were used as given; a fallback to the run's range isn't a first/last seen.
        exact = s0 is not None and s1 is not None and a == s0 and b == s1
        if exact and a == b:
            if ends:
                self._points[gk][a][run_id] += count
                return
            b = a + timedelta(microseconds=1)       # a point that must not set first/last seen
        first_last = (a, b) if exact and ends else None
        if b <= a:
            a, b = rs, re_
            exact, first_last = False, None
        elif exact and count > 1:
            # A Period runs from the first to the last event, so n events span n-1 gaps. Pad half a gap
            # on each side (within the run) so the density isn't inflated by n/(n-1) where runs overlap.
            pad = (b - a) / (count - 1) / 2
            a, b = max(a - pad, rs), min(b + pad, re_)
        self._spans[gk].append((a, b, run_id, count, first_last))

    def keys(self):
        return set(self._points) | set(self._spans)

    def merge(self, group: str, key, window: tuple[datetime, datetime] | None = None) -> Merge:
        gk = (group, key)
        m = Merge()
        ws, we = window if window else (datetime.min.replace(tzinfo=timezone.utc),
                                         datetime.max.replace(tzinfo=timezone.utc))
        for ts, by_run in self._points.get(gk, {}).items():
            if not (ws <= ts < we):
                continue
            m.count += max(by_run.values())
            m.runs.update(by_run)
            m.first = ts if m.first is None or ts < m.first else m.first
            m.last = ts if m.last is None or ts > m.last else m.last
        spans = self._spans.get(gk, [])
        if spans:
            c, approx, runs, first, last = _merge_spans(spans, ws, we)
            m.count += c
            m.approximate |= approx
            m.runs |= runs
            if first is not None:
                m.first = first if m.first is None or first < m.first else m.first
            if last is not None:
                m.last = last if m.last is None or last > m.last else m.last
        return m

    def points(self, group: str, key, window: tuple[datetime, datetime]) -> list[datetime]:
        """Exact event times inside the window."""
        return sorted(ts for ts in self._points.get((group, key), {}) if window[0] <= ts < window[1])

    def distribute(self, group: str, key, window: tuple[datetime, datetime]) -> tuple[dict, bool]:
        """Counts per UTC hour bucket ({hour_start: n}) inside window, and whether any is spread."""
        gk = (group, key)
        ws, we = window
        out: dict = defaultdict(float)
        for ts, by_run in self._points.get(gk, {}).items():
            if ws <= ts < we:
                out[hour_floor(ts)] += max(by_run.values())
        spread = False
        for a, b, value in _segments(self._spans.get(gk, []), ws, we):
            hours = hours_touched(a, b)
            if len(hours) > 1:
                spread = True
            total = (b - a).total_seconds() or 1.0
            for h in hours:
                part = (min(b, h + timedelta(hours=1)) - max(a, h)).total_seconds()
                if part > 0:
                    out[h] += value * part / total
        return dict(out), spread


def _segments(spans, ws, we):
    """Elementary segments inside [ws, we) with their max-over-runs value: [(a, b, value)]."""
    if not spans:
        return []
    edges = sorted({ws, we, *(max(min(x, we), ws) for s in spans for x in (s[0], s[1]))})
    out = []
    for x, y in zip(edges, edges[1:]):
        if y <= x:
            continue
        per_run = defaultdict(float)
        for a, b, run, n, _exact in spans:
            if a < y and b > x:
                per_run[run] += n * (min(b, y) - max(a, x)).total_seconds() / (b - a).total_seconds()
        if per_run:
            out.append((x, y, max(per_run.values())))
    return out


def _merge_spans(spans, ws, we):
    runs = {s[2] for s in spans if s[0] < we and s[1] > ws}
    approx = False
    for a, b, _run, _n, _exact in spans:
        if (a < ws < b) or (a < we < b):
            approx = True            # partly outside the window: the share inside is estimated
    # Overlap between different runs with different spans is estimated (identical spans are exact).
    by_span = defaultdict(set)
    for a, b, run, _n, _e in spans:
        by_span[(a, b)].add(run)
    distinct = sorted(by_span)
    for i, (a, b) in enumerate(distinct):
        for c, d in distinct[i + 1:]:
            if c >= b:
                break
            if c < b and d > a and (by_span[(a, b)] | by_span[(c, d)]) - (by_span[(a, b)] & by_span[(c, d)]):
                approx = True
    count = sum(v for _a, _b, v in _segments(spans, ws, we))
    # First/last seen come from the Period itself, and only when it lies inside the window.
    firsts = [fl[0] for *_x, fl in spans if fl and ws <= fl[0] < we]
    lasts = [fl[1] for *_x, fl in spans if fl and ws <= fl[1] < we]
    return count, approx, runs, (min(firsts) if firsts else None), (max(lasts) if lasts else None)
