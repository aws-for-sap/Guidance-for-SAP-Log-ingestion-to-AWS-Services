# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""YAML config loader and validation for logserv-cw-connector v1.1."""

import os
import sys

import boto3
import yaml

from connector.clients import client_config

VALID_RETENTION_DAYS = {
    0, 1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365,
    400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653,
}


def _read_s3_uri(uri, region=None):
    """Read an S3 object by URI. Returns bytes.

    region -- optional client region. When None, falls back to the AWS_REGION
              env var if set, otherwise boto3's default resolution (unchanged).
    """
    if not uri.startswith("s3://"):
        raise ValueError(f"Not an S3 URI: {uri}")
    parts = uri[5:].split("/", 1)
    if len(parts) != 2 or not parts[1]:
        raise ValueError(f"Invalid S3 URI: {uri}")
    bucket, key = parts
    region = region or os.environ.get("AWS_REGION") or None
    s3 = boto3.client("s3", region_name=region, config=client_config()) if region else boto3.client("s3", config=client_config())
    resp = s3.get_object(Bucket=bucket, Key=key)
    return resp["Body"].read()


def load_config(path_or_uri):
    if path_or_uri.startswith("s3://"):
        try:
            raw_bytes = _read_s3_uri(path_or_uri)
            raw = yaml.safe_load(raw_bytes.decode("utf-8"))
        except Exception as e:
            _fail(f"Failed to load config from S3: {path_or_uri}: {e}")
    else:
        path = path_or_uri
        if not os.path.isfile(path):
            _fail(f"Config file not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)

    if not isinstance(raw, dict):
        _fail("Config file must be a YAML mapping")

    config_dir = ""
    if not path_or_uri.startswith("s3://"):
        config_dir = os.path.dirname(os.path.abspath(path_or_uri))
    errors = []

    # --- workspace ---
    ws = raw.get("workspace")
    if not isinstance(ws, dict):
        _fail("Missing or invalid 'workspace' section")
    workspace = {
        "bucket": _require_str(ws, "workspace.bucket", errors),
        "prefix": ws.get("prefix", "logserv-connector") or "logserv-connector",
        "region": _require_str(ws, "workspace.region", errors),
        "max_failed_keys": _positive_int(ws, "max_failed_keys", 100, errors),
        "max_retries": _positive_int(ws, "max_retries", 3, errors),
    }

    # --- cloudwatch ---
    cw = raw.get("cloudwatch")
    if not isinstance(cw, dict):
        _fail("Missing or invalid 'cloudwatch' section")
    retention_days = cw.get("retention_days", 30)
    if retention_days not in VALID_RETENTION_DAYS:
        errors.append(f"cloudwatch.retention_days={retention_days} is not a valid CW value. "
                      f"Valid: {sorted(VALID_RETENTION_DAYS)}")
    retention_mode = cw.get("retention_mode", "enforce")
    if retention_mode not in ("enforce", "respect"):
        errors.append(f"cloudwatch.retention_mode must be 'enforce' or 'respect', got '{retention_mode}'")
    cloudwatch = {
        "region": _require_str(cw, "cloudwatch.region", errors),
        "role_arn": (cw.get("role_arn") or "").strip() or None,
        "retention_days": retention_days,
        "retention_mode": retention_mode,
    }

    # --- rules_file ---
    rules_file = raw.get("rules_file", "")
    if not rules_file:
        errors.append("rules_file must be specified")
    elif rules_file.startswith("s3://"):
        try:
            raw_bytes = _read_s3_uri(rules_file, region=workspace["region"] or None)
            yaml.safe_load(raw_bytes.decode("utf-8"))
        except Exception as e:
            errors.append(f"rules_file from S3 is invalid: {e}")
    else:
        if not os.path.isabs(rules_file):
            rules_file = os.path.join(config_dir, rules_file)
        if not os.path.isfile(rules_file):
            errors.append(f"rules_file not found: {rules_file}")
        if rules_file and os.path.isfile(rules_file):
            try:
                with open(rules_file, "r", encoding="utf-8") as f:
                    yaml.safe_load(f)
            except yaml.YAMLError as e:
                errors.append(f"rules_file is not valid YAML: {e}")

    # --- sources ---
    sources = _normalize_sources(raw, errors)

    # Validate source uniqueness
    seen = set()
    for src in sources:
        key = (src["bucket"], src["prefix"])
        if key in seen:
            errors.append(f"Duplicate source: bucket={src['bucket']} prefix={src['prefix']}")
        seen.add(key)

    if errors:
        _fail("Config validation errors:\n  " + "\n  ".join(errors))

    return {
        "workspace": workspace,
        "cloudwatch": cloudwatch,
        "rules_file": rules_file,
        "sources": sources,
    }


def _normalize_sources(raw, errors):
    has_source = "source" in raw
    has_sources = "sources" in raw

    if has_source and has_sources:
        errors.append("Config has both 'source' and 'sources'. Use one or the other.")
        return []

    if not has_source and not has_sources:
        errors.append("Config must have 'source' or 'sources'.")
        return []

    if has_source:
        src = raw["source"]
        if not isinstance(src, dict):
            errors.append("'source' must be a mapping")
            return []
        return [_validate_source(src, "source", errors)]

    raw_sources = raw["sources"]
    if not isinstance(raw_sources, list) or len(raw_sources) == 0:
        errors.append("'sources' must be a non-empty list")
        return []

    return [_validate_source(s, f"sources[{i}]", errors)
            for i, s in enumerate(raw_sources)]


def _validate_source(src, label, errors):
    if not isinstance(src, dict):
        errors.append(f"{label} must be a mapping")
        return {"bucket": "", "prefix": "", "region": "", "role_arn": None, "default_host": None}
    return {
        "bucket": _require_str(src, f"{label}.bucket", errors),
        "prefix": _require_str(src, f"{label}.prefix", errors),
        "region": _require_str(src, f"{label}.region", errors),
        "role_arn": (src.get("role_arn") or "").strip() or None,
        "default_host": (src.get("default_host") or "").strip() or None,
    }


def _require_str(d, key, errors):
    field = key.rsplit(".", 1)[-1]
    val = d.get(field)
    if not val or not str(val).strip():
        errors.append(f"{key} is required and must be non-empty")
        return ""
    return str(val).strip()


def _positive_int(d, key, default, errors):
    val = d.get(key, default)
    try:
        val = int(val)
        if val <= 0:
            raise ValueError
    except (ValueError, TypeError):
        errors.append(f"workspace.{key} must be a positive integer, got {d.get(key)!r}")
        return default
    return val


def _fail(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)
