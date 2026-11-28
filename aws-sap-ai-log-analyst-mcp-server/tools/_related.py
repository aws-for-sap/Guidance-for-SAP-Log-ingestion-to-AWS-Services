# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Link a one-off event to the related recurring message that continues after it ("what came next").

Unusual-first selection keeps one-off lines (a failure, an exclusion) and can drop the recurring
line that shows the state afterwards (recovered, still failing). Example: a one-off "sync status FAILED
==> EXCLUDE" line is kept while the recurring "sync status SOK ==> possible takeover node" line that
follows it is cut, and an agent then concludes that replication never recovered.

For each kept one-off event, the closest recurring message from the same log group(s) whose last
occurrence is after the event is attached as later_related. Closeness is word-set overlap of the
message text (timestamps, numbers and placeholders ignored). Only the format is used: no content
rules, no knowledge of what the words mean.
"""

import re

_WORD = re.compile(r"[A-Za-z]{3,}")
_MASK = re.compile(r"<\*>|<<[A-Z]+>>|<\([^)]*\)>")
MIN_OVERLAP = 0.7       # word-set overlap needed to link a later recurring line to the event before it
MIN_WORDS = 5


def _words(text: str) -> frozenset:
    return frozenset(w.lower() for w in _WORD.findall(_MASK.sub(" ", text or "")))


def link(kept: list[dict], everything: list[dict], text_key: str, groups_key: str, iso, limit: int = 40,
         times_key: str = "times") -> int:
    """Set item["later_related"] on one-off kept items. Returns the number of links made.

    Items need: hours (set), first_ts/last_ts or first/last (datetime), count, the text and group fields, and
    optionally times_key (the item's exact or seen timestamps, for first_after_this_event).
    """
    def first(i):
        return i.get("first_ts", i.get("first"))

    def last(i):
        return i.get("last_ts", i.get("last")) or first(i)

    def groups(i):
        g = i.get(groups_key)
        return set(g) if g else set()

    pool = [(i, _words(i[text_key]), groups(i)) for i in everything
            if len(i["hours"]) > 1 and last(i) is not None]
    pool = [(i, w, g) for i, w, g in pool if len(w) >= MIN_WORDS]
    made = 0
    for it in kept:
        if made >= limit or len(it["hours"]) != 1 or last(it) is None:
            continue
        w, g = _words(it[text_key]), groups(it)
        if len(w) < MIN_WORDS:
            continue
        best, score = None, MIN_OVERLAP
        for other, ow, og in pool:
            if other is it or not (g & og) or last(other) <= last(it):
                continue
            if ow == w:
                continue            # same words, other numbers: a variant of this message, not what came next
            j = len(w & ow) / len(w | ow)
            # At least MIN_OVERLAP (inclusive); on a tie keep the more widespread message.
            if j >= score and (best is None or j > score or len(other["hours"]) > len(best["hours"])):
                best, score = other, j
        if best is None:
            continue
        after = [t for t in best.get(times_key) or () if t > last(it)]
        # Both assignments are used: the key is built here and rewritten below to drop None values.
        it["later_related"] = {  # nosemgrep: useless-assignment-keyed
            "message": best[text_key][:240],
            "first_after_this_event": iso(min(after)) if after else None,
            "first_ts": iso(first(best)),
            "last_ts": iso(last(best)),
            "count": round(best["count"], 1) if best.get("count") is not None else None,
            "hours_seen": len(best["hours"]),
            "word_overlap": round(score, 2),
            "outside_filters": True if best.get("outside_filters") else None,
            "note": "a related recurring message from the same log group that continues after this event; read "
                    "it to see the state afterwards (it is a different message, not a repeat of this one)",
        }
        it["later_related"] = {k: v for k, v in it["later_related"].items() if v is not None}
        made += 1
    return made
