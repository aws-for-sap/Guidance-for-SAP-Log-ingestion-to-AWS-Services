# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Run catalog: every run of a workload, with its scope, from a full listing of the lake.

Contract (data-lake-contract.md):
- L2: runs are found by their own time range, never by partition folder. The partition is the
  date of log_time_range_end, so a run overlapping a window can sit in any later folder.
- L4: runs are ordered by run_start_utc (falling back to the parsed run_timestamp).
- L5: objects can be added, replaced or deleted at any time. Every listing carries ETags; a
  cached manifest scope is reused only while its ETag matches, and runs no longer listed drop out.
- L6: a run exists once its manifest exists. Analysis and compressed-logs objects are matched by
  partition path and file name (L1); has_* flags are checked against what is actually listed.
- S2/S3: log groups are grouped by name (summing lines and characters); zero-line and
  inaccessible groups are recorded so coverage can report them as gaps.

The scope cache is local (INDEX_DIR/catalog-v1/<workload>.json) because the server's AWS role is
read-only on the lake. The listing itself is repeated at most every CATALOG_TTL_S seconds.
"""

import json
import logging
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from core import config
from core import s3_client
from core.ledger import iso, parse_iso, run_interval
from core.partition import parse_run_timestamp

logger = logging.getLogger(__name__)

CATALOG_VERSION = "catalog-v1"
EXPECTED_SCHEMA = "1.0"
_RECORDS = ("manifests", "analysis", "compressed-logs")
_KEY_RE = re.compile(r"/workload=([^/]+)/year=(\d{4})/month=(\d{2})/day=(\d{2})/run_([^/]+)\.json$")
WORKLOAD_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_state: dict[str, dict] = {}            # workload -> {"listed_at", "runs", "changes", "objects"}
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_names_cache: dict = {}


def ttl_s() -> float:
    return float(os.environ.get("CATALOG_TTL_S", "60"))


def reset() -> None:
    _state.clear()
    _names_cache.clear()


def _lock(workload: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(workload, threading.Lock())


def _dir() -> str:
    root = os.environ.get("INDEX_DIR") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                         "index_cache")
    return os.path.join(root, CATALOG_VERSION)


def _disk_path(workload: str) -> str:
    return os.path.join(_dir(), f"{workload}.json")


def _load_disk(workload: str) -> dict:
    try:
        with open(_disk_path(workload), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_disk(workload: str, scopes: dict) -> None:
    p = _disk_path(workload)
    try:
        write_json_atomic(p, scopes)
    except (OSError, TypeError, ValueError):
        logger.exception("Could not store run catalog %s", p)


def write_json_atomic(path: str, data) -> None:
    """Write JSON through a unique temp file in the same folder, then rename it into place.

    Unique names keep concurrent writers (the server and scripts/build_index.py) from sharing a temp file;
    the temp file is removed if anything fails. Files are private to the server's user (0600)."""
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def workload_names() -> list[str]:
    hit = _names_cache.get("names")
    if hit and time.monotonic() - hit[0] < ttl_s():
        return hit[1]
    prefixes = s3_client.list_prefixes(f"{config.DATALAKE_PREFIX}manifests/workload=", "/")
    names = sorted(p.rstrip("/").split("workload=", 1)[1] for p in prefixes)
    _names_cache["names"] = (time.monotonic(), names)
    return names


class WorkloadNotFound(ValueError):
    def __init__(self, workload: str, names: list[str]):
        super().__init__(f"No workload named '{workload}'. Available: {', '.join(names) or 'none'}. "
                         "Use the full name.")
        self.names = names


def resolve_name(workload: str) -> str:
    """Full workload name for `workload`: the name itself, or the one workload that has it as a whole
    '-'/'_'-separated part (e.g. 'PRD' -> 'SAP-PRD-Production'). Raises WorkloadNotFound otherwise,
    listing the names (and the candidates when the short name is ambiguous)."""
    if not workload:
        raise ValueError("workload is required")
    names = workload_names()
    if workload in names:
        return workload
    want = workload.lower()
    hits = [n for n in names if want in re.split(r"[-_]", n.lower())]
    if len(hits) == 1:
        return hits[0]
    raise WorkloadNotFound(workload, hits or names)


def scope_from_manifest(m: dict, run_ts: str, partition_date: str) -> dict:
    """The parts of a manifest the tools rely on (contract §1-§2)."""
    groups: dict = {}
    bad_fields = 0
    log_groups = m.get("log_groups")
    for lg in log_groups if isinstance(log_groups, list) else []:
        if not isinstance(lg, dict) or not lg.get("name") or not isinstance(lg["name"], str):
            continue
        g = groups.setdefault(lg["name"], {"lines": 0, "chars": 0, "entries": 0, "inaccessible": 0,
                                           "cross_account": False})
        lines, chars = _count(lg.get("log_lines")), _count(lg.get("total_chars"))
        if lines is None:
            g["unknown"] = True               # missing or not a number: unknown, never read as "no lines"
            bad_fields += lg.get("log_lines") is not None
        g["lines"] += lines or 0
        g["chars"] += chars or 0
        g["entries"] += 1
        g["cross_account"] = g["cross_account"] or bool(lg.get("cross_account"))
        if not lg.get("log_lines") and lg.get("cross_account") and str(lg.get("account_id", "")).lower() == "unknown":
            g["inaccessible"] += 1
    start, end = m.get("log_time_range_start"), m.get("log_time_range_end")
    start, end = (start if isinstance(start, str) else ""), (end if isinstance(end, str) else "")
    rsu = m.get("run_start_utc")
    if parse_iso(rsu):
        rsu = iso(parse_iso(rsu))          # one UTC format, so runs sort correctly as strings
    else:
        try:
            rsu = parse_run_timestamp(run_ts).isoformat().replace("+00:00", "Z")
        except ValueError:
            rsu = None
    guidance = m.get("customer_guidance") if isinstance(m.get("customer_guidance"), dict) else {}
    scope = {
        "run_timestamp": run_ts,
        "partition_date": partition_date,
        "log_time_range_start": start or "",
        "log_time_range_end": end or "",
        "log_time_range_mode": m.get("log_time_range_mode", ""),
        "lookback_days": m.get("lookback_days"),
        "run_start_utc": rsu,
        "run_end_utc": m.get("run_end_utc"),
        "has_analysis_text": bool(m.get("has_analysis_text")),
        "has_compressed_logs": bool(m.get("has_compressed_logs")),
        "schema_version": m.get("schema_version"),
        "program_version": m.get("program_version", ""),
        "model_id": m.get("model_id", ""),
        "run_duration_seconds": m.get("run_duration_seconds"),
        "total_llm_input_chars": m.get("total_llm_input_chars"),
        "metadata": m.get("metadata") or {},
        "customer_guidance": {"focus_areas": _str_list(guidance.get("focus_areas")),
                              "ignore_areas": _str_list(guidance.get("ignore_areas"))},
        "groups": groups,
    }
    if run_interval(start or "", end or "") is None:
        scope["invalid"] = "manifest has no valid log_time_range_start/log_time_range_end"
    elif bad_fields:
        scope["invalid"] = f"{bad_fields} log_groups entries have a log_lines value that is not a number"
    return scope


def _count(v) -> int | None:
    """A non-negative integer count from a manifest field, or None when missing or not a number."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return max(v, 0)
    if isinstance(v, float) and v.is_integer():
        return max(int(v), 0)
    if isinstance(v, str) and v.strip().isascii() and v.strip().isdigit():   # "²".isdigit() is True
        return int(v.strip())
    return None


def _str_list(v) -> list[str]:
    return [str(x) for x in v] if isinstance(v, list) else []


def _list_all(workload: str) -> dict[str, dict]:
    """{record: {(partition_date, run_ts): object}} for the three record types, listed in parallel."""
    def one(record):
        objs = s3_client.list_objects(f"{config.DATALAKE_PREFIX}{record}/workload={workload}/")
        out = {}
        for o in objs:
            m = _KEY_RE.search(o["key"])
            if not m or m.group(1) != workload:
                continue
            out[(f"{m.group(2)}-{m.group(3)}-{m.group(4)}", m.group(5))] = o
        return record, out

    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(pool.map(one, _RECORDS))


def refresh(workload: str, force: bool = False) -> dict:
    """List the workload and bring the catalog up to date. Returns the state dict."""
    if not workload or not WORKLOAD_RE.match(workload):
        raise ValueError("workload must be 1-64 characters of A-Z a-z 0-9 - _")
    with _lock(workload):
        st = _state.get(workload)
        if st and not force and time.monotonic() - st["listed_at"] < ttl_s():
            return st
        listed = _list_all(workload)
        manifests = listed["manifests"]
        if not manifests:
            names = workload_names()
            if workload not in names:
                raise WorkloadNotFound(workload, names)
        disk = _load_disk(workload)
        prev_keys = set(disk)
        todo, scopes = [], {}
        for (pdate, ts), obj in manifests.items():
            cached = disk.get(obj["key"])
            if cached and cached.get("etag") == obj["etag"]:
                scopes[obj["key"]] = cached
            else:
                todo.append(((pdate, ts), obj))
        changed = sum(1 for _, o in todo if o["key"] in prev_keys)
        unreadable = 0
        if todo:
            from tools._window import max_object_bytes   # imported here: tools._window imports this module
            limit = max_object_bytes()
            readable = []
            for item in todo:
                if item[1].get("size", 0) > limit:
                    # Data lake contract G9: never load an unbounded file whole.
                    logger.info("Manifest %s not read (larger than MAX_OBJECT_MB)", item[1]["key"])
                    unreadable += 1
                else:
                    readable.append(item)
            fetched, failures = s3_client.parallel_get_json_checked([(o["key"], o["etag"]) for _, o in readable])
            for (pdate, ts), obj in readable:
                m = fetched.get(obj["key"])
                if not isinstance(m, dict):
                    # Deleted or replaced between listing and read, or not a JSON object: retried on the next
                    # listing, and counted so coverage can say runs are missing.
                    logger.info("Manifest %s not read (%s)", obj["key"], failures.get(obj["key"], "not an object"))
                    unreadable += 1
                    continue
                try:
                    scope = scope_from_manifest(m, ts, pdate)
                except (ValueError, OverflowError, TypeError, KeyError, AttributeError) as e:
                    # A malformed manifest is one unreadable run, not a broken workload.
                    logger.info("Manifest %s not read (%s: %s)", obj["key"], type(e).__name__, e)
                    unreadable += 1
                    continue
                scopes[obj["key"]] = {"etag": obj["etag"], "scope": scope}
        removed = len(prev_keys - set(manifests_keys := {o["key"] for o in manifests.values()}))
        if todo or removed or set(disk) != set(scopes):
            _save_disk(workload, scopes)
        runs = []
        dup = {}
        for (pdate, ts), obj in manifests.items():
            entry = scopes.get(obj["key"])
            if entry is None:
                continue
            run = dict(entry["scope"])
            run["manifest"] = {"key": obj["key"], "etag": obj["etag"], "size": obj["size"]}
            run["analysis"] = listed["analysis"].get((pdate, ts))
            run["compressed"] = listed["compressed-logs"].get((pdate, ts))
            run["run_id"] = ts
            dup.setdefault(ts, []).append(run)
            runs.append(run)
        for ts, rs in dup.items():          # run_timestamp is unique per the spec; keep both if not
            if len(rs) > 1:
                for r in rs:
                    r["run_id"] = f"{ts}@{r['partition_date']}"
                    r["duplicate_run_timestamp"] = True
        runs.sort(key=sort_key)
        new = sum(1 for _, o in todo if o["key"] not in prev_keys)
        st = {"listed_at": time.monotonic(), "runs": runs, "by_id": {r["run_id"]: r for r in runs},
              "changes": {"new_runs": new, "changed_runs": changed, "removed_runs": removed,
                          "unreadable_manifests": unreadable}
              if (prev_keys or st) else {"new_runs": 0, "changed_runs": 0, "removed_runs": 0,
                                         "unreadable_manifests": unreadable},
              "manifest_keys": manifests_keys}
        _state[workload] = st
        return st


def sort_key(run: dict):
    t = parse_iso(run.get("run_start_utc"))
    return (t.timestamp() if t else 0.0, run["run_timestamp"])


def runs(workload: str) -> list[dict]:
    return refresh(workload)["runs"]


def get_run(workload: str, run_timestamp: str, partition_date: str | None = None) -> dict | None:
    st = refresh(workload)
    r = st["by_id"].get(run_timestamp)
    if r is None and partition_date:
        r = st["by_id"].get(f"{run_timestamp}@{partition_date}")
    if r is None:
        hits = [x for x in st["runs"] if x["run_timestamp"] == run_timestamp
                and (not partition_date or x["partition_date"] == partition_date)]
        r = hits[0] if hits else None
    return r


def interval(run: dict):
    return run_interval(run["log_time_range_start"], run["log_time_range_end"])


def overlapping(workload: str, window: tuple) -> list[dict]:
    """Runs whose log time range overlaps [ws, we) (§6.1 step 2), ordered by run_start_utc."""
    ws, we = window
    out = []
    for r in runs(workload):
        iv = interval(r)
        if iv is not None and iv[0] < we and iv[1] > ws:
            out.append(r)
    return out


def latest_end(workload: str):
    ends = [interval(r)[1] for r in runs(workload) if interval(r)]
    return max(ends) if ends else None


def group_status(run: dict, group: str) -> str:
    """'ok', 'zero_lines', 'inaccessible' or 'not_in_run' for one log group of one run."""
    g = run["groups"].get(group)
    if g is None:
        return "not_in_run"
    if g["lines"] > 0 or g.get("unknown"):
        return "ok"
    return "inaccessible" if g["inaccessible"] else "zero_lines"


def is_no_data_run(run: dict) -> bool:
    """§4.3: log_lines sum to 0 means no data for the period, not 'no issues'."""
    groups = run["groups"].values()
    return bool(groups) and not any(g.get("unknown") for g in groups) and sum(g["lines"] for g in groups) == 0
