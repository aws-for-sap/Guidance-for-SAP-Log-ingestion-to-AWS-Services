# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Simple in-memory TTL cache. Thread-safe via GIL for single-writer patterns."""

import time
import logging

logger = logging.getLogger(__name__)


class TTLCache:
    """Key-value cache with per-entry TTL. None TTL = never expires."""

    def __init__(self, default_ttl: float | None = 300.0):
        self._store: dict[str, tuple[object, float | None]] = {}
        self._default_ttl = default_ttl

    def get(self, key: str) -> object | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        value, expiry = entry
        if expiry is not None and time.monotonic() > expiry:
            self._store.pop(key, None)          # another thread may have removed it already
            return None
        return value

    def set(self, key: str, value: object, ttl: float | None = ...) -> None:
        if ttl is ...:
            ttl = self._default_ttl
        expiry = (time.monotonic() + ttl) if ttl is not None else None
        self._store[key] = (value, expiry)

    def evict(self, key: str) -> None:
        self._store.pop(key, None)

    def clear(self) -> None:
        self._store.clear()

    def __contains__(self, key: str) -> bool:
        return self.get(key) is not None


# Global cache instances (TTL per data type)
workload_cache = TTLCache(default_ttl=300.0)       # 5 min
manifest_cache = TTLCache(default_ttl=3600.0)       # 1 hour
partition_map_cache = TTLCache(default_ttl=None)     # session lifetime
content_cache = TTLCache(default_ttl=3600.0)         # 1 hour


def clear_all_caches():
    """Clear all in-memory caches and the run catalog state."""
    workload_cache.clear()
    manifest_cache.clear()
    partition_map_cache.clear()
    content_cache.clear()
    try:
        object_cache.clear()
    except NameError:
        pass
    try:
        from tools import catalog
        catalog.reset()
    except ImportError:
        pass
    try:
        from tools import list_workloads
        list_workloads.reset()
    except ImportError:
        pass


class SizedLRU:
    """Thread-safe LRU bounded by an approximate byte size. Keys include the source fingerprint
    (ETag), so a replaced object is never served from cache."""

    def __init__(self, max_bytes: int):
        import threading
        from collections import OrderedDict
        self._d: "OrderedDict[str, tuple[object, int]]" = OrderedDict()
        self._bytes = 0
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            hit = self._d.get(key)
            if hit is None:
                return None
            self._d.move_to_end(key)
            return hit[0]

    def set(self, key: str, value: object, size: int) -> None:
        if size > self.max_bytes:
            return
        with self._lock:
            old = self._d.pop(key, None)
            if old:
                self._bytes -= old[1]
            self._d[key] = (value, size)
            self._bytes += size
            while self._bytes > self.max_bytes and self._d:
                _, (_, s) = self._d.popitem(last=False)
                self._bytes -= s

    def clear(self) -> None:
        with self._lock:
            self._d.clear()
            self._bytes = 0


import os as _os
object_cache = SizedLRU(int(float(_os.environ.get("CONTENT_CACHE_MB", "512")) * 1024 * 1024))
