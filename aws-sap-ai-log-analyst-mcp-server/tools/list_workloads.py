# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""list_workloads tool — workloads in the data lake with their exact run coverage (from the run catalog)."""

import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from core.cache import workload_cache
from core.ledger import iso
from tools import catalog

logger = logging.getLogger(__name__)

CACHE_KEY = "workload_list"
DEFAULT_WINDOW_DAYS = 7
_last_result: dict | None = None
_refresh_lock = threading.Lock()


async def list_workloads() -> dict:
    """List all workloads with coverage. Fresh cache is returned as is; an expired one is returned at
    once and refreshed in the background."""
    cached = workload_cache.get(CACHE_KEY)
    if cached is not None:
        return cached
    if _last_result is not None:
        refresh_in_background()
        return _last_result
    return await asyncio.to_thread(refresh)


def refresh() -> dict:
    global _last_result
    names = catalog.workload_names()
    with ThreadPoolExecutor(max_workers=8) as pool:
        workloads = [w for w in pool.map(describe, names) if w]
    result = {"count": len(workloads), "workloads": workloads,
              "default_window_rule": f"No time range from the user: use default_window (the last "
                                     f"{DEFAULT_WINDOW_DAYS} days of data) and say so."}
    workload_cache.set(CACHE_KEY, result)
    _last_result = result
    return result


def refresh_in_background() -> None:
    if not _refresh_lock.acquire(blocking=False):
        return

    def run():
        try:
            refresh()
            logger.info("Workload list cached")
        except Exception:
            logger.exception("Background workload list refresh failed")
        finally:
            _refresh_lock.release()

    threading.Thread(target=run, name="workload-refresh", daemon=True).start()


def reset() -> None:
    global _last_result
    _last_result = None


def describe(name: str) -> dict | None:
    try:
        runs = catalog.runs(name)
    except Exception:
        logger.exception("Catalog failed for %s", name)
        return {"name": name, "error": "could not list runs"}
    ivs = [catalog.interval(r) for r in runs if catalog.interval(r)]
    parts = sorted(r["partition_date"] for r in runs)
    out = {
        "name": name,
        "run_count": len(runs),
        "estimated_run_count": len(runs),       # same as run_count (the count is exact)
        "earliest_partition_date": parts[0] if parts else "",
        "latest_partition_date": parts[-1] if parts else "",
        "earliest_log_time": iso(min(a for a, _ in ivs)) if ivs else None,
        # Intervals are half-open (end + 1 s); show the inclusive last time, as in the manifests.
        "latest_log_time": iso(max(b for _, b in ivs) - timedelta(seconds=1)) if ivs else None,
        "log_group_names": len({g for r in runs for g in r["groups"]}),
        "runs_with_no_data": sum(1 for r in runs if catalog.is_no_data_run(r)),
        "run_span_hours": _span_summary(ivs),
    }
    if ivs:
        end = max(b for _, b in ivs)
        last_day = (end - timedelta(microseconds=1)).date()
        out["default_window"] = {"window_start": (last_day - timedelta(days=DEFAULT_WINDOW_DAYS - 1)).isoformat(),
                                 "window_end": last_day.isoformat()}
    return out


def _span_summary(ivs) -> dict | None:
    if not ivs:
        return None
    spans = sorted((b - a).total_seconds() / 3600 for a, b in ivs)
    return {"min": round(spans[0], 2), "median": round(spans[len(spans) // 2], 2), "max": round(spans[-1], 2)}
