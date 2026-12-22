#!/bin/bash
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

# run_logserv_connector_INGEST_LATEST_LOGS.sh — v1.2
# Runs logserv_cw_connector.py with flock to prevent concurrent runs on this host.
# The connector also acquires an S3 conditional-write lock per source, which
# provides cross-tier concurrency protection (EC2 + container + Lambda).
# flock is kept as belt-and-suspenders for local single-host safety.
#
# Run logs are stored in the workspace S3 bucket automatically.
#
# Deploy:
#   chmod +x /opt/logserv-cw-connector/run_logserv_connector_INGEST_LATEST_LOGS.sh
#
# Cron examples:
#
#   Near-real-time (every 15 min). Install the job in the crontab of the app user
#   (sudo crontab -u sap-logserv-cw-conn sample-crontab.txt). The job line must not start with sudo:
#   */15 * * * * env APP_DIR=/opt/logserv-cw-connector PYTHON=/opt/logserv-cw-connector/.venv/bin/python /opt/logserv-cw-connector/run_logserv_connector_INGEST_LATEST_LOGS.sh
#
# Exit codes: 0=completed/already-running, 3=interrupted(budget), 5=CAS conflict, 1=failed
# The wrapper exits with the connector's exit code (pipefail), so cron and monitoring see failures.

set -o pipefail

PYTHON="${PYTHON:-python3.12}"
APP_DIR="${APP_DIR:-/opt/logserv-cw-connector}"
# Lock file in the app directory (owned by the app user), not in world-writable /tmp.
LOCK_FILE="${LOCK_FILE:-${APP_DIR}/logserv-connector.lock}"
CONFIG="${APP_DIR}/logserv_config.yaml"
LOG_DIR="${APP_DIR}/log"

YESTERDAY_MIDNIGHT=$(date -u -d "yesterday" +%Y-%m-%dT00:00)
NOW=$(date -u +%Y-%m-%dT%H:%M:%S)
TIMESTAMP=$(date +%Y%m%d_%H%M%S)

# flock -n: non-blocking — if another run is active, exit immediately
exec 200>"${LOCK_FILE}"
flock -n 200 || { echo "Another instance is running. Exiting."; exit 0; }

mkdir -p "${LOG_DIR}"

# Clean up local logs older than 14 days
find "${LOG_DIR}" -name "logserv_cw_connector_*.log" -type f -mtime +14 -delete

cd "${APP_DIR}" || exit 1
# You can add if you like:
# --max-runtime-seconds 840 = 14 minutes, leaves 1 min headroom before the
# next 15-min cron fires. The connector stops at a file boundary, flushes the
# watermark, and the next invocation resumes from where this one left off.
#
# Set to 0 for unlimited (daily batch use case).
"${PYTHON}" logserv_cw_connector.py \
  --config "${CONFIG}" \
  --start-datetime "${YESTERDAY_MIDNIGHT}" \
  --end-datetime "${NOW}" \
  --continue \
  --mode live \
  --log-level ERROR 2>&1 | tee "${LOG_DIR}/logserv_cw_connector_${TIMESTAMP}.log"
exit "${PIPESTATUS[0]}"
