#!/usr/bin/env python3
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

# =============================================================================
# agentcore_entrypoint.py
# AgentCore Runtime wrapper for AI Log Analyst v5.8.5
# -----------------------------------------------------------------------------
# PURPOSE
#   Thin, SEPARATE entrypoint that lets the EXISTING, UNCHANGED core program
#   (ai-log-analyst-v5-8-5.py) run inside an Amazon Bedrock AgentCore Runtime
#   container. The core keeps its argparse + sys.exit() design; this wrapper
#   runs it as a child process and adapts it to the AgentCore contract.
#
# WHY A WRAPPER (not an import):
#   The core runs its whole pipeline at MODULE SCOPE (no main(), no
#   __main__ guard, no handler) and ends in sys.exit(). It is in a
#   "DO NOT CHANGE" folder. So we never import it — we invoke it as a
#   subprocess exactly as the CLI/EC2 deployment does.
#
# WHY ASYNC (mandatory, not optional):
#   Typical runs are 10-50 min. AgentCore synchronous requests time out at
#   15 min (non-adjustable); async jobs may run up to 8 h. So the handler
#   must return immediately and do the real work on a background thread,
#   reporting HealthyBusy via the SDK until the child exits.
#
# CONTRACT (provided by the bedrock-agentcore SDK):
#   - POST /invocations  -> @app.entrypoint handler (below)
#   - GET  /ping         -> Healthy / HealthyBusy (SDK-managed via async task)
#   - listens on port 8080
#
# INVOKE PAYLOAD (JSON):
#   {
#     "config":   "s3://<bucket>/ai-log-analyst/config/my-workload.yaml",  # REQUIRED
#     "starttime":"2026-10-03T20:00:00",   # optional (UTC); needs endtime
#     "endtime":  "2026-10-03T23:59:59",   # optional (UTC); needs starttime
#     "s3region": "us-east-1",             # optional; region to read s3:// config
#     "emit_manifest": true                 # optional; default False (see below)
#   }
#   No start/end -> the core uses look-back mode (number_of_days_to_look_back).
#
# LIVE PROGRESS (log-tail over same-session invoke):
#   Re-invoke with the SAME runtimeSessionId and:
#     {"action":"tail","session_id":"<id>","cursor":<int>}
#   Returns {lines:[...], next_cursor, status, done, exit_code, dropped}.
#   The CLIENT carries the cursor (idempotent; survives retries; supports
#   multiple pollers). The run's stdout is kept in a BOUNDED ring buffer; if a
#   caller's cursor has fallen off the bottom, `dropped` reports how many lines
#   were skipped (full log is always in CloudWatch + the run log in S3).
#   DONE handshake: the finished run stays in memory while the session is Idle
#   (default 15 min) — the next poll drains the tail and sees done=true, then
#   the CLI stops. No linger/sleep code needed; the platform's Idle window
#   provides the grace period.
#
# NOTE ON SANDBOX TESTING:
#   subprocess is blocked in the AWS Quick code sandbox, so this file is
#   validated in the lab (EC2 / local container), not in-session. It is
#   normal in the deployed container.
# =============================================================================

import os
import sys
import json
import time
import uuid
import threading
import subprocess
from datetime import datetime, timezone

from bedrock_agentcore.runtime import BedrockAgentCoreApp

app = BedrockAgentCoreApp()

# -----------------------------------------------------------------------------
# Configuration via environment (set on the AgentCore runtime, not in payload)
# -----------------------------------------------------------------------------
# Paths are PATH-INDEPENDENT by default so the wrapper works no matter where the
# image puts it — our hand-written Dockerfile (/opt/ai-log-analyst) OR the Starter
# Toolkit's auto-generated Dockerfile (which uses its own workdir, e.g. /app).
# Env vars override every default (set them when you want an explicit layout).
#
# _HERE = the directory this wrapper file lives in, inside the image. The core and
# the 3 prompt files are shipped in an `app/` subdir next to the wrapper, so the
# core defaults to `<_HERE>/app/ai-log-analyst-v5-8-5.py` with no absolute assumption.
_HERE = os.path.dirname(os.path.abspath(__file__))

# Absolute path to the UNCHANGED core program inside the image.
CORE_SCRIPT = os.environ.get(
    "AILA_CORE_SCRIPT", os.path.join(_HERE, "app", "ai-log-analyst-v5-8-5.py")
)
# Python interpreter to run the child with (the image's venv/python).
PYTHON_BIN = os.environ.get("AILA_PYTHON_BIN", sys.executable)
# Writable scratch root for per-run working dirs (the child's cwd).
# Defaults under /tmp — guaranteed writable even if the image runs as non-root and
# regardless of the image's working dir. Override with AILA_RUN_ROOT to mirror the
# install's /opt/ai-log-analyst/run when using the hand-written Dockerfile.
RUN_ROOT = os.environ.get("AILA_RUN_ROOT", "/tmp/ai-log-analyst/run")
# Optional: bucket for the OPTIONAL result manifest (see _write_manifest).
# If unset, the manifest falls back to writing beside the config prefix.
MANIFEST_BUCKET = os.environ.get("AILA_MANIFEST_BUCKET", "")
MANIFEST_PREFIX = os.environ.get("AILA_MANIFEST_PREFIX", "ai-log-analyst/runs/")
# Max lines retained in the per-run tail ring buffer. A 10-50 min large-volume
# run prints a lot; keep enough for progress watching without unbounded memory.
TAIL_BUFFER_MAX_LINES = int(os.environ.get("AILA_TAIL_BUFFER_MAX_LINES", "5000"))
# Required: only accept configs under this S3 prefix, e.g. "s3://<bucket>/ai-log-analyst/config/".
# The wrapper fails closed: it refuses every run while this is unset, and the prefix must end with "/".
ALLOWED_CONFIG_PREFIX = os.environ.get("AILA_ALLOWED_CONFIG_PREFIX", "")

# Payload validation patterns (same formats as the core's CLI).
import re as _re_v
_S3_URI_RE = _re_v.compile(r"^s3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]/[A-Za-z0-9!_.*'()/=+-]+\.ya?ml$")
_TIME_RE = _re_v.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
_REGION_RE = _re_v.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")

# In-process registry of runs this warm container has handled (status lookups).
_RUNS = {}
_RUNS_LOCK = threading.Lock()


# =============================================================================
# Tail ring buffer — one per run, holds the child's recent stdout lines with an
# ABSOLUTE line index so clients can resume from a cursor. Thread-safe.
# =============================================================================
class TailBuffer:
    def __init__(self, max_lines):
        self._max = max_lines
        self._lines = []          # most recent lines, up to _max
        self._base = 0            # absolute index of self._lines[0]
        self._total = 0           # total lines ever appended (next_cursor at tail)
        self._lock = threading.Lock()

    def append(self, line):
        with self._lock:
            self._lines.append(line)
            self._total += 1
            if len(self._lines) > self._max:
                drop = len(self._lines) - self._max
                del self._lines[:drop]
                self._base += drop

    def read_from(self, cursor):
        """Return (lines, next_cursor, dropped) for lines at index >= cursor.

        `dropped` = how many requested lines had already aged out of the ring.
        """
        with self._lock:
            if cursor is None or cursor < 0:
                cursor = 0
            dropped = 0
            start = cursor
            if start < self._base:
                dropped = self._base - start
                start = self._base
            offset = start - self._base
            out = list(self._lines[offset:]) if offset < len(self._lines) else []
            return out, self._total, dropped

# =============================================================================
# Payload validation  (mirror the core's own CLI rules so we fail fast)
# =============================================================================
def _validate_payload(payload):
    """Return (args_list, cleaned) or raise ValueError with a clean message."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")

    config = payload.get("config")
    if not config or not isinstance(config, str):
        raise ValueError("'config' is required (s3://bucket/key.yaml)")
    config = config.strip()
    # Security: only S3 configs, and only under the allowed prefix. A caller must not be
    # able to point the run at a local file in the container or at another workload's config.
    if not _S3_URI_RE.match(config):
        raise ValueError("'config' must be an s3://bucket/key.yaml or .yml URI")
    if not ALLOWED_CONFIG_PREFIX:
        raise ValueError(
            "AILA_ALLOWED_CONFIG_PREFIX is not set on the runtime, so no config is accepted. "
            "Set it to s3://<bucket>/<prefix>/ (see deployment/agentcore/README.md)"
        )
    if not (ALLOWED_CONFIG_PREFIX.startswith("s3://") and ALLOWED_CONFIG_PREFIX.endswith("/")):
        raise ValueError("AILA_ALLOWED_CONFIG_PREFIX must be an s3://<bucket>/<prefix>/ URI that ends with '/'")
    if not config.startswith(ALLOWED_CONFIG_PREFIX):
        raise ValueError("'config' is not under the allowed configuration prefix")

    starttime = payload.get("starttime")
    endtime = payload.get("endtime")
    # The core requires start/end to be BOTH present or BOTH absent.
    if bool(starttime) != bool(endtime):
        raise ValueError(
            "'starttime' and 'endtime' must be provided together (or omit both "
            "to use look-back mode)"
        )
    for _name, _val in (("starttime", starttime), ("endtime", endtime)):
        if _val and not (isinstance(_val, str) and _TIME_RE.match(_val)):
            raise ValueError(f"'{_name}' must be YYYY-MM-DDTHH:MM:SS (UTC)")

    s3region = payload.get("s3region")
    if s3region and not (isinstance(s3region, str) and _REGION_RE.match(s3region)):
        raise ValueError("'s3region' must be an AWS Region name, for example us-east-1")

    # Build the child CLI exactly like the EC2/CLI invocation:
    #   python core.py [--s3region R] [--starttime S --endtime E] -- <config>
    # Every value is validated above, so none can start with '-' and be read as an option;
    # '--' also ends option parsing before the positional config argument.
    args = [PYTHON_BIN, CORE_SCRIPT]
    if s3region:
        args += ["--s3region", str(s3region)]
    if starttime and endtime:
        args += ["--starttime", str(starttime), "--endtime", str(endtime)]
    args += ["--", config]

    cleaned = {
        "config": config,
        "starttime": starttime,
        "endtime": endtime,
        "s3region": s3region,
        "emit_manifest": bool(payload.get("emit_manifest", False)),
    }
    return args, cleaned


# =============================================================================
# The background worker: run the core as a child process to completion.
# =============================================================================
def _run_child(session_id, args, cleaned):
    """Runs on a background thread. Streams child output, records result."""
    started_at = datetime.now(timezone.utc)
    run_dir = os.path.join(RUN_ROOT, session_id)
    os.makedirs(run_dir, exist_ok=True)

    # Stage the 3 prompt files into the child's cwd so the core finds them via its
    # DEFAULT prompt_template_location='./' (= cwd). This keeps prompts PATH-INDEPENDENT:
    # it works whether the image puts the app under /opt/ai-log-analyst/app (our
    # Dockerfile) or the Starter Toolkit's own workdir — no absolute prompt path in
    # the YAML. The prompts ship next to the core (same dir as CORE_SCRIPT = app/).
    # If the workload YAML sets prompt_template_location explicitly, the core uses
    # that instead and these staged copies are simply unused (harmless).
    import glob as _glob
    import shutil as _shutil
    _prompt_src = os.path.dirname(CORE_SCRIPT)
    for _pf in _glob.glob(os.path.join(_prompt_src, "ai-log-analyst-llm-prompt*.txt")):
        try:
            _shutil.copy(_pf, run_dir)
        except Exception as _e:  # noqa: BLE001
            print(f"[wrapper] WARNING: could not stage prompt "
                  f"{os.path.basename(_pf)}: {_e}", flush=True)

    # KNOWN carry-over: set the child's cwd to a writable run dir so the core's
    # final run log keeps BOTH its pre-config and post-config lines and no
    # stray safety-file copy is orphaned. Do NOT inherit an arbitrary workdir.
    #
    # NOTE: Bedrock long-run client settings (read_timeout=1200, connect_timeout=10,
    # tcp_keepalive, standard retries) are the CHILD's concern — the child makes
    # the Bedrock calls. Supply them via the core's existing config/env, not here;
    # this wrapper makes no Bedrock calls.
    captured_lines = []  # keep a tail for URI parsing (bounded)
    # Latch the few lines that matter for output-URI derivation THE MOMENT they
    # stream by, so they can never be evicted from the bounded tail above. The
    # core prints "Run timestamp for output filenames: <ts>" EARLY (config phase);
    # on any run emitting >400 later lines it would roll off `captured_lines`
    # before the finally-block parses it, yielding run_ts=None → the client's
    # output block comes back blank. These latched lines are few (one ts line +
    # a handful of s3:// echoes), so an unbounded list is safe in practice.
    uri_lines = []

    with _RUNS_LOCK:
        tail = _RUNS[session_id]["_tail"]
        _RUNS[session_id].update(status="running", run_dir=run_dir)

    exit_code = None
    try:
        proc = subprocess.Popen(
            args,
            cwd=run_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,   # merge stderr into the same stream
            bufsize=1,                  # line-buffered
            universal_newlines=True,    # text mode
        )
        # Stream child output line-by-line to THIS process's stdout, which the
        # AgentCore container ships to CloudWatch Logs (AIOps account).
        for line in proc.stdout:
            line = line.rstrip("\n")
            print(f"[child {session_id[:8]}] {line}", flush=True)
            # Feed the tail ring buffer so same-session `tail` invokes can read it.
            tail.append(line)
            # Keep a bounded tail for output-URI parsing (manifest feature).
            captured_lines.append(line)
            if len(captured_lines) > 400:
                captured_lines.pop(0)
            # Latch URI-relevant lines permanently (eviction-proof): the single
            # timestamp line and any line echoing an s3:// location.
            if ("Run timestamp for output filenames:" in line) or ("s3://" in line):
                uri_lines.append(line)
        proc.wait()
        exit_code = proc.returncode
    except FileNotFoundError:
        print(f"[wrapper] ERROR: core script not found at {CORE_SCRIPT}", flush=True)
        exit_code = 127
    except Exception as e:  # noqa: BLE001 - top-level guard for the worker thread
        print(f"[wrapper] ERROR: unexpected failure running child: {e}", flush=True)
        exit_code = 1
    finally:
        ended_at = datetime.now(timezone.utc)
        elapsed = (ended_at - started_at).total_seconds()
        result = {
            "session_id": session_id,
            "exit_code": exit_code,
            "started_at": started_at.isoformat(),
            "ended_at": ended_at.isoformat(),
            "elapsed_seconds": round(elapsed, 1),
            # Exit-code meaning from the core: 0 ok (incl. no-logs),
            # 1 run error / cost cap / unhandled, 2 bad CLI args.
            "ok": (exit_code == 0),
        }
        # Parse from the eviction-proof latched lines first; fall back to the
        # bounded tail only to fill anything the latch didn't catch.
        uris = _parse_output_uris(uri_lines + captured_lines)
        result.update(uris)

        with _RUNS_LOCK:
            _RUNS[session_id].update(status="done", **result)

        # OPTIONAL feature (default OFF): write a deterministic result manifest
        # the caller can poll by its own session_id. The run and its S3 outputs
        # are identical whether or not this is emitted.
        if cleaned.get("emit_manifest"):
            try:
                _write_manifest(session_id, cleaned, result)
            except Exception as e:  # noqa: BLE001
                print(f"[wrapper] WARNING: manifest write failed: {e}", flush=True)

        print(
            f"[wrapper] run {session_id} finished: exit={exit_code} "
            f"elapsed={elapsed:.1f}s",
            flush=True,
        )


def _parse_output_uris(lines):
    """Derive the report / dashboard / run-log S3 URIs from the child's stdout.

    DETERMINISTIC primary method [KNOWN — verified in the core]:
      The core prints exactly one line:
        "Run timestamp for output filenames: <ts>"
      and all three outputs share that <ts> with fixed names:
        report:    ai_log_analyst_final_analysis_RUN_<ts>.txt
        dashboard: ai_log_analyst_final_analysis_dashboard_RUN_<ts>.html
        run log:   ai_log_analyst_run_log_RUN_<ts>.txt
      We capture <ts>, then find the S3 prefixes the core prints (it echoes the
      s3:// locations it writes to) and join prefix + known filename. This gives
      exact keys with no guessing.

    SECONDARY fallback: if a prefix can't be found in stdout, we return the bare
    filenames (no prefix) and whatever full s3:// URIs we did see, so the client
    can still reconstruct keys from the workload YAML's output_locations.
    LAB NOTE: confirm the core's exact 'written to' phrasing to tighten prefix
    capture; the <ts> capture itself is stable.
    """
    import re as _re

    run_ts = None
    for ln in lines:
        m = _re.search(r"Run timestamp for output filenames:\s*([0-9A-Z\-]+)", ln)
        if m:
            run_ts = m.group(1).strip()
            break

    report_name = dashboard_name = run_log_name = None
    if run_ts:
        report_name = f"ai_log_analyst_final_analysis_RUN_{run_ts}.txt"
        dashboard_name = f"ai_log_analyst_final_analysis_dashboard_RUN_{run_ts}.html"
        run_log_name = f"ai_log_analyst_run_log_RUN_{run_ts}.txt"

    # Collect s3:// prefixes (dir URIs) and any full file URIs seen in stdout.
    full_uris = []
    for ln in lines:
        for token in ln.replace(",", " ").split():
            if token.startswith("s3://"):
                full_uris.append(token.strip().strip("'\"<>"))

    def _match_full(name):
        if not name:
            return None
        for u in full_uris:
            if u.endswith("/" + name) or u.endswith(name):
                return u
        # try to build from a prefix URI that ends with '/'
        for u in full_uris:
            if u.endswith("/"):
                return u + name
        return None

    return {
        "run_timestamp": run_ts,
        "report_filename": report_name,
        "dashboard_filename": dashboard_name,
        "run_log_filename": run_log_name,
        "report_s3_uri": _match_full(report_name),
        "dashboard_s3_uri": _match_full(dashboard_name),
        "run_log_s3_uri": _match_full(run_log_name),
    }


def _write_manifest(session_id, cleaned, result):
    """Write {session_id}.json to a deterministic S3 key the caller knows.

    Key: s3://<MANIFEST_BUCKET>/<MANIFEST_PREFIX><session_id>.json
    If MANIFEST_BUCKET is unset, derive the bucket+prefix from the config URI
    (…/config/… -> …/runs/…) so the manifest still lands in a predictable spot.
    """
    import boto3  # local import; wrapper has no other boto3 need

    bucket = MANIFEST_BUCKET
    prefix = MANIFEST_PREFIX
    if not bucket:
        cfg = cleaned.get("config", "")
        if cfg.startswith("s3://"):
            without = cfg[len("s3://"):]
            bucket = without.split("/", 1)[0]
            # place runs/ as a sibling of the config prefix's bucket root
            prefix = "ai-log-analyst/runs/"
        else:
            raise RuntimeError(
                "emit_manifest requested but no MANIFEST_BUCKET set and config "
                "is not an s3:// URI"
            )

    key = f"{prefix}{session_id}.json"
    body = json.dumps(result, indent=2).encode("utf-8")
    region = cleaned.get("s3region") or os.environ.get("AWS_DEFAULT_REGION")
    s3 = boto3.client("s3", region_name=region) if region else boto3.client("s3")
    s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json")
    print(f"[wrapper] manifest written: s3://{bucket}/{key}", flush=True)


# =============================================================================
# AgentCore entrypoint — NON-BLOCKING. Starts work and returns immediately.
# =============================================================================
@app.entrypoint
def invoke(payload, context=None):
    """Validate, launch the run on a background thread, return 'started' fast."""
    # Allow a lightweight status lookup within this warm container:
    #   {"action":"status","session_id":"..."}
    if isinstance(payload, dict) and payload.get("action") == "status":
        sid = payload.get("session_id", "")
        with _RUNS_LOCK:
            rec = dict(_RUNS.get(sid, {}))
        rec.pop("_tail", None)   # don't serialize the buffer object
        if not rec:
            return {"status": "unknown", "session_id": sid}
        return rec

    # Log-tail over same-session invoke (client carries the cursor):
    #   {"action":"tail","session_id":"...","cursor":<int>}
    if isinstance(payload, dict) and payload.get("action") == "tail":
        sid = payload.get("session_id", "")
        cursor = payload.get("cursor", 0)
        with _RUNS_LOCK:
            rec = _RUNS.get(sid)
            if not rec:
                return {"status": "unknown", "session_id": sid,
                        "note": "no such run in this session (it may have "
                                "restarted; use the S3 run log / manifest)"}
            tail = rec["_tail"]
            status = rec.get("status", "running")
            exit_code = rec.get("exit_code")
        lines, next_cursor, dropped = tail.read_from(cursor)
        # done = run finished AND the caller has drained the whole tail.
        drained = (status == "done" and next_cursor == (cursor + len(lines)))
        return {
            "status": status,
            "session_id": sid,
            "lines": lines,
            "next_cursor": next_cursor,
            "dropped": dropped,
            "exit_code": exit_code,
            "done": bool(drained),
        }

    try:
        args, cleaned = _validate_payload(payload or {})
    except ValueError as e:
        # Fail fast with a clean message; nothing launched.
        return {"status": "error", "error": str(e)}

    session_id = str(uuid.uuid4())
    started_at = datetime.now(timezone.utc).isoformat()

    with _RUNS_LOCK:
        _RUNS[session_id] = {
            "session_id": session_id,
            "status": "starting",
            "started_at": started_at,
            "config": cleaned["config"],
            "_tail": TailBuffer(TAIL_BUFFER_MAX_LINES),
            "window": (
                {"starttime": cleaned["starttime"], "endtime": cleaned["endtime"]}
                if cleaned["starttime"] else "lookback"
            ),
        }

    # Tell the SDK a long task is in flight so /ping reports HealthyBusy and the
    # session is not reaped at the 15-min idle cap. complete_async_task is
    # called from the worker's finally-block.
    task_id = app.add_async_task("ai_log_analyst_run")

    def _worker():
        try:
            _run_child(session_id, args, cleaned)
        finally:
            app.complete_async_task(task_id)

    threading.Thread(target=_worker, name=f"aila-{session_id[:8]}", daemon=True).start()

    return {
        "status": "started",
        "session_id": session_id,
        "started_at": started_at,
        "note": "async run in progress; collect outputs from S3 "
                "(and the result manifest if emit_manifest was set).",
    }


if __name__ == "__main__":
    # Starts the HTTP server implementing /invocations + /ping on port 8080.
    app.run()
