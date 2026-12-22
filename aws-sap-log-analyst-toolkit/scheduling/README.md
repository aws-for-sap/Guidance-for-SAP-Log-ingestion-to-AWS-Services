<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# Batch runner: component reference

This folder contains `ai-log-analyst-run-batch` and an example schedule. The script runs the SAP AI Log Analyst for a list of workload configs, one after another, under one lock.

For installation, options, exit codes, scope and scheduling, see the [repository README](../README.md#choose-the-systems-in-a-run).

## Files

The folder contains the following files:

| File | Purpose |
|---|---|
| `ai-log-analyst-run-batch` | The Bash script. Install it as `/usr/local/bin/ai-log-analyst-run-batch` |
| `ai-log-analyst-batch.crontab.example` | Example crontab for the app user with two batches over the same systems |

## How the script runs a batch

The script runs the following steps:

1. It reads the configs from the command line and from each `--list` file. It ignores blank lines and lines that start with `#`.
2. With `--days N`, it reads the clock once and computes one UTC window for every config.
3. It checks that the wrapper exists and that every local config exists. If one is missing, it stops before the first run.
4. Unless `DRY_RUN=1` is set, it takes the lock with `flock`. It waits up to `AILOG_LOCK_WAIT` seconds, or exits at once.
5. It runs the wrapper `ai-log-analyst-run` once for each config, in list order. A failed config does not stop the others.
6. It prints a summary with the exit code of each config.

Each config runs through the standard wrapper. So the run log, the stderr log and the `run-history.log` entry are the same as for a single run. The lock covers batches only. A run started directly with `ai-log-analyst-run` does not take it.
