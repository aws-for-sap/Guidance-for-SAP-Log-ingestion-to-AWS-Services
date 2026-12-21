# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Per-tool-call logging: one console line plus one JSONL record per call.

The JSONL file is for offline analysis of how agents use the server: which tools,
which arguments, how much data came back, and how long the agent paused between
calls (gap_s), which separates agent "think time" from server time.

The file is opt-in: set MCP_CALL_LOG to a file path (for example ./logs/tool_calls.jsonl) to write it.
Unset, empty or "off" writes no file. Console lines are always written. The file records tool
arguments, which can include workload names and search patterns, so protect it like the logs.

Each record and console line also carries "caller": what the transport says about who sent the call
(stdio, or the HTTP peer address and session or trace headers). It never holds credentials or tokens.
"""

import functools
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

logger = logging.getLogger("tool_calls")

_lock = threading.Lock()
_state = {"seq": 0, "last_end": None}
_caller_provider = None


def set_caller_provider(fn) -> None:
    """Register a function that returns a dict describing the caller of the current tool call (no secrets)."""
    global _caller_provider
    _caller_provider = fn


def _caller() -> dict:
    if _caller_provider is None:
        return {}
    try:
        return _caller_provider() or {}
    except Exception:  # noqa: BLE001 - caller details are best effort and never fail a tool call
        return {}

# Response fields worth surfacing — they show paging/truncation behavior.
_SUMMARY_KEYS = ("error", "count", "has_more", "total_chars", "chars_returned", "offset",
                 "next_offset", "truncated", "log_groups_matched", "blocks_matched", "section",
                 "run_count", "runs_scanned", "runs_searched", "empty_run_count",
                 "distinct_events", "events_returned", "distinct_matches", "matches_returned", "counts")


def _log_path() -> str | None:
    path = os.environ.get("MCP_CALL_LOG", "").strip()
    return None if path.lower() in ("", "off", "none", "0") else path


def _summarize(result: str) -> dict:
    try:
        data = json.loads(result)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for k in _SUMMARY_KEYS:
        if k in data:
            v = data[k]
            out[k] = len(v) if isinstance(v, list) else v
    if isinstance(data.get("runs"), list):
        out["runs_returned"] = len(data["runs"])
    return out


def _write(record: dict) -> None:
    path = _log_path()
    if not path:
        return
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)   # tool arguments: private to the server
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except OSError:
        logger.exception("Could not write tool call log to %s", path)


def logged_tool(fn):
    """Decorate an async MCP tool function. Place it under @mcp.tool(...)."""

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        with _lock:
            _state["seq"] += 1
            seq = _state["seq"]
            gap = None if _state["last_end"] is None else round(time.monotonic() - _state["last_end"], 2)
        call_args = dict(zip(fn.__code__.co_varnames[: fn.__code__.co_argcount], args), **kwargs)
        caller = _caller()
        started = time.monotonic()
        result, err = None, None
        try:
            result = await fn(*args, **kwargs)
            return result
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            raise
        finally:
            duration = round(time.monotonic() - started, 3)
            with _lock:
                _state["last_end"] = time.monotonic()
            summary = _summarize(result) if result is not None else {}
            chars = len(result) if isinstance(result, str) else 0
            record = {
                "seq": seq,
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "tool": fn.__name__,
                "caller": caller,
                "args": call_args,
                "duration_s": duration,
                "gap_s": gap,
                "response_chars": chars,
                "summary": summary,
                "exception": err,
            }
            _write(record)
            arg_str = ", ".join(f"{k}={v!r}" for k, v in call_args.items())
            status = f"EXCEPTION {err}" if err else f"{chars:,} chars"
            extra = " ".join(f"{k}={v}" for k, v in summary.items())
            who = " ".join(f"{k}={v!r}" for k, v in caller.items())   # repr: header values can hold newlines
            logger.info("#%d %s(%s) -> %s in %.2fs (gap %ss) %s [caller %s]", seq, fn.__name__, arg_str, status, duration,
                        gap, extra, who or "unknown")

    return wrapper
