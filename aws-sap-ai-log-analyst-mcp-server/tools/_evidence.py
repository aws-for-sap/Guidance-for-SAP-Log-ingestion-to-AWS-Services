# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Turn parsed compressed-log entries into counting contributions (see core/ledger.py).

Event identity, per log group:
- A preserved raw line of a rare event is one event: key ("R", exact line). With its own timestamp
  it is a point, so the same line seen by two overlapping runs is counted once, exactly.
- A template's count (aggregated, multi-line, one-liner, noise) is key ("T", template shape),
  spread over its Period/Range when given, else over the run's time range.
- A sample line of a template stands for its share of the template's count: key ("S", template
  shape, line shape), spread like the template.
"""

from datetime import datetime, timedelta

from core.ledger import POINT_TOLERANCE, hour_floor, hours_touched, intersect
from core.logblocks import Block, extract_timestamp, line_shape, line_weights

HOUR_FMT = "%Y-%m-%dT%H"


def template_shape(b: Block) -> str:
    return line_shape(b.template or " -> ".join(b.templates) or b.description or "")


def span_of(b: Block):
    if b.period_start is None and b.period_end is None:
        return None
    return (b.period_start, b.period_end)


def line_time(line: str, run_iv) -> datetime | None:
    """A raw line's own timestamp. Lines without a year (syslog) take the year that puts them in the run."""
    rs, re_ = run_iv
    ts = extract_timestamp(line, rs.year)
    if ts is not None and re_.year != rs.year and not (rs - timedelta(days=1) <= ts <= re_ + timedelta(days=1)):
        alt = extract_timestamp(line, re_.year)
        if alt is not None:
            ts = alt
    return ts


def line_events(b: Block, run_iv):
    """[(line, weight, event_key, point, span, seen)] for each preserved line of a block.

    seen is the line's own timestamp. For rare events it is also the point the event is counted
    at; a template's sample line only proves the message occurred then (first/last seen), while
    its share of the count is spread like the template.
    """
    out = []
    span = span_of(b)
    # is_templated is a @property (core/logblocks.py), so no call is intended.
    tshape = template_shape(b) if b.is_templated else None  # nosemgrep: is-function-without-parentheses
    for line, w in zip(b.raw_lines, line_weights(b)):
        seen = line_time(line, run_iv)
        if seen is not None and not (run_iv[0] - timedelta(hours=1) <= seen < run_iv[1] + timedelta(hours=1)):
            seen = None
        if w <= 0:
            continue
        # is_templated is a @property (core/logblocks.py), so no call is intended.
        if b.is_templated:  # nosemgrep: is-function-without-parentheses
            out.append((line, w, ("S", tshape, line_shape(line)), None, span, seen))
        else:
            out.append((line, w, ("R", line), seen, None, seen))
    return out


def template_event(b: Block):
    """(event_key, count, span) for a templated block's whole count."""
    return ("T", template_shape(b)), b.occurrences, span_of(b)


def evidence_hours(run_iv, window, point=None, span=None) -> set[str]:
    """UTC hour labels where a contribution has evidence inside the window.

    Places the contribution exactly as Ledger.add does (same tolerance, each Period end checked on its own),
    so the hours shown always match where the count is. A Period's last-seen time is inclusive."""
    if point is not None and run_iv[0] - POINT_TOLERANCE <= point < run_iv[1] + POINT_TOLERANCE:
        return {hour_floor(point).strftime(HOUR_FMT)} if window[0] <= point < window[1] else set()
    rs, re_ = run_iv
    a, b = rs, re_
    if span:
        s0, s1 = span
        if s0 is not None and rs - POINT_TOLERANCE <= s0 < re_ + POINT_TOLERANCE:
            a = s0
        if s1 is not None and a <= s1 <= re_ + POINT_TOLERANCE:
            if s0 is not None and s1 == a:
                return {hour_floor(a).strftime(HOUR_FMT)} if window[0] <= a < window[1] else set()
            b = s1 + timedelta(microseconds=1)      # last seen is inclusive
        if b <= a:
            a, b = rs, re_
    clipped = intersect([(a, b)], window)
    if not clipped:
        return set()
    return {h.strftime(HOUR_FMT) for h in hours_touched(*clipped[0])}
