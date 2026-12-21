# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Selection shared by get_timeline and search when there are more items than the caller asked for.

Items are merged across the hours of a window, so each one knows which hours it was
seen in. An item seen in only one hour is "unusual": routine messages repeat every hour,
while a restart, failover or outage produces messages that appear only when it happens.

Selection gives each hour a share of the budget in proportion to its unusual items,
then fills each share with that hour's items ranked unusual first, then rarest, then
most severe. A busy hour therefore cannot crowd out a quieter but unusual one, and
routine hours get few or no slots.
"""

from datetime import datetime, timedelta

from core.logblocks import SEVERITY_RANK

RECURRING_LIMIT = 15


def first_hour(item: dict) -> str:
    return item.get("first_hour") or min(item["hours"])


def rank_key(item: dict):
    """Table-dump rows last; then unusual (fewest hours) first, rarest, most severe."""
    return (item.get("table_dump", False), len(item["hours"]), item["count"],
            -SEVERITY_RANK.get(item["severity"], 1))


def hours_compact(hours) -> str:
    """{"2026-11-04T02", "2026-11-04T03", "2026-11-04T05"} -> "11-04T02-03, 11-04T05".

    Consecutive hours become ranges; a range crossing midnight shows both dates.
    """
    ts = sorted(datetime.strptime(h[:13], "%Y-%m-%dT%H") for h in hours)
    if not ts:
        return ""
    runs, start, prev = [], ts[0], ts[0]
    for t in ts[1:]:
        if t - prev != timedelta(hours=1):
            runs.append((start, prev))
            start = t
        prev = t
    runs.append((start, prev))
    out = []
    for a, b in runs:
        left = a.strftime("%m-%dT%H")
        if a == b:
            out.append(left)
        elif a.date() == b.date():
            out.append(f"{left}-{b.strftime('%H')}")
        else:
            out.append(f"{left}-{b.strftime('%m-%dT%H')}")
    return ", ".join(out)


def recurring(items: list[dict], kept: list[dict], limit: int = RECURRING_LIMIT) -> list[dict]:
    """Items seen in several hours that are not in the kept list, most widespread first.

    Steady states ("replication in sync every hour") are what unusual-first selection
    drops, and they are often the answer to "when did it recover?". Always surfacing
    them keeps truncation from looking like absence.
    """
    chosen = {id(i) for i in kept}
    rest = [i for i in items if id(i) not in chosen and len(i["hours"]) > 1 and not i.get("table_dump")]
    rest.sort(key=lambda i: (-len(i["hours"]), -i["count"]))
    return rest[:limit]


def unusual_by_hour(items: list[dict]) -> dict:
    out: dict = {}
    for it in items:
        if len(it["hours"]) == 1 and not it.get("table_dump"):
            h = next(iter(it["hours"]))
            out[h] = out.get(h, 0) + 1
    return out


def distinct_by_hour(items: list[dict]) -> dict:
    out: dict = {}
    for it in items:
        h = first_hour(it)
        out[h] = out.get(h, 0) + 1
    return out


def select(items: list[dict], budget: int) -> tuple[list[dict], list[dict]]:
    """Return (kept, dropped). Each item needs hours (set of hour labels), count, severity."""
    if len(items) <= budget:
        return items, []
    weights = unusual_by_hour(items) or distinct_by_hour(items)
    total = sum(weights.values())
    quotas = {h: budget * w // total for h, w in weights.items()}
    # Hand out the rounding remainder to the hours with the largest weights.
    for h, _ in sorted(weights.items(), key=lambda kv: -kv[1])[: budget - sum(quotas.values())]:
        quotas[h] += 1

    by_hour: dict = {}
    for it in sorted(items, key=rank_key):
        by_hour.setdefault(first_hour(it), []).append(it)

    kept, leftovers = [], []
    for h, bucket in by_hour.items():
        q = quotas.get(h, 0)
        kept.extend(bucket[:q])
        leftovers.extend(bucket[q:])
    # Unused quota (hours with fewer items than their share) goes to the best leftovers.
    leftovers.sort(key=rank_key)
    kept.extend(leftovers[: budget - len(kept)])
    chosen = {id(i) for i in kept}
    return kept, [i for i in items if id(i) not in chosen]


def busiest_hours_hint(items: list[dict], top: int = 3) -> str | None:
    """Plain-language pointer to where the unusual activity is."""
    u = unusual_by_hour(items)
    if len(u) < 2:
        return None
    best = sorted(u.items(), key=lambda kv: -kv[1])[:top]
    hours = ", ".join(f"{h[:13]} ({n})" for h, n in best)
    return (f"Most unusual activity (events seen in only one hour): {hours}. "
            "For more detail, narrow the window to those hours.")
