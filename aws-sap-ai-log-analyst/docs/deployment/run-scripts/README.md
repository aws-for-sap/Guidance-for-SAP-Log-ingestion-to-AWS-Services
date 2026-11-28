<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# Run scripts

These shell scripts are samples that you can run from cron or another scheduler. Change the paths and file names to suit your environment, and test them before use.

The folder holds these scripts:

- `ai-log-analyst-run`: the wrapper that the AWS CloudFormation template installs on the instance. It runs the analyst as the app user and records standard error and the exit code.
- `ai-log-analyst-run-for-last-hour`: runs the analyst for the last full UTC hour, through `ai-log-analyst-run`.

The [main README](../../../README.md#run-hourly-for-the-last-full-hour) describes how to install and schedule them.
