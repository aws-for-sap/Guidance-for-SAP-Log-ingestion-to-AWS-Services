<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# CloudWatch Ingestion connector skill

> **Purpose.** Written for an **AI agent**. If you are reading it yourself, start with [`README.md`](README.md). Load this file so that the agent can reason about the CloudWatch Ingestion connector. The file explains what the connector is, when it fits, and how to turn a requirement into a correct, validated deployment.
>
> **Order of authority.** (1) The `Parameters` block of [`deployment/logserv-cw-connector-ec2.yaml`](deployment/logserv-cw-connector-ec2.yaml) and the fields of [`logserv_config_sample.yaml`](logserv_config_sample.yaml). (2) The matching section of [`README.md`](README.md). (3) The public documentation linked at the end of this file. (4) This file. Where a higher source and this file disagree, the higher source wins.
>
> **If you cannot read a source,** say so in the hand-back and name what you were unable to check. Never build a command or a parameter from memory.
>
> **Version.** Connector v1.2, updated 2026-12-21.

## How to use this skill

Match the request, then read the section that the table names. You do not need to read this file from start to finish.

| The user asks | Section | Read |
|---------------|---------|------|
| What the connector is, and how it works | [What it is](#what-it-is) | Knowledge |
| Whether it fits their need | [When to use it](#when-to-use-it) | Knowledge |
| Deploy it for them | [Intake](#intake), then [Hand back](#hand-back) | Generator |
| Choose EC2, Lambda or a container | [Choose the deployment option](#choose-the-deployment-option) | Generator |
| Logs are missing or a run failed | [Troubleshoot](#troubleshoot) | Both |
| Add a source, a role or a log group rule | [Extend an existing deployment](#extend-an-existing-deployment) | Generator |
| Replay a time window | [Constraint checklist](#constraint-checklist), then [Validate](#validate) | Generator |

Five rules always apply:

1. **Ground the request first.** Read the architecture section of `README.md` before you answer.
2. **Check the fit before you recommend the connector.** Say when it is the wrong tool.
3. **Never invent a parameter, a config key or a command-line option.** Read the template, the sample config and `parse_args` in `logserv_cw_connector.py`.
4. **Read the source, then review your result against the same source.**
5. **The authoritative gate is the mode ladder.** A `dry-run` and a `preview` on the same window must pass before any `live` run. A change set decides a template change.

## What it is

SAP LogServ delivers operating system, database and SAP application logs to an Amazon S3 bucket. The CloudWatch Ingestion connector (the connector) reads those files on a schedule and writes each record to Amazon CloudWatch Logs. In the recommended pattern, it reads the Destination bucket that the SAP LogServ Log Forwarder fills in a Staging account. It creates one log group for each SAP system and log type, in the form `/sap-logserv/<sid>/<layer>/<log-name>`. The log stream is the host name.

Four design decisions shape the behavior:

- **Polling with a cursor.** The connector selects files by S3 LastModified time. A cursor file in a workspace bucket records the last finished file. See "Cursor and failed files" in `README.md`.
- **State in S3.** The cursor, the lock and the run logs live in the workspace bucket. A new instance continues from the old cursor. The workspace bucket is not the S3 data lake of the SAP AI Log Analyst.
- **S3 conditional writes** create the lock and update the cursor. Two runs cannot share a source.
- **Skip records older than their log group.** CloudWatch Logs Insights cannot query them.

## Constraints that bite

The following table lists the constraints, the symptom of each and the fix:

| Constraint | Symptom | Fix |
|------------|---------|-----|
| Records older than the log group are skipped | First `live` run shows `Records written: 0` and a high skip count | No action. Records from later files are written |
| A deleted log group is created again with a new creation time | Older records for that group never appear | Do not delete log groups. Do not replay old windows into a new group |
| Events older than 14 days are dropped | High `Records expired` count | Use a window in the last 14 days |
| `--reset-cursor` runs in every mode | The cursor is gone after a `dry-run` | Pass it only when a replay is intended |
| A live run without `--continue` saves no cursor | The same events appear twice after the next run | Always pass `--continue` for regular runs |
| The wrapper window starts at yesterday 00:00 UTC | Files from an outage longer than one day are never read | Run the connector by hand with an earlier start |
| The S3 gateway endpoint reaches only same-Region buckets | A source bucket in another Region uses the NAT gateway and adds transfer cost | Choose the deployment Region with the source in mind |
| The listing covers only the date folders of the window | A file with an older key date that arrives late is never read | Run the connector by hand with an earlier start |
| The instance role writes only `/sap-logserv/*` in the stack account and Region | `AccessDenied` on `logs:*` for other Regions or accounts | Use a writer role in the log group account |

## When to use it

Use the connector in three cases. The customer has RISE with SAP LogServ. The files are in a Destination bucket in a Staging account (the recommended pattern), or SAP has granted read access to the LogServ bucket. The customer wants the logs in CloudWatch Logs for search, metric filters and alarms.

Use another tool in these cases:

- The files are not yet in a Destination bucket and the customer wants a copy. Use the SAP LogServ Log Forwarder in the Staging account first. It is the recommended pattern. The `README.md` links to it.
- The customer needs near-real-time delivery in under 15 minutes. The connector polls on a schedule.
- The customer needs a data lake and not CloudWatch Logs. This connector does not write to Amazon S3 data lakes.

## Intake

Ask in the customer words. Translate to parameters yourself. Each tier has a default and a flag in the hand-back.

**Required.** The result is wrong on a guess. Ask, offer options, and proceed without an answer only if the user says so. Mark the part 🔴.

- Ask for the bucket, key prefix and Region of the Destination bucket. Ask for the LogServ bucket only if SAP granted read access and the customer does not use the forwarder. (`SourceBucketName`, `SourcePrefix`, `SourceRegion`) With the forwarder, set `SourcePrefix` to the forwarder `DestPrefix` value without the trailing slash. The default `DestPrefix` is `logserv/`, so `SourcePrefix` is `logserv`.
- Ask whether the source bucket is in the same account as the connector. In the recommended pattern it is not: the Destination bucket is in the Staging account. Find who can create the reader role in the Staging account. (`source.role_arn`, `CrossAccountRoleArns`)
- Ask whether the log groups must be in another account or Region. If so, find who creates the writer role. (`cloudwatch.role_arn`, `cloudwatch.region`)
- Ask for the Region and account that run the connector. (`workspace.region`)

**Important.** A safe default exists. Ask once. Then use the default and mark the part 🟡.

- Ask how long the logs must stay. (`CwRetentionDays`, default `30`) If an operator sets retention by hand on some groups, use `respect` and not the default `enforce`. (`CwRetentionMode`)
- Ask for the instance size. Large source files need more memory. (`InstanceType`, default `m8i.large`)
- Check that the Availability Zone offers that type. (`AvailabilityZone`)
- Ask whether to reuse an existing workspace bucket. (`ExistingWorkspaceBucketName`, default blank)

**Good to have.** A safe default exists. Do not press. Apply the default and mark the part 🟢.

- Python version (`PythonVersion`, default `3.12`), root volume size (`RootVolumeGiB`, default `20`), Amazon Virtual Private Cloud (Amazon VPC) ranges (`VpcCidr`, default `10.20.0.0/16`).
- VPC Flow Logs (`EnableVpcFlowLogs`, default `true`) and their retention (`FlowLogRetentionDays`, default `30`).
- Schedule. The default is every 15 minutes.

## Choose the deployment option

The following table maps each need to a deployment option:

| If the user needs | Use |
|-------------------|-----|
| A working deployment with no existing compute | The EC2 template, `deployment/logserv-cw-connector-ec2.yaml`. See the Deployment section of `README.md` |
| Event-driven or scheduled serverless runs | `connector.handler.lambda_handler`. The user builds and secures it. See "Other compute" in `README.md` |
| An existing container platform | The same command line as cron, with `--max-runtime-seconds` so that the task stops before the next one starts |
| One file replayed | `--process-file s3://<bucket>/<key>`. It takes no lock and saves no cursor |

## Assembly order

Read the page in the second column before you write the part in the third column.

| Step | Read first | Produces | Depends on |
|------|------------|----------|------------|
| 1 | Prerequisites in `README.md` | Source bucket, prefix, Region | None |
| 2 | Parameters table in `README.md` | Stack parameter overrides | Step 1 |
| 3 | Cross-account section in `README.md` | Reader and writer roles, then a stack update with `CrossAccountRoleArns` | Step 1, if roles are needed |
| 4 | Configure section in `README.md` | `logserv_config.yaml` edits | Steps 2 and 3 |
| 5 | Run modes in `README.md` | `dry-run` and `preview` commands for a 2-hour window | Step 4 |
| 6 | Scheduled runs in `README.md` | Crontab line | Step 5 passes |

## Constraint checklist

**Accepted by the service:**

- [ ] The config has `source:` or `sources:`, not both. No two sources share a bucket and prefix.
- [ ] `retention_days` is a valid CloudWatch Logs value. `retention_mode` is `enforce` or `respect`.
- [ ] `rules_file` exists. A relative path resolves from the folder of the config file.
- [ ] Every `role_arn` is listed in `CrossAccountRoleArns` and trusts the exact instance role ARN.
- [ ] `source.prefix` has no leading or trailing slash in the stack parameter.

**Does what you meant:**

- [ ] The regular command has `--mode live` and `--continue`. Without `--continue`, no cursor is saved.
- [ ] `--max-files` and `--max-records` are absent from the scheduled command. They stop the cursor from advancing.
- [ ] `workspace.region` is the Region where the connector runs. AWS Security Token Service (AWS STS) calls use it.
- [ ] Only one host runs each source. A second host with the same workspace bucket gives exit code `5`.
- [ ] The crontab job line does not start with `sudo`, and the file has LF line endings.
- [ ] The Unmapped groups line is empty, or the customer accepts `/sap-logserv/<sid>/other/unknown`.

**Checked the right thing afterward:**

- [ ] The run summary shows `Batches failed: 0`.
- [ ] `aws logs describe-log-groups --log-group-name-prefix /sap-logserv/` lists the expected groups and retention.
- [ ] A cursor file exists under `<workspace-prefix>/cursors/` in the workspace bucket.

## Validate

Creating or changing billable resources belongs to the user. Give the exact command, say what to review in the output, and ask the user to send back the error if it fails.

Run the check commands in this order. The user runs the `live` step.

```bash
python logserv_cw_connector.py --config logserv_config.yaml \
  --start-datetime <YYYY-MM-DDTHH:MM> --end-datetime <YYYY-MM-DDTHH:MM> --mode dry-run
python logserv_cw_connector.py --config logserv_config.yaml \
  --start-datetime <YYYY-MM-DDTHH:MM> --end-datetime <YYYY-MM-DDTHH:MM> --mode preview --max-files 5
```

In the `dry-run` output, check these items:

- The `Found N files` line is greater than 0.
- The `Records malformed` count is low.
- The `Unmapped groups` line lists no folder that the customer cares about.
- The first run in a new account can show most records as skipped because the log groups do not exist yet. The summary labels them `would be older than a new log group`.

The mode ladder is a gate on configuration and counts. It does not prove AWS Identity and Access Management (IAM) write access to CloudWatch Logs, because both modes skip the write calls. The first `live` run proves it.

## Hand back

Deliver all five items:

1. **The result**: the config edits, the stack parameters or the commands, with the checks that ran.
2. **The deployment option and why.**
3. **The residual manual steps** that no template can do:
   - Upload of the connector package and the install command with its SHA-256 value.
   - The reader role in the Staging account, the writer role in the log group account if used, and their trust policies.
   - The stack update with `CrossAccountRoleArns`, after the roles exist and before the first run.
   - The reader role for the SAP AI Log Analyst in the Ingestion account. It needs `logs:StartQuery`, `logs:GetQueryResults` and `logs:DescribeLogGroups` for `/sap-logserv/*`.
   - The crontab installation.
   - The reader role and the bucket policy of the Destination bucket in the Staging account. A grant of read access to the LogServ bucket by SAP applies only when the customer does not use the forwarder.
4. **The flag report**: every default or assumption, with the part it affects, marked 🔴, 🟡 or 🟢.
5. **What cannot be observed here**, and why. Examples are the live write to CloudWatch Logs and the bucket policy in the Staging account.

To report a wrong result, the user files an issue with the prompt, the output and the expected result.

## Troubleshoot

Work through the causes in this order. Ask for the evidence in the second column. The user runs every command and pastes the result.

| Symptom | Ask for | Likely cause, most likely first |
|---------|---------|---------------------------------|
| No new log events in CloudWatch Logs | The last run log under `<workspace-prefix>/run-logs/` | Crontab missing or starts with `sudo`; lock held by another run; records older than the log group; window too narrow |
| Exit code `5` | The `Lock lost` or `Cursor CAS conflict` line | A second host on the same workspace bucket; a file that took more than 20 minutes |
| Exit code `1` | The `Failed to process` and `FATAL` lines | Missing permission; `DescribeLogGroups` failure; more failed files than `max_failed_keys` |
| `Source path changed ... Cursor is invalid` | The config source block and the cursor file | Bucket or prefix changed. Run once with `--reset-cursor <bucket>/<prefix>` |
| Duplicate events | Whether `--continue` was set and whether two hosts ran | Run without `--continue`; a replay after a cursor reset; a retry of a file with written batches |
| `AccessDenied` on the source bucket | `aws sts get-caller-identity` and the bucket policy | Prefix outside `SourcePrefix`; AWS Key Management Service (AWS KMS) key without `kms:Decrypt`; wrong account; reader role in the Staging account missing or not listed in `CrossAccountRoleArns` |
| Many `Records expired` | The `--start-datetime` value | Window older than 14 days |
| Instance loses contact during a run | The size of the largest file | Out of memory. Choose a larger instance type |

Report the finding in the customer terms, name the section of `README.md`, and propose the fix as a minimal diff. The README Troubleshoot table has the full list. Link to it. Do not copy it.

## Extend an existing deployment

To extend a deployment, follow these steps:

1. Read the existing `logserv_config.yaml` and follow its names and conventions.
2. Run only the intake questions that the change needs.
3. Check how the change interacts with what exists. A new source needs its own cursor and lock. A new role needs a trust policy and an entry in `CrossAccountRoleArns`.
4. For a routing change, edit the rules file only. A renamed `log_name` creates a new log group.
5. Hand back a minimal diff, the affected sections and the flag report.

If the connector cannot do what the user asks, say so and name what can.

## Worked example

> *We use RISE with SAP. Our forwarder copies the LogServ files to a Destination bucket in a Staging account. We want the HANA and OS logs in CloudWatch in our Ingestion account, and alarms later.*

**Translate.** The Destination bucket is in the Staging account, so `source.role_arn` is needed. The log groups stay in the Ingestion account, which runs the connector. This fits the connector.

**Intake.** The user gives the bucket name, prefix `logserv` and Region `us-east-1`. The retention answer is missing, so the default `30` days applies and the part gets 🟡. The user wants no operator-set retention, so `enforce` applies.

**Assemble.** Deploy the template with `SourceBucketName` and `SourcePrefix`. Create the reader role on the Destination bucket in the Staging account. Then update the stack with `CrossAccountRoleArns` set to its ARN. Set `source.role_arn` in the config.

**Constraint check.** The reader role trusts the exact instance role ARN. `workspace.region` is `us-east-1`. The crontab has `--continue` through the wrapper.

**Hand back.** The result is the parameter list, the config edit and the two `dry-run` commands. The manual steps are the package upload, the role creation and the crontab. The first `live` run belongs to the user.

## Quick-reference facts

The following table lists the fixed values of the connector:

| Fact | Value |
|------|-------|
| Default `--mode` | `dry-run` |
| Log group form | `/sap-logserv/<sid>/<layer>/<log-name>` |
| Default retention and mode | `30` days, `enforce` |
| Cursor checkpoint interval | 60 seconds |
| Lock refresh interval | 60 seconds |
| Lock takeover after | 1200 seconds without refresh |
| Run stops on lost lock after | 600 seconds without refresh |
| Record age limit | 14 days in the past, 2 hours in the future |
| Maximum message size | 1 MB |
| Batch limit | 10,000 events or 1 MiB |
| Default `max_failed_keys`, `max_retries` | `100`, `3` |
| Exit codes | `0` done or already running, `3` time limit, `5` conflict, `1` failed |
| Default runtime safety fraction | `0.90` |
| File types read | `.json`, `.csv`, `.log`, and the same with a `.gz` ending (gzip) |
| Default stack and cron schedule | `logserv-cw-connector`, every 15 minutes UTC |

## Authoritative references

Use the following references:

- [Guidance for SAP Log ingestion to AWS Services](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services)
- [Amazon S3 conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)
- [CloudWatch Logs Insights](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/AnalyzingLogData.html)
- [PutLogEvents API reference](https://docs.aws.amazon.com/AmazonCloudWatchLogs/latest/APIReference/API_PutLogEvents.html)
- This repository: [`README.md`](README.md), [`AGENTS.md`](AGENTS.md)

## Revision history

The following table lists the changes to this file:

| Date | Change |
|------|--------|
| 2026-11-25 | First version. |
