# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Per-run message index: one small summary per run, built once from its compressed logs.

Pattern questions across many days ("same time every day?", "errors by hour of day") would need
hundreds of MB of compressed logs. Each run's summary keeps only WARNING+ entries: per log group
and message, the template count with its Period, or each preserved line's own timestamp (with a
short hash of the exact line so overlapping runs can be de-duplicated), plus a few samples.

A summary is tied to the fingerprint (ETag) of the compressed-logs object it was built from. If
the object is replaced the summary is rebuilt; summaries of runs that left the lake are ignored
(they are only looked up for runs the catalog lists). Runs can have any span; nothing here
assumes one run per hour.

Storage is local (INDEX_DIR, default ./index_cache) because the server's AWS role is read-only on
the lake. Summaries contain message samples from the logs, so treat the directory like the logs.
"""

import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import timedelta

from core import s3_client
from core.ledger import iso
from core.logblocks import SEVERITY_RANK, line_shape, parse_blocks
from tools import catalog
from tools._evidence import line_events, template_shape
from tools._window import max_object_bytes

logger = logging.getLogger(__name__)

INDEX_VERSION = "v6"      # change when the summary format changes; summaries of other versions are ignored
INDEX_MIN_SEVERITY = "WARNING"
_BUILD_BATCH = 16
_MAX_TEXT = 200
_MAX_SAMPLES = 8
_MAX_SAMPLE = 160
_MAX_POINTS = 400
_lock = threading.Lock()
_bg_lock = threading.Lock()
_bg_threads: dict[str, threading.Thread] = {}
DEFAULT_BUILD_BUDGET_S = 15.0


def _index_dir() -> str:
    root = os.environ.get("INDEX_DIR") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                         "index_cache")
    return os.path.join(root, INDEX_VERSION)


_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9@._-]{1,80}$")
_BATCH_BYTES = 256 * 1024 * 1024     # compressed logs fetched at once while building (memory bound)


def _path(workload: str, run_id: str) -> str:
    # Both come from the catalog (validated workload names, run IDs from S3 keys); checked again here so a
    # name can never leave the index folder.
    if not catalog.WORKLOAD_RE.match(workload or "") or not _SAFE_RUN_ID.match(run_id or "") or ".." in run_id:
        raise ValueError(f"unsafe index path for {workload!r}/{run_id!r}")
    return os.path.join(_index_dir(), workload, f"{run_id}.json")


def _batches(runs: list[dict]):
    """Runs in build batches of at most _BUILD_BATCH runs and _BATCH_BYTES of compressed logs."""
    batch, size = [], 0
    for r in runs:
        n = (r.get("compressed") or {}).get("size") or 0
        if batch and (len(batch) >= _BUILD_BATCH or size + n > _BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(r)
        size += n
    if batch:
        yield batch


def _hash(line: str) -> str:
    return hashlib.blake2b(line.encode("utf-8", "replace"), digest_size=8).hexdigest()


def summarize_run(data: dict, run: dict) -> dict:
    """One run's summary from its compressed-logs JSON."""
    run_iv = catalog.interval(run)
    min_rank = SEVERITY_RANK[INDEX_MIN_SEVERITY]
    groups = data.get("compressed_logs_by_group") or {}
    entries: dict = {}
    for group, text in sorted(groups.items()):
        for b in parse_blocks(text, group):
            if b.severity_rank < min_rank:
                continue
            # is_templated is a @property (core/logblocks.py), so no call is intended.
            if b.is_templated:  # nosemgrep: is-function-without-parentheses
                key = f"T:{template_shape(b)}"
                e = entries.get((group, key))
                if e is None:
                    e = entries[(group, key)] = {"k": key, "t": (b.template or " -> ".join(b.templates)
                                                                 or b.description)[:_MAX_TEXT],
                                                 "s": b.severity, "c": b.category, "g": group, "spans": [],
                                                 "x": [], "xs": set()}
                e["spans"].append([b.occurrences, iso(b.period_start), iso(b.period_end)])
                for l in b.raw_lines:
                    shape = line_shape(l)
                    if len(e["x"]) < _MAX_SAMPLES and shape not in e["xs"]:
                        e["xs"].add(shape)
                        e["x"].append(l[:_MAX_SAMPLE])
                if b.severity_rank > SEVERITY_RANK.get(e["s"], 1):
                    e["s"] = b.severity
            else:
                units = [(l, w, p) for l, w, _k, p, _s, _seen in line_events(b, run_iv)]
                if not units:                       # header without preserved lines: one event
                    units = [(b.description, b.occurrences, None)]
                for line, w, point in units:
                    key = f"L:{line_shape(line)}"
                    e = entries.get((group, key))
                    if e is None:
                        e = entries[(group, key)] = {"k": key, "t": line[:_MAX_TEXT], "s": b.severity,
                                                     "c": b.category, "g": group, "pts": [], "spans": []}
                    if len(e["pts"]) < _MAX_POINTS:
                        e["pts"].append([iso(point), w, _hash(line)])
                    elif "_ov" in e:                # past the cap: one overflow count, so files stay small
                        e["spans"][e["_ov"]][0] += w
                    else:
                        e["_ov"] = len(e["spans"])
                        e["spans"].append([w, None, None])
                    if b.severity_rank > SEVERITY_RANK.get(e["s"], 1):
                        e["s"] = b.severity
    messages = []
    for e in entries.values():
        e.pop("xs", None)
        e.pop("_ov", None)
        messages.append({k: v for k, v in e.items() if v not in (None, [])})
    return {"run_id": run["run_id"], "etag": (run.get("compressed") or {}).get("etag"),
            "log_time_range_start": run["log_time_range_start"], "log_time_range_end": run["log_time_range_end"],
            "groups_present": sorted(groups), "messages": messages}


def readable(run: dict) -> str | None:
    """None if the run's compressed logs can be indexed, else the coverage reason."""
    obj = run.get("compressed")
    if obj is None:
        if catalog.is_no_data_run(run):
            return "no_data_run"
        return "object_missing" if run["has_compressed_logs"] else "not_written"
    if obj["size"] > max_object_bytes():
        return "too_large"
    return None


def _cached(workload: str, run: dict) -> dict | None:
    try:
        with open(_path(workload, run["run_id"]), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return None
    if s.get("etag") != (run.get("compressed") or {}).get("etag"):
        return None                      # object replaced since the summary was built
    return s


def _build(workload: str, batch: list[dict]) -> tuple[dict, dict]:
    """Fetch and summarize a batch of runs. ({run_id: summary}, {run_id: failure reason})."""
    items = [(r["compressed"]["key"], r["compressed"]["etag"]) for r in batch]
    fetched, failures = s3_client.parallel_get_json_checked(items)
    out, failed = {}, {}
    for r in batch:
        key = r["compressed"]["key"]
        data = fetched.get(key)
        if data is None:
            failed[r["run_id"]] = failures.get(key, "error")
            continue
        summary = summarize_run(data, r)
        _store(workload, r["run_id"], summary)
        out[r["run_id"]] = summary
    return out, failed


def load(workload: str, runs: list[dict], budget_s: float | None = DEFAULT_BUILD_BUDGET_S) -> tuple[dict, dict, dict]:
    """Summaries for runs, building missing ones newest first within budget_s seconds.

    Returns (summaries {run_id: summary}, status {run_id: reason not available}, stats).
    At least one batch is always built; runs left when the budget runs out are built in a
    background thread (status "index_pending"). budget_s=None builds everything.
    """
    out, status, missing, from_cache = {}, {}, [], 0
    for r in runs:
        reason = readable(r)
        if reason:
            status[r["run_id"]] = reason
            continue
        cached = _cached(workload, r)
        if cached is not None:
            out[r["run_id"]] = cached
            from_cache += 1
        else:
            missing.append(r)
    missing.sort(key=lambda r: catalog.interval(r)[1], reverse=True)    # recent data matters most
    started, built, pending = time.monotonic(), 0, []
    done = 0
    for batch in _batches(missing):
        if budget_s is not None and built and time.monotonic() - started >= budget_s:
            pending = missing[done:]
            break
        done += len(batch)
        got, failed = _build(workload, batch)
        out.update(got)
        status.update(failed)
        built += len(batch)
    for r in pending:
        status[r["run_id"]] = "index_pending"
    if pending:
        build_in_background(workload, pending)
    stats = {"from_cache": from_cache, "built": built, "pending": len(pending)}
    return out, status, stats


def build_in_background(workload: str, runs: list[dict]) -> None:
    """Build summaries for runs in a daemon thread (one per workload at a time)."""
    with _bg_lock:
        t = _bg_threads.get(workload)
        if t is not None and t.is_alive():
            return

        def run():
            try:
                todo = [r for r in runs if not readable(r) and _cached(workload, r) is None]
                for batch in _batches(todo):
                    _build(workload, batch)
                logger.info("Run index: built %d summaries for %s in the background", len(todo), workload)
            except Exception:
                logger.exception("Run index background build failed for %s", workload)

        t = threading.Thread(target=run, name=f"index-{workload}", daemon=True)
        _bg_threads[workload] = t
        t.start()


def wait_for_background(timeout: float = 60.0) -> None:
    for t in list(_bg_threads.values()):
        t.join(timeout)


def warm_once(days: int) -> list[dict]:
    """Index every run whose logs end in the last `days` days of each workload (blocking)."""
    results = []
    for name in catalog.workload_names():
        try:
            end = catalog.latest_end(name)
        except Exception:
            logger.exception("Catalog refresh failed for %s", name)
            continue
        if end is None:
            continue
        try:
            runs = catalog.overlapping(name, (end - timedelta(days=days), end))
            t0 = time.monotonic()
            _, _, stats = load(name, runs, budget_s=None)
        except Exception:  # noqa: BLE001 - one bad workload must not stop the warm-up of the others
            logger.exception("Index warm-up failed for %s", name)
            continue
        results.append({"workload": name, "runs": len(runs), "built": stats["built"],
                        "seconds": round(time.monotonic() - t0, 1)})
        if stats["built"]:
            logger.info("Run index warm: %s built %d in %.0fs", name, stats["built"], time.monotonic() - t0)
    return results


def warm_recent(days: int, refresh_s: float = 900.0) -> None:
    """Keep the last `days` days of every workload indexed: startup warm-up, then every refresh_s."""
    if days <= 0:
        return

    def loop():
        while True:
            try:
                warm_once(days)
            except Exception:
                logger.exception("Run index warm-up failed")
            # Intended refresh interval of the background index warm-up thread.
            time.sleep(refresh_s)  # nosemgrep: arbitrary-sleep

    threading.Thread(target=loop, name="index-warm", daemon=True).start()


def _store(workload: str, run_id: str, summary: dict) -> None:
    try:
        catalog.write_json_atomic(_path(workload, run_id), summary)
    except (OSError, TypeError, ValueError):
        logger.exception("Could not store run index for %s/%s", workload, run_id)
