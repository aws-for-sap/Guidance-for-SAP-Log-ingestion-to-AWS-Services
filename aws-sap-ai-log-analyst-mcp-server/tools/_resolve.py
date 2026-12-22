# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Single-run lookup and fingerprint-checked reads for the per-run tools."""

import logging

from core import s3_client
from core.cache import object_cache
from tools import catalog
from tools._window import max_object_bytes

logger = logging.getLogger(__name__)

_FIELD = {"manifest": "manifest", "analysis": "analysis", "logs": "compressed"}


def resolve_run(workload: str, run_timestamp: str, partition_date: str | None = None) -> dict | None:
    """The catalog entry for a run, or None. Raises catalog.WorkloadNotFound / ValueError."""
    return catalog.get_run(catalog.resolve_name(workload), run_timestamp, partition_date)


def resolve_partition(workload: str, run_timestamp: str, partition_date: str | None = None) -> str | None:
    try:
        r = resolve_run(workload, run_timestamp, partition_date)
    except (catalog.WorkloadNotFound, ValueError):
        return None
    return r["partition_date"] if r else None


def fetch_record(workload: str, run: dict, kind: str) -> tuple[dict | None, str | None, dict]:
    """(data, reason_if_none, run). Re-lists once if the object changed since it was listed."""
    for attempt in range(2):
        obj = run.get(_FIELD[kind])
        if obj is None:
            return None, "not_in_lake", run
        ck = f"{obj['key']}#{obj['etag']}"
        hit = object_cache.get(ck)
        if hit is not None:
            return hit, None, run
        if obj.get("size", 0) > max_object_bytes():
            # Data lake contract G9: never load an unbounded file whole. Checked on every read, re-reads included.
            return None, "too_large", run
        try:
            data = s3_client.get_json_if_match(obj["key"], obj["etag"])
        except s3_client.ObjectChanged:
            data = None
        if data is not None:
            object_cache.set(ck, data, obj["size"] * 3)
            return data, None, run
        if attempt == 0:
            full = catalog.resolve_name(workload)
            catalog.refresh(full, force=True)
            fresh = catalog.get_run(full, run["run_timestamp"], run["partition_date"])
            if fresh is None:
                return None, "deleted", run
            run = fresh
    return None, "changed", run
