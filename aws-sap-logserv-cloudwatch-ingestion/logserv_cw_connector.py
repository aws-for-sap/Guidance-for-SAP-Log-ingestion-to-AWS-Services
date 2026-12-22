#!/usr/bin/env python3
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""logserv-cw-connector v1.2 — S3 logs → CloudWatch Logs."""

import argparse
import dataclasses
import logging
import os
import sys
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import boto3

from connector.config import load_config
from connector.routing import load_rules, clear_unmapped_groups
from connector.enumerate import enumerate_s3_objects, log_progress, fmt_elapsed
from connector.process import process_file
from connector.batching import build_batches
from connector.writer import write_batches, ensure_groups_for_events
from connector.summary import print_summary, summary_log
from connector.cursor import (
    derive_source_id, load_cursor, validate_cursor,
    delete_cursor, delete_all_cursors, build_cursor_data, update_failed_keys,
    flush_checkpoint, finalize_cursor, CursorConflictError,
)
from connector.run_log import S3LogHandler
from connector.clients import make_client, client_config
from connector.timeutil import parse_utc_datetime
from connector.cw_filter import load_creation_times, filter_pre_creation
from connector.runtime_budget import RuntimeBudget
from connector import lock as s3_lock
from connector.lock import LockLostError

log = logging.getLogger("logserv-cw-connector")

PROGRESS = 60
logging.addLevelName(PROGRESS, "PROGRESS")

# Exit codes
EXIT_COMPLETED = 0
EXIT_ALREADY_RUNNING = 0
EXIT_INTERRUPTED = 3
EXIT_CONFLICT = 5
EXIT_FAILED = 1

# Defaults
DEFAULT_CHECKPOINT_FLUSH_SECONDS = 60
DEFAULT_LOCK_STALE_TTL_SECONDS = 1200
DEFAULT_LOCK_REFRESH_SECONDS = 60
LOCK_REFRESH_GRACE_SECONDS = DEFAULT_LOCK_STALE_TTL_SECONDS // 2  # 600


@dataclasses.dataclass
class RunResult:
    status: str          # completed | interrupted | already_running | conflict | failed
    files_processed: int
    files_remaining: int
    watermark: str
    elapsed_seconds: float
    stop_reason: str

    @property
    def exit_code(self):
        return {
            "completed": EXIT_COMPLETED,
            "already_running": EXIT_ALREADY_RUNNING,
            "interrupted": EXIT_INTERRUPTED,
            "conflict": EXIT_CONFLICT,
            "failed": EXIT_FAILED,
        }.get(self.status, EXIT_FAILED)


def parse_args():
    p = argparse.ArgumentParser(
        description="logserv-cw-connector v1.1 — S3 logs → CloudWatch Logs")
    p.add_argument("--config", required=True, help="Path to YAML config file")
    p.add_argument("--start-datetime", default=None,
                   help="Start datetime inclusive, YYYY-MM-DDTHH:MM. "
                        "Read as UTC; an offset such as +02:00 is converted to UTC")
    p.add_argument("--end-datetime", default=None,
                   help="End datetime exclusive, YYYY-MM-DDTHH:MM. "
                        "Read as UTC; an offset such as +02:00 is converted to UTC")
    p.add_argument("--mode", default="dry-run", choices=["dry-run", "preview", "live"],
                   help="Execution mode (default: dry-run)")
    p.add_argument("--continue", dest="continue_flag", action="store_true",
                   help="Resume from cursor (skip already-processed files)")
    p.add_argument("--reset-cursor", nargs="?", const="__ALL__", default=None,
                   help="Delete cursor(s). Optional BUCKET/PREFIX for per-source reset.")
    p.add_argument("--max-files", type=int, default=None, help="Stop after N files")
    p.add_argument("--max-records", type=int, default=None, help="Stop after N total records")
    p.add_argument("--log-level", default="INFO",
                   choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                   help="Logging level (default: INFO)")
    # New: runtime budget
    p.add_argument("--max-runtime-seconds", type=int, default=None,
                   help="Runtime budget in seconds (0 or omit = unlimited). "
                        "Env fallback: MAX_RUNTIME_SECONDS")
    p.add_argument("--runtime-safety-fraction", type=float, default=None,
                   help="Stop at this fraction of budget (default 0.90). "
                        "Env fallback: RUNTIME_SAFETY_FRACTION")
    # New: single-file mode
    p.add_argument("--process-file", default=None,
                   help="Single-file mode: s3://BUCKET/KEY. Mutually exclusive with window args.")
    p.add_argument("--max-file-bytes", type=int, default=None,
                   help="Single-file guard: fail fast if object exceeds this size. "
                        "Env fallback: MAX_FILE_BYTES")
    return p.parse_args()


def _resolve_int(arg_val, env_key, default):
    if arg_val is not None:
        return arg_val
    env = os.environ.get(env_key)
    if env is not None:
        return int(env)
    return default


def _resolve_float(arg_val, env_key, default):
    if arg_val is not None:
        return arg_val
    env = os.environ.get(env_key)
    if env is not None:
        return float(env)
    return default


def _validate_single_file_args(args):
    """Validate mutual exclusivity for --process-file mode."""
    conflicts = []
    if args.start_datetime:
        conflicts.append("--start-datetime")
    if args.end_datetime:
        conflicts.append("--end-datetime")
    if args.continue_flag:
        conflicts.append("--continue")
    if args.reset_cursor is not None:
        conflicts.append("--reset-cursor")
    if args.max_runtime_seconds and args.max_runtime_seconds > 0:
        conflicts.append("--max-runtime-seconds")
    if args.max_files is not None:
        conflicts.append("--max-files")
    if args.max_records is not None:
        conflicts.append("--max-records")
    if conflicts:
        print(f"ERROR: --process-file is mutually exclusive with: {', '.join(conflicts)}",
              file=sys.stderr)
        sys.exit(1)


def _handle_reset_cursor(args, config, ws_s3):
    """Handle --reset-cursor before main processing."""
    ws = config["workspace"]
    if args.reset_cursor == "__ALL__":
        delete_all_cursors(ws_s3, ws["bucket"], ws["prefix"])
    else:
        parts = args.reset_cursor.split("/", 1)
        if len(parts) != 2:
            print(f"ERROR: --reset-cursor value must be BUCKET/PREFIX, got '{args.reset_cursor}'",
                  file=sys.stderr)
            sys.exit(1)
        reset_bucket, reset_prefix = parts
        matched = any(s["bucket"] == reset_bucket and s["prefix"] == reset_prefix
                      for s in config["sources"])
        if not matched:
            print(f"ERROR: --reset-cursor {args.reset_cursor} does not match any configured source",
                  file=sys.stderr)
            sys.exit(1)
        source_id = derive_source_id(reset_bucket, reset_prefix)
        delete_cursor(ws_s3, ws["bucket"], ws["prefix"], source_id)


def _should_advance_cursor(mode, continue_flag, max_files, max_records,
                           failed_count, max_failed_keys):
    """Return True only when all cursor advancement conditions are met."""
    if mode != "live":
        return False
    if not continue_flag:
        return False
    if max_files is not None or max_records is not None:
        return False
    if failed_count > max_failed_keys:
        return False
    return True


def _can_flush_checkpoint(mode, continue_flag, max_files, max_records):
    """Return True if mid-run checkpoint flushes are allowed."""
    if mode != "live" or not continue_flag:
        return False
    if max_files is not None or max_records is not None:
        return False
    return True


def _last_modified_second(dt):
    """Truncate a datetime to integer epoch seconds."""
    return int(dt.timestamp())


def run_window(config, start_dt, end_dt, budget, continue_flag, mode,
               max_files=None, max_records=None, t0=None):
    """Run the windowed-batch pipeline for all configured sources.

    Returns a RunResult summarizing the overall outcome.
    """
    if t0 is None:
        t0 = time.monotonic()

    ws = config["workspace"]
    cw_cfg = config["cloudwatch"]
    rules = load_rules(config["rules_file"], region=ws["region"])
    now_utc = datetime.now(timezone.utc)
    now_ms = int(now_utc.timestamp() * 1000)
    checkpoint_flush_seconds = config.get("_checkpoint_flush_seconds",
                                          DEFAULT_CHECKPOINT_FLUSH_SECONDS)
    lock_stale_ttl = config.get("_lock_stale_ttl_seconds",
                                DEFAULT_LOCK_STALE_TTL_SECONDS)
    lock_refresh_seconds = config.get("_lock_refresh_seconds",
                                      DEFAULT_LOCK_REFRESH_SECONDS)

    ws_s3 = boto3.client("s3", region_name=ws["region"], config=client_config())
    cw = make_client("logs", cw_cfg["region"], cw_cfg.get("role_arn"), sts_region=ws["region"])
    creation_times = load_creation_times(cw)

    created_this_run = set()
    created_streams_this_run = set()
    created_groups = set()
    created_streams = set()

    owner_id = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    # Status precedence: conflict > failed > interrupted > already_running > completed
    _STATUS_RANK = {"completed": 0, "already_running": 1, "interrupted": 2,
                    "failed": 3, "conflict": 4}
    overall_status = "completed"
    overall_files_processed = 0
    overall_files_remaining = 0
    overall_watermark = None

    for source in config["sources"]:
        source_id = derive_source_id(source["bucket"], source["prefix"])
        log_progress("--- Source: s3://%s/%s (id: %s) [%s] ---",
                     source["bucket"], source["prefix"], source_id, fmt_elapsed(t0))
        clear_unmapped_groups()

        # Acquire lock
        lock_handle = None
        if mode == "live":
            lock_handle = s3_lock.acquire(
                ws_s3, ws["bucket"], ws["prefix"], source_id,
                owner_id, "cli", lock_stale_ttl)
            if lock_handle is None:
                log_progress("Source locked by another run — skipping (already-running) [%s]", fmt_elapsed(t0))
                if _STATUS_RANK.get("already_running", 0) > _STATUS_RANK.get(overall_status, 0):
                    overall_status = "already_running"
                continue

        try:
            result = _process_source(
                config, source, source_id, ws_s3, cw, rules,
                start_dt, end_dt, budget, continue_flag, mode,
                max_files, max_records, t0, now_utc, now_ms,
                creation_times, created_groups, created_streams,
                created_this_run, created_streams_this_run,
                checkpoint_flush_seconds, lock_handle, lock_refresh_seconds)

            overall_files_processed += result.files_processed
            overall_files_remaining += result.files_remaining
            if result.watermark:
                overall_watermark = result.watermark
            if _STATUS_RANK.get(result.status, 0) > _STATUS_RANK.get(overall_status, 0):
                overall_status = result.status

        finally:
            if lock_handle:
                s3_lock.release(ws_s3, lock_handle)

    elapsed = time.monotonic() - t0
    return RunResult(
        status=overall_status,
        files_processed=overall_files_processed,
        files_remaining=overall_files_remaining,
        watermark=overall_watermark or "",
        elapsed_seconds=elapsed,
        stop_reason=overall_status,
    )


def _process_source(config, source, source_id, ws_s3, cw, rules,
                    start_dt, end_dt, budget, continue_flag, mode,
                    max_files, max_records, t0, now_utc, now_ms,
                    creation_times, created_groups, created_streams,
                    created_this_run, created_streams_this_run,
                    checkpoint_flush_seconds, lock_handle, lock_refresh_seconds=60):
    """Process a single source. Returns a RunResult for this source."""
    ws = config["workspace"]
    cw_cfg = config["cloudwatch"]

    def _maybe_refresh_lock(force=False):
        if mode != "live" or lock_handle is None:
            return
        if force or time.monotonic() - lock_handle.last_refresh_monotonic >= lock_refresh_seconds:
            s3_lock.refresh(ws_s3, lock_handle)
            if time.monotonic() - lock_handle.last_refresh_monotonic > LOCK_REFRESH_GRACE_SECONDS:
                raise LockLostError("lock not refreshed for > 600 s")

    # Load cursor
    cursor = None
    cursor_etag = None
    loaded_failed = []
    if continue_flag:
        cursor, cursor_etag = load_cursor(ws_s3, ws["bucket"], ws["prefix"], source_id)
        if cursor:
            try:
                validate_cursor(cursor, source["bucket"], source["prefix"])
            except RuntimeError as e:
                log.error("%s", e)
                return RunResult("failed", 0, 0, "", time.monotonic() - t0, str(e))
            log_progress("  Cursor loaded: last_modified_after=%s, failed_keys=%d [%s]",
                         cursor.get("last_modified_after", "none"),
                         len(cursor.get("failed_keys", [])), fmt_elapsed(t0))
            loaded_failed = list(cursor.get("failed_keys", []))
        else:
            log_progress("  No cursor found — first run for this source [%s]", fmt_elapsed(t0))

    # Create source S3 client
    s3 = make_client("s3", source["region"], source.get("role_arn"), sts_region=config["workspace"]["region"])

    results, total_bytes, missing_retry_keys = enumerate_s3_objects(
        s3, source["bucket"], source["prefix"], start_dt, end_dt,
        max_files, t0, cursor=cursor if continue_flag else None,
        file_extensions=(".json", ".csv", ".log", ".json.gz", ".csv.gz", ".log.gz"))
    log.info("Found %d files (%.1f MB) [%s]", len(results), total_bytes / 1_048_576, fmt_elapsed(t0))

    # Remove missing retry keys from loaded_failed
    if missing_retry_keys:
        loaded_failed = [fk for fk in loaded_failed if fk["key"] not in set(missing_retry_keys)]

    # Refresh lock after potentially long enumeration
    _maybe_refresh_lock(force=True)

    if not results:
        log_progress("No files found for source s3://%s/%s [%s]", source["bucket"], source["prefix"], fmt_elapsed(t0))
        return RunResult("completed", 0, 0, "", time.monotonic() - t0, "no files")

    counters = {
        "parsed": 0, "malformed": 0, "expired": 0,
        "future": 0, "oversized": 0, "accepted": 0,
        "sid_fallbacks": 0, "skipped_pre_creation": 0,
        "skipped_new_group": 0,
    }
    samples = defaultdict(list)
    all_events = defaultdict(list)
    all_batches = []
    live_stats = {"sent": 0, "failed": 0, "server_rejections": 0}
    total_records = 0
    succeeded_keys = []
    new_failed_keys = []
    new_groups_this_run = set()
    circuit_tripped = False

    def _merged_failed_keys():
        return update_failed_keys(loaded_failed, new_failed_keys, succeeded_keys, ws["max_retries"])

    # Watermark state
    watermark_second = None  # int epoch seconds of last fully-drained second
    if cursor and cursor.get("last_modified_after"):
        lma = cursor["last_modified_after"]
        if isinstance(lma, str):
            lma_dt = datetime.fromisoformat(lma.replace("Z", "+00:00"))
        else:
            lma_dt = lma
        watermark_second = _last_modified_second(lma_dt)

    last_flush_time = time.monotonic()
    flushed_watermark_second = watermark_second
    interrupted = False
    conflict = False
    flush_allowed = _can_flush_checkpoint(mode, continue_flag, max_files, max_records)

    total_files = len(results)
    file_idx = 0

    try:
        while file_idx < total_files:
            key, last_modified = results[file_idx]
            file_second = _last_modified_second(last_modified)

            # max_records check
            max_remaining = None
            if max_records is not None:
                max_remaining = max_records - total_records
                if max_remaining <= 0:
                    break

            try:
                expired_before = counters["expired"]
                file_events, records_consumed = process_file(
                    s3, source["bucket"], key, max_remaining, now_ms, rules, counters, samples,
                    default_host=source.get("default_host"),
                    last_modified_ms=int(last_modified.timestamp() * 1000) if last_modified else None)
                total_records += records_consumed
                file_expired = counters["expired"] - expired_before
                if file_expired:
                    log.info("Reading %s — %d expired [%s]", key, file_expired, fmt_elapsed(t0))
                else:
                    log.info("Reading %s [%s]", key, fmt_elapsed(t0))

                # C4: ensure groups exist before filtering
                dests = {lg for (lg, _ls) in file_events}
                if mode == "live":
                    new = ensure_groups_for_events(cw, dests - creation_times.keys(),
                                                  created_groups, creation_times,
                                                  cw_cfg["retention_days"],
                                                  cw_cfg["retention_mode"], created_this_run)
                    new_groups_this_run |= new
                    file_events, sk_exist, sk_new = filter_pre_creation(
                        file_events, creation_times, new_groups=new_groups_this_run)
                else:
                    file_events, sk_exist, sk_new = filter_pre_creation(
                        file_events, creation_times, assume_now_ms=now_ms,
                        new_groups=new_groups_this_run)
                counters["skipped_pre_creation"] += sk_exist
                counters["skipped_new_group"] += sk_new

                for dest, evts in file_events.items():
                    all_events[dest].extend(evts)

                batches = build_batches(file_events)
                all_batches.extend(batches)

                if mode == "live" and batches:
                    failed_batches = write_batches(
                        cw, batches, created_groups, created_streams, live_stats, t0,
                        cw_cfg["retention_days"], cw_cfg["retention_mode"],
                        created_this_run,
                        created_streams_this_run=created_streams_this_run)
                    if failed_batches:
                        raise RuntimeError(f"{failed_batches} CloudWatch batch(es) failed")

                succeeded_keys.append(key)

            except LockLostError:
                raise
            except Exception as e:
                log.error("Failed to process %s: %s", key, e)
                new_failed_keys.append((key, last_modified))
                # C3: circuit breaker during the run
                if len(new_failed_keys) > ws["max_failed_keys"]:
                    log.error("Run had %d failures (exceeds max_failed_keys=%d). "
                              "Stopping this source; cursor not advanced.",
                              len(new_failed_keys), ws["max_failed_keys"])
                    circuit_tripped = True
                    break

            file_idx += 1

            # Progress logging
            if file_idx % 10 == 0 or file_idx == total_files:
                log_progress("Processing file %d/%d — %d accepted, %d malformed, %d expired [elapsed %s]",
                             file_idx, total_files, counters["accepted"],
                             counters["malformed"], counters["expired"],
                             fmt_elapsed(t0))

            # Watermark advancement: advance only when the current second is fully drained
            next_second = results[file_idx][1] if file_idx < total_files else None
            next_second_val = _last_modified_second(next_second) if next_second else None

            if next_second_val is None or next_second_val > file_second:
                candidate = file_second
                if watermark_second is None or candidate > watermark_second:
                    watermark_second = candidate

            # C1: lock refresh after each file
            _maybe_refresh_lock()

            # Time-based checkpoint flush
            if (flush_allowed and watermark_second is not None
                    and watermark_second != flushed_watermark_second
                    and time.monotonic() - last_flush_time >= checkpoint_flush_seconds):
                wm_iso = datetime.fromtimestamp(watermark_second, tz=timezone.utc).isoformat()
                try:
                    _maybe_refresh_lock(force=True)
                    cursor_etag = flush_checkpoint(
                        ws_s3, ws["bucket"], ws["prefix"], source_id,
                        source["bucket"], source["prefix"],
                        wm_iso, _merged_failed_keys(), cursor_etag, now_utc.isoformat(),
                        files_processed=len(succeeded_keys),
                        records_accepted=counters["accepted"],
                        records_skipped_pre_creation=counters["skipped_pre_creation"] + counters["skipped_new_group"])
                    flushed_watermark_second = watermark_second
                    last_flush_time = time.monotonic()
                    log.info("Checkpoint flushed: watermark=%s [%s]", wm_iso, fmt_elapsed(t0))
                except CursorConflictError as e:
                    log.error("Cursor CAS conflict — another run has taken over: %s", e)
                    conflict = True
                    break

            # Budget check at file boundary
            if budget.should_stop():
                # Drain the current second
                while file_idx < total_files:
                    nk, nlm = results[file_idx]
                    if _last_modified_second(nlm) != file_second:
                        break
                    try:
                        fe, rc = process_file(
                            s3, source["bucket"], nk, None, now_ms, rules, counters, samples,
                            default_host=source.get("default_host"),
                            last_modified_ms=int(nlm.timestamp() * 1000))
                        total_records += rc
                        dests_d = {lg for (lg, _ls) in fe}
                        if mode == "live":
                            new_d = ensure_groups_for_events(
                                cw, dests_d - creation_times.keys(),
                                created_groups, creation_times,
                                cw_cfg["retention_days"], cw_cfg["retention_mode"],
                                created_this_run)
                            new_groups_this_run |= new_d
                            fe, sk_e, sk_n = filter_pre_creation(
                                fe, creation_times, new_groups=new_groups_this_run)
                        else:
                            fe, sk_e, sk_n = filter_pre_creation(
                                fe, creation_times, assume_now_ms=now_ms,
                                new_groups=new_groups_this_run)
                        counters["skipped_pre_creation"] += sk_e
                        counters["skipped_new_group"] += sk_n
                        for dest, evts in fe.items():
                            all_events[dest].extend(evts)
                        bs = build_batches(fe)
                        all_batches.extend(bs)
                        if mode == "live" and bs:
                            fb = write_batches(cw, bs, created_groups, created_streams,
                                              live_stats, t0,
                                              cw_cfg["retention_days"],
                                              cw_cfg["retention_mode"],
                                              created_this_run,
                                              created_streams_this_run=created_streams_this_run)
                            if fb:
                                raise RuntimeError(f"{fb} CloudWatch batch(es) failed")
                        succeeded_keys.append(nk)
                    except LockLostError:
                        raise
                    except Exception as e:
                        log.error("Failed to process %s: %s", nk, e)
                        new_failed_keys.append((nk, nlm))
                        if len(new_failed_keys) > ws["max_failed_keys"]:
                            log.error("Circuit breaker tripped during drain")
                            circuit_tripped = True
                            break
                    file_idx += 1
                    _maybe_refresh_lock()

                # After draining, advance watermark to this second
                if not circuit_tripped:
                    if watermark_second is None or file_second > watermark_second:
                        watermark_second = file_second
                interrupted = True
                log_progress("Budget stop: drained second %d, watermark advanced [%s]", file_second, fmt_elapsed(t0))
                break

    except LockLostError:
        log.error("Lock lost — another run took over source %s. "
                  "Stopping this source; cursor not written.", source_id)
        conflict = True

    # --- Post-loop: cursor management ---
    files_remaining = total_files - file_idx

    if conflict:
        status = "conflict"
    elif circuit_tripped:
        status = "failed"
    elif interrupted:
        # Flush final watermark
        if flush_allowed and watermark_second is not None:
            wm_iso = datetime.fromtimestamp(watermark_second, tz=timezone.utc).isoformat()
            try:
                _maybe_refresh_lock(force=True)
                cursor_etag = flush_checkpoint(
                    ws_s3, ws["bucket"], ws["prefix"], source_id,
                    source["bucket"], source["prefix"],
                    wm_iso, _merged_failed_keys(), cursor_etag, now_utc.isoformat(),
                    files_processed=len(succeeded_keys),
                    records_accepted=counters["accepted"],
                    records_skipped_pre_creation=counters["skipped_pre_creation"] + counters["skipped_new_group"])
                log.info("Final checkpoint (interrupted): watermark=%s", wm_iso)
            except (CursorConflictError, LockLostError) as e:
                log.error("Cursor/lock conflict on final flush: %s", e)
                conflict = True
        status = "conflict" if conflict else "interrupted"
    else:
        # Clean completion
        if _should_advance_cursor(mode, continue_flag, max_files, max_records,
                                  len(new_failed_keys), ws["max_failed_keys"]):
            wm_iso = None
            if watermark_second is not None:
                wm_iso = datetime.fromtimestamp(watermark_second, tz=timezone.utc).isoformat()
            try:
                _maybe_refresh_lock(force=True)
                finalize_cursor(
                    ws_s3, ws["bucket"], ws["prefix"], source_id,
                    source["bucket"], source["prefix"],
                    wm_iso, _merged_failed_keys(),
                    len(succeeded_keys), counters["accepted"],
                    counters["skipped_pre_creation"] + counters["skipped_new_group"],
                    cursor_etag, now_utc.isoformat())
            except CursorConflictError as e:
                log.error("Cursor CAS conflict on finalize: %s", e)
                return RunResult("conflict", len(succeeded_keys), files_remaining,
                                 wm_iso or "", time.monotonic() - t0,
                                 "CAS conflict on finalize")
            except LockLostError as e:
                log.error("Lock lost before finalize: %s", e)
                return RunResult("conflict", len(succeeded_keys), files_remaining,
                                 wm_iso or "", time.monotonic() - t0,
                                 "lock lost before finalize")
        else:
            reason = []
            if mode != "live":
                reason.append(f"mode={mode}")
            if not continue_flag:
                reason.append("--continue not set")
            if max_files is not None:
                reason.append("--max-files set")
            if max_records is not None:
                reason.append("--max-records set")
            if reason:
                log_progress("Cursor not advanced: %s", ", ".join(reason))
        status = "completed"

    end_utc = datetime.now(timezone.utc)
    log_progress("Source %s at %s UTC [%s]",
                 status, end_utc.strftime("%Y-%m-%d %H:%M:%S"), fmt_elapsed(t0))

    # Summary for this source
    keys = [r[0] for r in results]

    class _FakeArgs:
        pass
    fa = _FakeArgs()
    fa.mode = mode
    fa.start_datetime = start_dt.isoformat()
    fa.end_datetime = end_dt.isoformat()
    fa.max_files = max_files
    fa.max_records = max_records

    print_summary(fa, keys, counters, all_events, samples, all_batches,
                  live_stats if mode == "live" else None,
                  created_groups, created_streams,
                  created_this_run=created_this_run,
                  created_streams_this_run=created_streams_this_run)

    wm_str = ""
    if watermark_second is not None:
        wm_str = datetime.fromtimestamp(watermark_second, tz=timezone.utc).isoformat()

    return RunResult(
        status=status,
        files_processed=len(succeeded_keys),
        files_remaining=files_remaining,
        watermark=wm_str,
        elapsed_seconds=time.monotonic() - t0,
        stop_reason=status,
    )


def run_single_file(config, s3_uri, mode, max_file_bytes=0):
    """Process exactly one S3 object. No cursor/lock/watermark/budget.

    Returns exit code: 0 success, 1 failure.
    """
    if not s3_uri.startswith("s3://"):
        log.error("Invalid S3 URI: %s", s3_uri)
        return EXIT_FAILED
    parts = s3_uri[5:].split("/", 1)
    if len(parts) != 2 or not parts[1]:
        log.error("Invalid S3 URI: %s", s3_uri)
        return EXIT_FAILED
    bucket, key = parts

    ws = config["workspace"]
    cw_cfg = config["cloudwatch"]
    rules = load_rules(config["rules_file"], region=ws["region"])
    now_utc = datetime.now(timezone.utc)
    now_ms = int(now_utc.timestamp() * 1000)
    t0 = time.monotonic()

    # Find matching source config or use defaults
    source_cfg = None
    for src in config["sources"]:
        if bucket == src["bucket"]:
            source_cfg = src
            break
    if source_cfg is None:
        source_cfg = {"bucket": bucket, "prefix": "", "region": ws["region"],
                      "role_arn": None, "default_host": None}

    s3 = make_client("s3", source_cfg["region"], source_cfg.get("role_arn"), sts_region=ws["region"])

    # Size guard
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except Exception as e:
        log.error("Failed to head_object %s: %s", s3_uri, e)
        return EXIT_FAILED

    if max_file_bytes and head.get("ContentLength", 0) > max_file_bytes:
        log.error("File %s exceeds max_file_bytes (%d > %d)",
                  s3_uri, head["ContentLength"], max_file_bytes)
        return EXIT_FAILED

    # Process
    cw = make_client("logs", cw_cfg["region"], cw_cfg.get("role_arn"), sts_region=ws["region"])
    creation_times = load_creation_times(cw)

    counters = {
        "parsed": 0, "malformed": 0, "expired": 0,
        "future": 0, "oversized": 0, "accepted": 0,
        "sid_fallbacks": 0, "skipped_pre_creation": 0,
        "skipped_new_group": 0,
    }
    samples = defaultdict(list)
    created_groups = set()
    created_streams = set()
    created_this_run = set()
    live_stats = {"sent": 0, "failed": 0, "server_rejections": 0}

    try:
        last_modified = head.get("LastModified")
        last_modified_ms = int(last_modified.timestamp() * 1000) if last_modified else now_ms

        file_events, records_consumed = process_file(
            s3, bucket, key, None, now_ms, rules, counters, samples,
            default_host=source_cfg.get("default_host"),
            last_modified_ms=last_modified_ms)

        # C4: ensure groups exist before filtering
        dests = {lg for (lg, _ls) in file_events}
        if mode == "live":
            ensure_groups_for_events(cw, dests - creation_times.keys(),
                                    created_groups, creation_times,
                                    cw_cfg["retention_days"],
                                    cw_cfg["retention_mode"], created_this_run)
            file_events, sk_exist, sk_new = filter_pre_creation(
                file_events, creation_times)
        else:
            file_events, sk_exist, sk_new = filter_pre_creation(
                file_events, creation_times, assume_now_ms=now_ms)
        counters["skipped_pre_creation"] += sk_exist
        counters["skipped_new_group"] += sk_new

        batches = build_batches(file_events)

        if mode == "live" and batches:
            failed_batches = write_batches(
                cw, batches, created_groups, created_streams, live_stats, t0,
                cw_cfg["retention_days"], cw_cfg["retention_mode"],
                created_this_run)
            if failed_batches:
                raise RuntimeError(f"{failed_batches} CloudWatch batch(es) failed")

        log.info("Single-file %s: %d accepted, %d batches sent [%s]",
                 s3_uri, counters["accepted"], live_stats["sent"], fmt_elapsed(t0))
        return EXIT_COMPLETED

    except Exception as e:
        log.error("Failed to process %s: %s", s3_uri, e)
        return EXIT_FAILED


def main():
    args = parse_args()

    # Resolve env fallbacks
    args.max_runtime_seconds = _resolve_int(
        args.max_runtime_seconds, "MAX_RUNTIME_SECONDS", 0)
    args.runtime_safety_fraction = _resolve_float(
        args.runtime_safety_fraction, "RUNTIME_SAFETY_FRACTION", 0.90)
    args.max_file_bytes = _resolve_int(
        args.max_file_bytes, "MAX_FILE_BYTES", 0)

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    # Single-file mode
    if args.process_file:
        _validate_single_file_args(args)
        config = load_config(args.config)
        rc = run_single_file(config, args.process_file, args.mode, args.max_file_bytes)
        sys.exit(rc)

    # Window mode — require start/end
    if not args.start_datetime or not args.end_datetime:
        print("ERROR: --start-datetime and --end-datetime are required (unless --process-file is used)",
              file=sys.stderr)
        sys.exit(1)

    config = load_config(args.config)
    ws = config["workspace"]

    # --- C2: attach S3 run-log handler immediately after config loads ---
    now_utc = datetime.now(timezone.utc)
    run_date = now_utc.strftime("%Y-%m-%d")
    run_timestamp = now_utc.strftime("%Y%m%d_%H%M%S")
    ws_s3 = boto3.client("s3", region_name=ws["region"], config=client_config())
    s3_log_handler = S3LogHandler(ws_s3, ws["bucket"], ws["prefix"],
                                  run_date, run_timestamp, args.mode)
    s3_log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s",
                                                  datefmt="%H:%M:%S"))
    logging.getLogger().addHandler(s3_log_handler)
    summary_log.addHandler(s3_log_handler)

    # --- C3: try/except/finally so finalize() always runs ---
    exit_code = EXIT_COMPLETED
    try:
        # load_rules logged here (only call — removed redundant one)
        rules = load_rules(config["rules_file"], region=ws["region"])
        log.info("Loaded %d group definitions from %s",
                 len(rules.get("groups", {})), config["rules_file"])

        start_dt = parse_utc_datetime(args.start_datetime)
        end_dt = parse_utc_datetime(args.end_datetime)
        if end_dt <= start_dt:
            print("ERROR: --end-datetime must be after --start-datetime", file=sys.stderr)
            sys.exit(1)

        cutoff_date = (now_utc - timedelta(days=14)).date()
        if start_dt.date() < cutoff_date:
            log.warning("--start-datetime %s is older than 14 days from now (%s). "
                         "Events before %s will be filtered as expired.",
                         args.start_datetime, cutoff_date.isoformat(), cutoff_date.isoformat())

        t0 = time.monotonic()
        log_progress("Started at %s UTC", now_utc.strftime("%Y-%m-%d %H:%M:%S"))
        log_progress("Run parameters:")
        log_progress("  config:      %s", args.config)
        log_progress("  start-datetime: %s UTC", args.start_datetime)
        log_progress("  end-datetime:   %s UTC", args.end_datetime)
        log_progress("  mode:        %s", args.mode)
        log_progress("  continue:    %s", args.continue_flag)
        log_progress("  max-files:   %s", args.max_files or "(none)")
        log_progress("  max-records: %s", args.max_records or "(none)")
        log_progress("  max-runtime: %s", args.max_runtime_seconds or "(unlimited)")
        log_progress("  log-level:   %s", args.log_level)

        # Handle --reset-cursor
        if args.reset_cursor is not None:
            _handle_reset_cursor(args, config, ws_s3)

        # Build budget
        budget = RuntimeBudget(t0, args.max_runtime_seconds, args.runtime_safety_fraction)

        # Run
        result = run_window(config, start_dt, end_dt, budget, args.continue_flag, args.mode,
                            max_files=args.max_files, max_records=args.max_records, t0=t0)
        sys.stdout.flush()

        # Summary line
        log_progress("Run %s: %d files processed, %d remaining, watermark=%s, elapsed=%.1fs [%s]",
                     result.status, result.files_processed, result.files_remaining,
                     result.watermark, result.elapsed_seconds, fmt_elapsed(t0))

        # Total run time
        total_secs = int(time.monotonic() - t0)
        h, rem = divmod(total_secs, 3600)
        m, s = divmod(rem, 60)
        log_progress("Total Run Time:  %d min %d seconds [%02d:%02d:%02d]",
                     h * 60 + m, s, h, m, s)

        exit_code = result.exit_code

    except SystemExit as e:
        exit_code = e.code if isinstance(e.code, int) else EXIT_FAILED
    except Exception as e:
        log.exception("Run aborted: %s", e)
        exit_code = EXIT_FAILED
    finally:
        # --- C4: log Run log line *before* finalize so it's in the S3 log ---
        log_progress("Run log: s3://%s/%s/run-logs/%s/%s_%s_part*.log (%d part(s)) [%s]",
                     ws["bucket"], ws["prefix"], run_date, run_timestamp, args.mode,
                     s3_log_handler.pending_parts, fmt_elapsed(t0))
        s3_log_handler.finalize()
        logging.getLogger().removeHandler(s3_log_handler)
        summary_log.removeHandler(s3_log_handler)

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
