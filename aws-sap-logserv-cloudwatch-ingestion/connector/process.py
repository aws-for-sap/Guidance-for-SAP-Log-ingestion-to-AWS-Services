# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""File processing — NDJSON + CSV + AWS .log parsing, record validation, routing."""

import csv
import gzip
import io
import json
import logging
import re
from collections import defaultdict
from datetime import datetime, timezone

from connector.routing import resolve_log_group

log = logging.getLogger("logserv-cw-connector")

REQUIRED_FIELDS = ("_time", "_raw", "host", "source", "clz_dir", "clz_subdir", "clzfilename")
MAX_AGE_MS = 14 * 24 * 3600 * 1000
MAX_FUTURE_MS = 2 * 3600 * 1000
MAX_EVENT_BYTES = 1_048_576


_AWSLOG_TS_RE = re.compile(r"\d{8}T\d{4}Z")


def extract_awslogs_path_metadata(s3_key):
    """Extract routing metadata from an AWSLogs S3 key.

    Handles variable-depth paths:
      .../AWSLogs/{account}/{service}/{region}/{YYYY}/{MM}/{DD}/{file}
      .../AWSLogs/{account}/WAFLogs/{region}/{name}/{YYYY}/{MM}/{DD}/{HH}/{file}

    Returns (clz_dir, clz_subdir, clzfilename, host_id).
    """
    parts = s3_key.split("/")
    filename = parts[-1]

    try:
        aws_idx = parts.index("AWSLogs")
    except ValueError:
        return "unknown", "unknown", filename, None

    clz_dir = "AWSLogs"
    clz_subdir = parts[aws_idx + 2] if len(parts) > aws_idx + 2 else "unknown"

    # Extract host identifier from filename:
    #   {account}_{service}_{region}_{identifier}_{YYYYMMDDTHHMMZ}_{suffix}.log
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    segments = stem.split("_")
    ts_idx = None
    for i, seg in enumerate(segments):
        if _AWSLOG_TS_RE.fullmatch(seg):
            ts_idx = i
            break
    # identifier sits between region (index 2) and timestamp
    host_id = None
    if ts_idx is not None and ts_idx > 3:
        host_id = "_".join(segments[3:ts_idx])
    return clz_dir, clz_subdir, filename, host_id


def _parse_alb_timestamp(line):
    """Extract epoch seconds from ALB access log line (ISO field at index 1)."""
    try:
        field = line.split(" ", 3)[1]
        dt = datetime.fromisoformat(field.replace("Z", "+00:00"))
        return dt.timestamp()
    except Exception:
        return None


def iterate_awslog(body, s3_key, last_modified_ms, default_host):
    """Yield (line_no, record_dict) from an AWS .log file.

    Detects log type from S3 key and applies per-type parsing:
      - ALB: raw line as _raw, ISO timestamp from field 1
      - VPC Flow Logs: key=value pairs as _raw, epoch from 'start' column
      - WAF: raw JSON line as _raw, epoch ms from 'timestamp' field
    """
    clz_dir, clz_subdir, clzfilename, host_id = extract_awslogs_path_metadata(s3_key)
    host = host_id or default_host
    fallback_time = last_modified_ms / 1000

    text = body.read().decode("utf-8", errors="replace")
    lines = text.splitlines()

    if clz_subdir == "vpcflowlogs":
        # First line is header
        if not lines:
            return
        header = lines[0].split()
        start_idx = header.index("start") if "start" in header else None
        for line_no, line in enumerate(lines[1:], 2):
            if not line.strip():
                continue
            fields = line.split()
            message = " | ".join(f"{k}={v}" for k, v in zip(header, fields))
            ts = fallback_time
            if start_idx is not None and start_idx < len(fields):
                try:
                    ts = float(fields[start_idx])
                except (ValueError, TypeError):
                    pass
            yield line_no, {
                "_time": ts,
                "_raw": message,
                "host": host,
                "source": s3_key,
                "clz_dir": clz_dir,
                "clz_subdir": clz_subdir,
                "clzfilename": clzfilename,
            }

    elif clz_subdir == "WAFLogs":
        for line_no, line in enumerate(lines, 1):
            line = line.strip()
            if not line:
                continue
            ts = fallback_time
            try:
                obj = json.loads(line)
                if "timestamp" in obj:
                    ts = obj["timestamp"] / 1000.0
            except (json.JSONDecodeError, TypeError, ValueError):
                log.warning("Malformed WAF JSON: %s line %d", s3_key, line_no)
                continue
            yield line_no, {
                "_time": ts,
                "_raw": line,
                "host": host,
                "source": s3_key,
                "clz_dir": clz_dir,
                "clz_subdir": clz_subdir,
                "clzfilename": clzfilename,
            }

    else:
        # ALB / default: raw line, ISO timestamp from field 1
        for line_no, line in enumerate(lines, 1):
            line = line.strip()
            if not line:
                continue
            ts = _parse_alb_timestamp(line) or fallback_time
            yield line_no, {
                "_time": ts,
                "_raw": line,
                "host": host,
                "source": s3_key,
                "clz_dir": clz_dir,
                "clz_subdir": clz_subdir,
                "clzfilename": clzfilename,
            }


def extract_path_metadata(s3_key):
    """Extract clz_dir, clz_subdir, clzfilename from S3 key path.

    Key pattern: {prefix}/{clz_dir}/{clz_subdir}/{YYYY}/{MM}/{DD}/{filename}
    """
    parts = s3_key.split("/")
    filename = parts[-1]
    clz_subdir = parts[-5] if len(parts) >= 5 else "unknown"
    clz_dir = parts[-6] if len(parts) >= 6 else "unknown"

    # Validate date components exist at expected positions
    if len(parts) >= 4:
        dd, mm, yyyy = parts[-2], parts[-3], parts[-4]
        if not (len(yyyy) == 4 and yyyy.isdigit() and
                len(mm) == 2 and mm.isdigit() and
                len(dd) == 2 and dd.isdigit()):
            log.warning("Non-standard path depth for CSV: %s — routing to default group", s3_key)
            return "unknown", "unknown", filename

    return clz_dir, clz_subdir, filename


def iterate_csv(body, s3_key, last_modified_ms, default_host):
    """Yield (line_no, record_dict) from CSV body."""
    text = body.read().decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    clz_dir, clz_subdir, clzfilename = extract_path_metadata(s3_key)
    for line_no, row in enumerate(reader, 2):  # line 1 is header
        message = " | ".join(f"{k}={v}" for k, v in row.items() if v)
        yield line_no, {
            "_time": last_modified_ms / 1000,
            "_raw": message,
            "host": default_host,
            "source": s3_key,
            "clz_dir": clz_dir,
            "clz_subdir": clz_subdir,
            "clzfilename": clzfilename,
        }


def _process_record(rec, key, line_no, now_ms, rules, counters, samples, events):
    """Validate and route a single record (shared by NDJSON and CSV paths)."""
    try:
        timestamp_ms = int(float(rec["_time"]) * 1000)
    except (ValueError, TypeError):
        counters["malformed"] += 1
        log.warning("Invalid _time: %s line %d", key, line_no)
        return

    age_ms = now_ms - timestamp_ms
    if age_ms > MAX_AGE_MS:
        counters["expired"] += 1
        return
    if -age_ms > MAX_FUTURE_MS:
        counters["future"] += 1
        return

    message = rec["_raw"]
    if not isinstance(message, str):
        counters["malformed"] += 1
        log.warning("Invalid _raw (not a string): %s line %d", key, line_no)
        return
    msg_bytes = len(message.encode("utf-8"))
    if msg_bytes > MAX_EVENT_BYTES:
        counters["oversized"] += 1
        log.warning("Oversized event (%d bytes): %s line %d", msg_bytes, key, line_no)
        return

    log_group = resolve_log_group(
        rules, rec["clz_dir"], rec["clz_subdir"],
        rec["clzfilename"], rec["source"])

    if "/no-sid/" in log_group:
        counters["sid_fallbacks"] += 1
        log.warning("SID fallback to 'no-sid': %s line %d", key, line_no)

    log_stream = rec["host"]

    counters["accepted"] += 1
    dest = (log_group, log_stream)
    events[dest].append((timestamp_ms, message, msg_bytes))

    if len(samples[dest]) < 3:
        samples[dest].append({
            "timestamp_ms": timestamp_ms,
            "message": message[:200],
            "log_group": log_group,
            "log_stream": log_stream,
        })


class _GzipBody:
    """Wrap an S3 streaming body and decompress it on the fly (gzip)."""

    def __init__(self, body):
        self._gz = gzip.GzipFile(fileobj=body, mode="rb")

    def read(self, *args):
        return self._gz.read(*args)

    def iter_lines(self):
        return iter(self._gz)


def process_file(s3, bucket, key, max_records_remaining, now_ms, rules, counters, samples,
                 default_host=None, last_modified_ms=None):
    events = defaultdict(list)
    records_consumed = 0

    log.debug("Reading %s", key)
    resp = s3.get_object(Bucket=bucket, Key=key)
    body = resp["Body"]

    # A key that ends in .gz holds a gzip file (forwarder with Decompress=false).
    # Decompress while reading and use the name without .gz to pick the parser.
    type_key = key
    if key.endswith(".gz"):
        body = _GzipBody(body)
        type_key = key[:-3]

    is_csv = type_key.endswith(".csv")
    is_awslog = type_key.endswith(".log") and "/AWSLogs/" in type_key

    if is_awslog:
        if last_modified_ms is None:
            lm = resp.get("LastModified")
            last_modified_ms = int(lm.timestamp() * 1000) if lm else int(now_ms)
        if default_host is None:
            default_host = f"{bucket}_{key.split('/')[0]}"

        for line_no, rec in iterate_awslog(body, key, last_modified_ms, default_host):
            if max_records_remaining is not None and records_consumed >= max_records_remaining:
                break
            records_consumed += 1
            counters["parsed"] += 1
            _process_record(rec, key, line_no, now_ms, rules, counters, samples, events)
    elif is_csv:
        if last_modified_ms is None:
            lm = resp.get("LastModified")
            last_modified_ms = int(lm.timestamp() * 1000) if lm else int(now_ms)
        if default_host is None:
            default_host = f"{bucket}_{key.split('/')[0]}"

        for line_no, rec in iterate_csv(body, key, last_modified_ms, default_host):
            if max_records_remaining is not None and records_consumed >= max_records_remaining:
                break
            records_consumed += 1
            counters["parsed"] += 1
            _process_record(rec, key, line_no, now_ms, rules, counters, samples, events)
    else:
        for line_no, raw_line in enumerate(body.iter_lines(), 1):
            if max_records_remaining is not None and records_consumed >= max_records_remaining:
                break

            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            records_consumed += 1
            counters["parsed"] += 1

            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                counters["malformed"] += 1
                log.warning("Malformed JSON: %s line %d", key, line_no)
                continue

            if not isinstance(rec, dict):
                counters["malformed"] += 1
                log.warning("JSON line is not an object: %s line %d", key, line_no)
                continue
            missing = [f for f in REQUIRED_FIELDS if f not in rec]
            if missing:
                counters["malformed"] += 1
                log.warning("Missing fields %s: %s line %d", missing, key, line_no)
                continue

            _process_record(rec, key, line_no, now_ms, rules, counters, samples, events)

    return events, records_consumed
