<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AgentCore client: run_ai_log_analyst.py

`run_ai_log_analyst.py` starts a run of the analyst on Amazon Bedrock AgentCore Runtime. It shows the run log until the run ends, then prints and downloads the outputs from Amazon Simple Storage Service (Amazon S3). The [AgentCore reference](../README.md) describes the runtime and the AWS Identity and Access Management (IAM) roles.

The client needs Python 3 and boto3 only. Many SAP hosts on Red Hat Enterprise Linux or SUSE Linux Enterprise Server have Python 3 and no AWS Command Line Interface (AWS CLI). The client talks to AWS directly with boto3.

## Install

Install boto3 with this command:

```bash
python3 -m pip install "boto3==1.44.3"
```

PyYAML is optional. With PyYAML, the client parses the workload YAML to find the output prefix. Without it, a built-in scanner reads both the single value form and the list form.

## Credentials and permissions

The client uses standard AWS credentials, such as an instance role or your AWS CloudShell identity. The calling identity (R2) needs these permissions:

- `bedrock-agentcore:InvokeAgentRuntime` on the runtime ARN.
- `s3:GetObject` on the workload YAML under `ai-log-analyst/config/`, on the output and log prefixes, and on `ai-log-analyst/runs/`.
- `s3:ListBucket` on the bucket, to find output keys.

The runtime execution role (R1) calls Amazon Bedrock, CloudWatch Logs, AWS STS, Amazon S3 and Amazon Simple Notification Service (Amazon SNS). The client never calls those services for the run.

## Usage

To watch a run and collect the outputs, use this command:

```bash
export AILA_RUNTIME_ARN=arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/<RUNTIME_ID>
python3 run_ai_log_analyst.py \
  --config s3://<BUCKET>/ai-log-analyst/config/my-workload.yaml \
  --region us-east-1
```

To analyze an incident window in UTC, add the start and end times:

```bash
python3 run_ai_log_analyst.py \
  --config s3://<BUCKET>/ai-log-analyst/config/my-workload.yaml \
  --starttime 2026-10-03T20:00:00 --endtime 2026-10-03T23:59:59
```

When the run ends, the client does these steps:

1. It prints the S3 URIs of the dashboard, the report and the run log.
2. It prints an `aws s3 cp <uri> .` command for each file. In CloudShell, you can then use **Actions**, **Download file**.
3. It downloads the three files to `./ailog-<session_id>/`, unless you pass `--no-download`.

For a scheduled run, pass `--no-tail`. The client starts the run and exits. This crontab line runs it daily at 06:00 UTC:

```text
0 6 * * * cd /home/ec2-user/ai-log-analyst-src/deployment/agentcore/client && AILA_RUNTIME_ARN=<ARN> /usr/bin/python3 run_ai_log_analyst.py --config s3://<BUCKET>/ai-log-analyst/config/my-workload.yaml --no-tail >> /home/ec2-user/ai-log-analyst-client.log 2>&1
```

Change the folder and the log path to match your host. A log path in the home folder needs no root access.

## Flags

The client accepts these flags:

| Flag | Default | Purpose |
|---|---|---|
| `--config` | Required | `s3://` URI of the workload YAML |
| `--runtime-arn` | `AILA_RUNTIME_ARN` | AgentCore runtime ARN |
| `--region` | `AWS_DEFAULT_REGION`, else `us-east-1` | Region of the runtime |
| `--starttime`, `--endtime` | None | Incident window in UTC. Use both or neither |
| `--poll-seconds` | `10` | Seconds between log polls |
| `--no-tail` | Off | Start the run and exit |
| `--no-download` | Off | Print the URIs and commands without downloading |
| `--out-dir` | `./ailog-<session_id>` | Local download folder |

## Exit codes

The client returns these exit codes:

| Code | Meaning |
|---|---|
| `0` | The run completed. This includes runs that found no log lines |
| `1` | The run failed with program exit code 1, or the client failed |
| `2` | The program received bad arguments |
| `3` | The outcome is unknown, because the session was lost. Check the run log in Amazon S3 |

## Session IDs

A run uses two IDs:

- `runtimeSessionId`, in the form `ala-<uuid>`, routes calls to the same runtime session. Use it for every call of one run.
- `session_id`, from the start response, names the run inside that session. Pass it to `action:tail`.

If you stop the client with Ctrl+C, the run continues. To attach again, reuse both IDs with `action:tail` from the last cursor. If `dropped` is greater than 0, the log buffer lost some lines. The full log is always in the S3 run log. Test with a 2-hour window before a full look-back run.
