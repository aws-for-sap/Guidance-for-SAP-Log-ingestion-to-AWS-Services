# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Lambda entry point for logserv-cw-connector."""

import logging
import os
import time
from datetime import datetime, timezone

from connector.config import load_config
from connector.routing import load_rules
from connector.runtime_budget import RuntimeBudget
from logserv_cw_connector import run_window, run_single_file

log = logging.getLogger("logserv-cw-connector")

# Module-scope cache for warm starts / Managed Instance reuse
_cached_config = None
_cached_rules = None


def _get_config():
    global _cached_config, _cached_rules
    if _cached_config is not None:
        return _cached_config, _cached_rules

    config_uri = os.environ.get("CONFIG_S3_URI")
    config_path = os.environ.get("CONFIG_PATH")
    source = config_uri or config_path
    if not source:
        raise ValueError("CONFIG_S3_URI or CONFIG_PATH must be set")

    _cached_config = load_config(source)
    _cached_rules = load_rules(_cached_config["rules_file"], region=_cached_config["workspace"]["region"])
    return _cached_config, _cached_rules


def _require_configured_source(config, s3_uri):
    """Reject a single-file event for an object outside the configured sources."""
    if not s3_uri.startswith("s3://"):
        raise ValueError(f"Invalid S3 URI: {s3_uri}")
    bucket, _, key = s3_uri[5:].partition("/")
    for src in config["sources"]:
        prefix = src["prefix"].rstrip("/") + "/"
        if bucket == src["bucket"] and key.startswith(prefix) and ".." not in key.split("/"):
            return
    raise ValueError(f"Object is not under a configured source bucket and prefix: {s3_uri}")


def lambda_handler(event, context):
    """Lambda entry — thin dispatcher. No business logic."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    config, rules = _get_config()
    event = event or {}

    # Single-file mode
    s3_uri = event.get("s3_uri")
    if not s3_uri and "bucket" in event and "key" in event:
        s3_uri = f"s3://{event['bucket']}/{event['key']}"

    if s3_uri:
        _require_configured_source(config, s3_uri)
        max_file_bytes = int(os.environ.get("MAX_FILE_BYTES", "0"))
        rc = run_single_file(config, s3_uri, mode="live", max_file_bytes=max_file_bytes)
        if rc != 0:
            raise RuntimeError(f"Single-file processing failed for {s3_uri}")
        return {"status": "success", "s3_uri": s3_uri}

    # Scheduled/window mode
    start_str = event.get("start") or os.environ.get("START_DATETIME")
    end_str = event.get("end") or os.environ.get("END_DATETIME")

    if start_str:
        start_dt = datetime.fromisoformat(start_str).replace(tzinfo=timezone.utc)
    else:
        start_dt = None  # will use watermark via --continue

    if end_str:
        end_dt = datetime.fromisoformat(end_str).replace(tzinfo=timezone.utc)
    else:
        end_dt = datetime.now(timezone.utc)

    if start_dt is None:
        # Relative mode: start from 24h ago (watermark will skip already-processed)
        from datetime import timedelta
        start_dt = end_dt - timedelta(days=1)

    # Budget
    max_runtime = int(os.environ.get("MAX_RUNTIME_SECONDS", "0"))
    if max_runtime == 0 and context:
        remaining_ms = context.get_remaining_time_in_millis()
        max_runtime = remaining_ms / 1000

    safety_fraction = float(os.environ.get("RUNTIME_SAFETY_FRACTION", "0.90"))
    t0 = time.monotonic()
    budget = RuntimeBudget(t0, max_runtime, safety_fraction)

    result = run_window(config, start_dt, end_dt, budget,
                        continue_flag=True, mode="live", t0=t0)

    return {
        "status": result.status,
        "files_processed": result.files_processed,
        "files_remaining": result.files_remaining,
        "watermark": result.watermark,
        "elapsed_seconds": round(result.elapsed_seconds, 1),
    }
