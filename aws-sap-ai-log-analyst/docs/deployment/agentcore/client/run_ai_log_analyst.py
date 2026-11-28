#!/usr/bin/env python3
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

# =============================================================================
# run_ai_log_analyst.py  —  EC2 / CloudShell client for AI Log Analyst on AgentCore
# -----------------------------------------------------------------------------
# Starts a run on an AgentCore Runtime, tails its logs live until done/failed,
# then reports the S3 output locations, prints ready-to-paste `aws s3 cp`
# commands, and (optionally) downloads the outputs to a local per-run folder.
#
# WHY PYTHON + boto3 (not bash+jq): RHEL 8/9 and SLES 15 ship bash + python3 but
# NOT boto3, AWS CLI, or jq. This path needs ONE install (boto3) and no AWS CLI;
# boto3 is a pure-python wheel (easy offline/vendored install in locked-down SAP
# hosts) and matches the container's own runtime.
#
# INSTALL:   python3 -m pip install boto3        (only dependency)
# AUTH:      standard AWS credentials (EC2 instance role, or CloudShell identity).
#            The caller principal (R2) needs:
#              bedrock-agentcore:InvokeAgentRuntime
#              s3:GetObject on the output prefix + runs/*  (for --download)
#              s3:ListBucket on the bucket                 (fallback key discovery)
#
# TWO MODES:
#   interactive (default): start -> tail -> report outputs -> download
#   fire-and-forget (--no-tail): start and exit (for cron; rely on SNS/manifest)
#
# EXIT CODES (mirrors the core, so this script is cron/pipeline friendly):
#   0 run completed ok (incl. "no log lines found")
#   1 run error (core exit 1), or client-side failure
#   2 bad CLI args to the core (core exit 2)
#   3 client could not determine run outcome (e.g. session lost mid-run)
# =============================================================================

import argparse
import json
import os
import sys
import time
import uuid

try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ClientError
except ImportError:
    sys.stderr.write(
        "ERROR: boto3 is required. Install it with:\n"
        "    python3 -m pip install boto3\n"
    )
    sys.exit(1)


def _parse_args():
    p = argparse.ArgumentParser(
        description="Run AI Log Analyst on AgentCore and collect its outputs.",
    )
    p.add_argument("--config", required=True,
                   help="s3:// URI of the workload YAML to run")
    p.add_argument("--runtime-arn", default=os.environ.get("AILA_RUNTIME_ARN"),
                   help="AgentCore runtime ARN (or set AILA_RUNTIME_ARN)")
    p.add_argument("--region", default=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
                   help="AWS region of the runtime (default us-east-1)")
    p.add_argument("--starttime", help="Incident window start, UTC YYYY-MM-DDTHH:MM:SS")
    p.add_argument("--endtime", help="Incident window end, UTC YYYY-MM-DDTHH:MM:SS")
    p.add_argument("--poll-seconds", type=int, default=10,
                   help="Seconds between tail polls (default 10)")
    p.add_argument("--no-tail", action="store_true",
                   help="Start the run and exit immediately (cron fire-and-forget)")
    p.add_argument("--no-download", action="store_true",
                   help="Do not download outputs locally (still prints URIs + cp cmds)")
    p.add_argument("--out-dir", default=None,
                   help="Local dir for downloads (default ./ailog-<session_id>/)")
    args = p.parse_args()
    if not args.runtime_arn:
        p.error("--runtime-arn is required (or set AILA_RUNTIME_ARN)")
    if bool(args.starttime) != bool(args.endtime):
        p.error("--starttime and --endtime must be given together (or neither)")
    if not args.config.startswith("s3://"):
        p.error("--config must be an s3:// URI for the AgentCore deployment")
    return args


def _clients(region):
    cfg = Config(retries={"mode": "standard", "max_attempts": 5},
                 read_timeout=70, connect_timeout=10)
    ac = boto3.client("bedrock-agentcore", region_name=region, config=cfg)
    s3 = boto3.client("s3", region_name=region, config=cfg)
    return ac, s3


def _invoke(ac, runtime_arn, session_id, payload):
    """One InvokeAgentRuntime call; returns the parsed JSON response body.

    Retries the brief, retryable 409 (session provision/teardown) with backoff.
    """
    body = json.dumps(payload).encode("utf-8")
    for attempt in range(6):
        try:
            resp = ac.invoke_agent_runtime(
                agentRuntimeArn=runtime_arn,
                runtimeSessionId=session_id,
                contentType="application/json",
                accept="application/json",
                payload=body,
            )
            raw = resp["response"].read()
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            return json.loads(raw) if raw else {}
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if "Conflict" in code or "409" in str(e):
                time.sleep(min(2 ** attempt, 15))
                continue
            raise
    raise RuntimeError("InvokeAgentRuntime kept returning a retryable conflict")


def _coerce_location(item):
    """One location entry may be a bare string or a mapping like
    {'path': 's3://...', 'region': 'us-east-1'}. Return its string, else None."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        p = item.get("path") or item.get("location") or item.get("uri")
        return p if isinstance(p, str) else None
    return None


def _pick_s3_prefix(v):
    """From a config value (str | dict | list of those) choose the best prefix:
    prefer an s3:// entry; otherwise the first usable string; else None.
    Guarantees a str (or None) so callers can safely .rstrip()."""
    candidates = []
    if isinstance(v, list):
        for item in v:
            c = _coerce_location(item)
            if c:
                candidates.append(c)
    else:
        c = _coerce_location(v)
        if c:
            candidates.append(c)
    for c in candidates:
        if c.startswith("s3://"):
            return c
    return candidates[0] if candidates else None


def _read_yaml_prefixes(s3, config_uri):
    """Read output_locations / log_locations from the workload YAML in S3.

    Used as the authoritative source of the S3 prefixes (and to fix the
    wrapper-fallback case). Best-effort: tolerates PyYAML being absent by a
    tiny line scan (the keys are simple scalars).
    """
    assert config_uri.startswith("s3://")
    bucket, key = config_uri[5:].split("/", 1)
    try:
        txt = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
    except Exception:
        return {}
    prefixes = {}
    try:
        import yaml  # optional
        data = yaml.safe_load(txt) or {}
        for k in ("output_locations", "log_locations"):
            p = _pick_s3_prefix(data.get(k))
            if p:
                prefixes[k] = p
    except Exception:
        # PyYAML not installed. Scan the two keys by hand, handling BOTH shapes:
        #   output_locations: "s3://..."                      (inline scalar)
        #   output_locations:
        #     - path: "s3://..."                              (list of mappings)
        #       region: "us-east-1"
        #     - "s3://..."                                    (list of scalars)
        # Collect every candidate under each key, then prefer the s3:// one —
        # matching _pick_s3_prefix, so a boto3-only host (no PyYAML) still gets
        # the S3 prefix and not a local path.
        buckets = {"output_locations": [], "log_locations": []}
        cur = None
        for raw in txt.splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            matched_key = None
            for k in ("output_locations", "log_locations"):
                if stripped.startswith(k + ":"):
                    matched_key = k
                    break
            if matched_key:
                inline = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                if inline:
                    buckets[matched_key].append(inline)
                    cur = None            # inline scalar — no block follows
                else:
                    cur = matched_key     # a block list follows
                continue
            if cur is None:
                continue
            if raw[:1] not in (" ", "\t"):   # dedent ends the block
                cur = None
                continue
            item = stripped.lstrip("-").strip()
            for field in ("path:", "location:", "uri:"):
                if item.startswith(field):
                    val = item.split(":", 1)[1].strip().strip('"').strip("'")
                    if val:
                        buckets[cur].append(val)
                    break
            else:
                cand = item.strip('"').strip("'")
                if cand.startswith(("s3://", "/", "./", "../")):
                    buckets[cur].append(cand)
        for k, vals in buckets.items():
            pick = next((v for v in vals if v.startswith("s3://")),
                        vals[0] if vals else None)
            if pick:
                prefixes[k] = pick
    return prefixes


def _print_outputs(final, yaml_prefixes, out_dir, s3, do_download):
    """Report S3 URIs, print aws s3 cp commands, optionally download locally."""
    def _uri(kind):
        name = final.get(f"{kind}_filename")
        # Prefer the workload YAML prefix (AUTHORITATIVE — it is literally where
        # the core wrote the file) + the wrapper-derived filename. The wrapper's
        # own *_s3_uri is only a best-effort guess: when the core doesn't echo a
        # file's full URI, the wrapper falls back to the first s3:// prefix it
        # saw in stdout, which can be the config/customer-defaults prefix rather
        # than output_locations — producing a config/ URI that 404s on download.
        # _pick_s3_prefix guarantees a str or None, so .rstrip() is safe.
        key = "log_locations" if kind == "run_log" else "output_locations"
        prefix = (yaml_prefixes.get(key) or "").rstrip("/")
        if name and prefix:
            return f"{prefix}/{name}"
        # Fallbacks: the wrapper's direct URI, else nothing.
        direct = final.get(f"{kind}_s3_uri")
        if direct:
            return direct
        return None

    report = _uri("report")
    dashboard = _uri("dashboard")
    run_log = _uri("run_log")
    items = [("dashboard", dashboard), ("report", report), ("run log", run_log)]
    items = [(label, u) for label, u in items if u]

    print("\n" + "=" * 70)
    print("Outputs in S3:")
    for label, u in items:
        print(f"  {label:9s} {u}")

    print("\nDownload from CloudShell (Actions \u25b8 Download file):")
    for _, u in items:
        print(f"  aws s3 cp {u} .")

    if do_download and items:
        os.makedirs(out_dir, exist_ok=True)
        print(f"\nDownloading to {out_dir}/ :")
        for label, u in items:
            bucket, key = u[5:].split("/", 1)
            dest = os.path.join(out_dir, os.path.basename(key))
            try:
                s3.download_file(bucket, key, dest)
                print(f"  \u2713 {os.path.basename(key)}")
            except Exception as e:  # noqa: BLE001
                print(f"  \u2717 {os.path.basename(key)} - {e} "
                      f"(use the aws s3 cp command above instead)")
    print("=" * 70)


def main():
    args = _parse_args()
    ac, s3 = _clients(args.region)
    runtime_session_id = f"ala-{uuid.uuid4()}"   # ONE id, reused for routing

    # ---- 1) start the run -------------------------------------------------
    start_payload = {"config": args.config, "emit_manifest": True}
    if args.starttime:
        start_payload["starttime"] = args.starttime
        start_payload["endtime"] = args.endtime
    print(f"[client] starting run; runtimeSessionId={runtime_session_id}")
    started = _invoke(ac, args.runtime_arn, runtime_session_id, start_payload)
    if started.get("status") == "error":
        sys.stderr.write(f"ERROR from runtime: {started.get('error')}\n")
        return 1
    run_sid = started.get("session_id")
    print(f"[client] run started: session_id={run_sid}  status={started.get('status')}")

    if args.no_tail:
        print("[client] --no-tail set; not waiting. Collect outputs from S3 / SNS "
              "/ the result manifest when the run finishes.")
        print(f"[client] re-attach later with: --config {args.config} "
              f"(reuse runtimeSessionId {runtime_session_id} + session_id {run_sid})")
        return 0

    # ---- 2) tail the logs until done -------------------------------------
    cursor = 0
    final = None
    print("[client] tailing run logs (Ctrl-C to stop watching; run continues):\n")
    try:
        while True:
            resp = _invoke(ac, args.runtime_arn, runtime_session_id,
                           {"action": "tail", "session_id": run_sid, "cursor": cursor})
            if resp.get("status") == "unknown":
                sys.stderr.write(
                    "\n[client] session no longer has this run in memory "
                    "(it may have restarted). Check the S3 run log / result "
                    "manifest for the outcome.\n")
                return 3
            for line in resp.get("lines", []):
                print(line)
            if resp.get("dropped"):
                print(f"[client] ...({resp['dropped']} earlier lines rolled off "
                      f"the buffer; full log is in S3/CloudWatch)")
            cursor = resp.get("next_cursor", cursor)
            if resp.get("done"):
                final = resp
                break
            time.sleep(args.poll_seconds)
    except KeyboardInterrupt:
        print("\n[client] stopped watching. The run continues on the server.")
        print(f"[client] re-attach: reuse runtimeSessionId {runtime_session_id} "
              f"+ session_id {run_sid}, action=tail, cursor={cursor}")
        return 0

    # ---- 3) classify outcome ---------------------------------------------
    exit_code = final.get("exit_code")
    msg = {0: "success (includes 'no log lines found')",
           1: "run error (config / cost cap / unhandled)",
           2: "bad arguments to the core"}.get(exit_code, f"unknown ({exit_code})")
    print(f"\n[client] run complete \u2014 core exit {exit_code}: {msg}")

    # ---- 4) report + fetch outputs ---------------------------------------
    if exit_code == 0:
        out_dir = args.out_dir or f"./ailog-{run_sid}"
        # The `tail` response does NOT carry the output filename/URI keys — the
        # wrapper stores those in the run record and returns them from the
        # `status` action. Fetch it once now and merge so _print_outputs has
        # report_filename / *_s3_uri to work with (else the block prints blank).
        try:
            status_rec = _invoke(ac, args.runtime_arn, runtime_session_id,
                                 {"action": "status", "session_id": run_sid})
            if isinstance(status_rec, dict) and status_rec.get("status") != "unknown":
                merged = dict(status_rec)
                merged.update(final)          # keep tail's exit_code/done
                for k in ("report_filename", "dashboard_filename", "run_log_filename",
                          "report_s3_uri", "dashboard_s3_uri", "run_log_s3_uri",
                          "run_timestamp"):
                    if status_rec.get(k) is not None:
                        merged[k] = status_rec[k]
                final = merged
        except Exception as e:  # noqa: BLE001 - status is best-effort
            print(f"[client] note: could not fetch final status record ({e}); "
                  f"will reconstruct output URIs from the workload YAML prefixes.")
        yaml_prefixes = _read_yaml_prefixes(s3, args.config)
        _print_outputs(final, yaml_prefixes, out_dir, s3,
                       do_download=not args.no_download)

    return 0 if exit_code == 0 else (exit_code if exit_code in (1, 2) else 1)


if __name__ == "__main__":
    sys.exit(main())
