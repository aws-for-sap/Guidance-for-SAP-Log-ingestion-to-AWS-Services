<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst toolkit skill

> **Purpose.** Written for an **AI agent**. If you are reading it yourself, start with [`README.md`](README.md). Load this file so that the agent can reason about the toolkit. It covers what the toolkit is, when it fits, and how to turn a requirement into a correct, validated rollout. The analyst that reads the logs is in the [`aws-sap-ai-log-analyst`](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst) folder of the Guidance repository. This file does not repeat its rules.
>
> **Order of authority.** (1) The `parameters` block of the two templates. (2) The matching section of [`README.md`](README.md) and the component references. (3) The public documentation linked at the end of this file. (4) This file. Where a higher source and this file disagree, the higher source wins.
>
> **If you cannot read a source,** say so in the hand-back and name what you were unable to check. Never build a command or a parameter from memory.
>
> **Version.** Read the template headers. This file is dated 2026-12-21.

## How to use this skill

Match the request, then read the section that the table names.

| The user asks | Section | Read |
|---------------|---------|------|
| What is this, and how does it work | [What it is](#what-it-is) | README, Overview |
| Is this the right tool for us | [When to use it](#when-to-use-it) | README, Overview |
| Which of the three tools do we need | [Choose the deployment option](#choose-the-deployment-option) | README, Overview |
| Collect the logs of our SAP hosts | [Intake](#intake), then [Hand back](#hand-back) | README, Prerequisites and Deployment |
| Run the analyst for many systems on a schedule | [Schedule the analyst](#schedule-the-analyst) | README, Choose the systems in a run and Schedule with cron |
| Which logs does it collect | [Quick-reference facts](#quick-reference-facts) | README, Configure |
| A log group is missing or a host stopped shipping | [Troubleshoot](#troubleshoot) | README, Troubleshoot |
| Change what it collects | [Extend an existing deployment](#extend-an-existing-deployment) | README, Parameters |

Five rules always apply:

1. **Ground the request first.** Find out which hosts run Linux, which run Windows, and who else manages the CloudWatch agent on them.
2. **Check the fit before you recommend the toolkit.** Say when it is the wrong tool.
3. **Never invent a parameter.** Read the `parameters` block of the template. Each one has an allowed pattern or a fixed value list.
4. **Read the source, then review your result against the same source.**
5. **The authoritative gate is a run on one test host.** No offline check replaces it.

## What it is

The toolkit has three independent tools. Two AWS Systems Manager (SSM) Command documents configure the Amazon CloudWatch agent on SAP hosts. One Bash script runs the analyst for a list of workload configs under one lock. The Linux document detects the SAP role of the host and ships SAP, SAP HANA, Pacemaker and operating system logs. The Windows document ships event channels, printer status and SAP EHS WWI request-trace errors. Both name log groups by one convention, so that an analyst workload config can select a system or a layer with a wildcard.

The SSM documents run on the SAP hosts in the SAP systems account. The batch script runs on the analyst instance in the AIOps account. The toolkit does not install the CloudWatch agent. It does not call Amazon Bedrock. It does not create AWS Identity and Access Management (IAM) roles or AWS Key Management Service (AWS KMS) keys.

## Constraints that bite

The following table lists constraints that fail without an obvious error:

| Constraint | Symptom | Fix |
|------------|---------|-----|
| The Linux document applies its configuration with `fetch-config` | Logs or metrics of another team stop | Merge the other settings into the template first. Restore from the backup if needed |
| A wildcard `file_path` sends only the newest file | Some work processes are missing from a group | Add one entry for each file |
| A custom instance profile policy lacks `logs:PutRetentionPolicy`, or an SCP or a permissions boundary denies it. `CloudWatchAgentServerPolicy` includes it | `AccessDenied` in the agent log, and groups keep the default retention | Allow the action for `/sap/*`, or remove the deny |
| OS log paths are RHEL defaults | Groups for `/var/log/secure` or `dnf.log` do not exist on other distributions | Edit the template paths |
| An ASCS host with no Pacemaker and no application server gets the `os-only` role | No SAP logs from that host | Read the role table in `README.md`. Add the missing part by hand |
| The Windows document needs the agent installed | The document stops with an error | Install `AmazonCloudWatchAgent` with `AWS-ConfigureAWSPackage` |
| The agent creates a group only when the first line is written | A quiet log shows no group | Wait for a line, or check the file on the host |
| The SAP hosts and the log groups are in different accounts | Without `LogsTargetRoleArn`, the groups exist in the account of the host, not in the Ingestion account | Set `LogsTargetRoleArn` in both documents, or use one account |

## When to use it

Use it when SAP hosts must ship logs to Amazon CloudWatch Logs under one naming convention, for a landscape of several systems. Use the batch script when one cron line must run the analyst for many workload configs.

Do not use it to install the CloudWatch agent or to create IAM roles. Do not use it for hosts that SSM does not manage. For one host with a custom set of logs, the sample configuration in the planning guide for manual setup can be enough.

## Intake

Ask in the customer's words. Translate to parameters yourself. Each tier has a default and a flag in the hand-back.

**Required.** The result is wrong on a guess. Ask, offer options, and proceed without an answer only if the user says so. Mark the part 🔴.

- Ask which AWS account holds the SAP hosts (SAP systems account). Ask which holds the CloudWatch Logs log groups (Ingestion account). Ask which runs the analyst (AIOps account). If the first two differ, the customer sets `LogsTargetRoleArn` in both documents. See [Deliver logs to another account](README.md#deliver-logs-to-another-account). The delivery is not tested on a host yet.
- Ask which hosts run Linux and which run Windows. Name the role of each Windows host: print server or WWI host (`WorkloadType`).
- Ask for the SAP system ID and the SAP HANA system ID (`SAPSID`, `HANASID`). For other workloads, ask whether the host is a Cloud Connector, a Data Provisioning Agent or a Redwood RunMyJobs node (`WorkloadType`, `DPAgentSID`).
- Ask whether the CloudWatch agent is installed and SSM Agent runs on each host.
- Ask whether another team configures the CloudWatch agent on these hosts. On Linux, the document replaces their configuration.
- Ask which instance profile the hosts use. It must hold `CloudWatchAgentServerPolicy`, which includes `logs:PutRetentionPolicy`, or a custom policy that allows the same actions on `/sap/*`. Ask whether an SCP or a permissions boundary denies `logs:PutRetentionPolicy`.

**Important.** A safe default exists. Ask once. Then use the default and mark the part 🟡.

- Environment token: `sbx`, `dev`, `pp` or `prd` (`WorkloadEnvironment`). Default: `prd`.
- On Windows, append to or replace the existing agent configuration (`ApplyMode`). Default: `append`.
- WWI installation folder (`WWIBaseDir`). Default: `E:\WWI`.
- Windows event levels (`EventLevels`). Default: `ERROR,CRITICAL,WARNING`.
- Retention for security and audit groups. Default: 365 days for audit, security and backup groups, and 90 days for the others.

**Good to have.** A safe default exists. Do not press. Apply the default and mark the part 🟢.

- Back up the existing configuration (`BackupExistingConfig`). Default: `true`.
- Printer-status interval and excluded printers. Defaults: 15 minutes, the three Microsoft virtual printers.
- Metrics on Windows (`CollectMetrics`). Default: `false`.

## Choose the deployment option

Each tool works on its own. The following table shows when to choose each one and where the README describes it:

| Component | Choose it when | Described in the README |
|-----------|----------------|-------------------------|
| Linux SAP CloudWatch agent configuration: the SSM document `AILogAnalyst-DeployCWAgentConfig` | SAP hosts on Linux must ship SAP, SAP HANA, Pacemaker and operating system logs. It also covers SAP Cloud Connector, the SAP HANA Data Provisioning Agent and Redwood RunMyJobs | [Step 2](README.md#step-2-configure-one-linux-host), [Linux document parameters](README.md#linux-document-parameters) and [Log groups of the Linux document](README.md#log-groups-of-the-linux-document) |
| Windows print-log agent: the SSM document `AILogAnalyst-DeployCWAgentConfig-Windows` | Windows print servers and SAP EHS WWI hosts must ship event channels, printer status and WWI request-trace errors | [Step 3](README.md#step-3-configure-one-windows-host), [Windows document parameters](README.md#windows-document-parameters) and [Log groups of the Windows document](README.md#log-groups-of-the-windows-document) |
| Scheduling the analyst: the script `ai-log-analyst-run-batch` | One cron line must run the analyst for many workload configs in sequence, under one lock | [Step 5](README.md#step-5-install-the-batch-runner), [Batch runner options](README.md#batch-runner-options), [Choose the systems in a run](README.md#choose-the-systems-in-a-run) and [Schedule with cron](README.md#schedule-with-cron) |

## Assembly order

Read the page in the second column before you write the part in the third column.

| Step | Read first | Produces | Depends on |
|------|------------|----------|------------|
| 1 | README, Prerequisites | A readiness list for each host and a map of the three accounts | None |
| 2 | README, Deliver logs to another account | The roles and the `sts:AssumeRole` permissions, created in the order in `AGENTS.md`. Skip this step when one account holds the hosts and the log groups | Step 1 |
| 3 | README, Deployment, Step 1 | The two stacks that create the documents | Step 2 |
| 4 | README, Parameters | The `send-command` parameters for one test host | Step 3 |
| 5 | README, Verify | The checks for the test host | Step 4 |
| 6 | README, Deployment, Step 4 | The rollout command with a pinned document version | Step 5 passes |
| 7 | README, Choose the systems in a run | Workload configs and list files | The log groups exist |
| 8 | README, Schedule with cron | Cron lines | Step 7 |

## Constraint checklist

**Acceptance. The platform takes the request.**

- [ ] The SID values match `^[A-Z][A-Z0-9]{2}$`. `HANASID` can also be `NONE`.
- [ ] `WorkloadType` is one of the allowed values of that document.
- [ ] `WorkloadType=sap-abap` has a `SAPSID`. `WorkloadType=dp-agent` has a `DPAgentSID`.
- [ ] The stack deploys the generated Windows template and not the source.

**Intent. The result does what you meant.**

- [ ] The instance profile allows `logs:PutRetentionPolicy` on `/sap/*`, and no SCP or permissions boundary denies it.
- [ ] No other team depends on an agent configuration that the Linux document replaces.
- [ ] The detected Linux role matches the host. Read the first lines of the command output.
- [ ] `RMJCollectAppLogs=true` is set on one node only, because the application logs are on shared storage.
- [ ] The security and audit groups carry a customer managed KMS key if the policy of the customer requires it.
- [ ] The decision on sending these logs to Amazon Bedrock has an owner.

**Verification. You checked the real state.**

- [ ] The agent log has no `E!` or `AccessDenied` lines.
- [ ] `describe-log-groups` shows the expected retention for each group.
- [ ] On Windows, each scheduled task shows `LastTaskResult` 0.
- [ ] `DRY_RUN=1` on the batch script lists every config once.

## Validate

Creating or changing resources belongs to the user. Give the exact command, say what to review in the output, and ask the user to send back the error if it fails. The following command runs the Linux document on one test host:

```bash
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig \
  --targets Key=InstanceIds,Values=<instance-id> \
  --parameters 'SAPSID=S4H,HANASID=HDB'
```

Ask the user to read the whole command output, with `get-command-invocation`. The role, the instance numbers and the log group prefix must match the host. Offline checks do not replace this step.

Read-only commands are different. You can run `describe-log-groups`, `DRY_RUN=1` on the batch script, and the build check for the Windows template, when the user has set up the profile.

## Schedule the analyst

Use the following rules when you write the schedule:

| Need | Use |
|------|-----|
| One report for each system | One workload config for each system, all in one list file |
| Two audiences for the same systems | Two list files and two cron lines. Each audience gets its own `output_locations` |
| The last N whole UTC days | `--days N`, from 1 to 30. The window ends yesterday |
| An exact window, such as an incident | `ai-log-analyst-run` with `--starttime` and `--endtime`. The batch script refuses them |
| A second batch that follows the first | `AILOG_LOCK_WAIT` with the seconds to wait |

Every batch uses one lock file, so batches run one after another. The lock does not cover a run that starts directly with `ai-log-analyst-run`. Measure the run time of one batch before you choose the cron times.

## Hand back

Deliver all five items:

1. **The result**: the commands, the parameters and the list files, with the checks that ran.
2. **The tool and the options, and why**: Linux, Windows or batch, and the values of `WorkloadType` and `ApplyMode`.
3. **The residual manual steps** that no template can do. Examples: install the CloudWatch agent, attach the instance profile permissions, run the commands, set KMS keys, create the workload configs, and add the cron lines.
4. **The flag report**: every default or assumption, with the part it affects, marked 🔴, 🟡 or 🟢.
5. **What cannot be observed here**, and why. Examples are the real role detection on a host and the volume of logs.

To report a wrong result, the user files an issue in the repository with the prompt, the output and the expected result.

## Troubleshoot

Work through the causes in this order. Ask for the evidence in the second column. The user runs every command and pastes the result.

| Symptom | Ask for | Likely cause, most likely first |
|---------|---------|---------------------------------|
| A log group does not appear | The file path on the host and its last write time | The file has no new lines. The path differs from the standard SAP path. The role did not include that part |
| `AccessDenied` for `PutRetentionPolicy` | The agent log lines and the policies of the instance profile | A custom policy replaced `CloudWatchAgentServerPolicy` without `logs:PutRetentionPolicy`. An SCP or a permissions boundary denies it |
| A cluster node stops shipping after a move | `systemctl show amazon-cloudwatch-agent -p Restart` | The drop-in `restart.conf` is missing. Run the document again |
| Logs of another team stopped | The backup file names in the agent configuration folder | The Linux document replaced their configuration |
| A wildcard group misses processes | The group streams | The agent sends only the newest file of a wildcard |
| The batch exits at once with code 1 | The first lines of its output | Another batch holds the lock, or a config or the wrapper is missing |
| A burst of old errors in `aws/cloudwatch-agent` on Windows | The `CollectAgentLog` value | The agent read its whole log on the first run |

Report the finding in the customer's terms, name the section, and propose the fix as a minimal diff.

## Extend an existing deployment

Follow these steps to change a deployment that exists:

1. Read the existing configuration and follow its names and conventions.
2. Run only the intake questions that the change needs.
3. Check how the change interacts with what exists: the log group names, the retention values and the analyst workload configs that select them.
4. Hand back a minimal diff, the affected sections and the flag report.

For a change to the Windows document, the diff goes in the source template, and the user rebuilds the deployable template. If the toolkit cannot do what the user asks, say so and name what can.

## Worked example

> *We run production S4H with an SAP HANA database HDB on a two-node cluster, and a Windows print server. Collect their logs and report on the OS and cluster layers every morning.*

**Translate.** The Linux document with `SAPSID=S4H` and `HANASID=HDB`. The Windows document with `WorkloadType=print`. Two analyst workload configs. One batch list file.

**Intake.** 🔴 The CloudWatch agent state is not known. Ask. 🟡 `WorkloadEnvironment` is `prd` by default. 🟢 Backups stay on.

**Assemble.** Deploy both stacks. Run each document on one test host. Verify. Roll out with a pinned document version. Create `prd-s4h-os.yaml` that selects `/sap/s4h/os/*` and `/sap/s4h/ha/*`. Add one line to a list file and one cron line with `--days 1`.

**Constraint check.** The instance profile uses a custom policy without the retention permission, so the user adds it before the rollout.

**Hand back.** The commands, the two documents and their options, the manual steps, the flag report and the unobserved items.

## Quick-reference facts

The following table lists facts that you can use without a lookup:

| Fact | Value |
|------|-------|
| Linux document name | `AILogAnalyst-DeployCWAgentConfig` |
| Windows document name | `AILogAnalyst-DeployCWAgentConfig-Windows` |
| Linux script timeout and user | 300 seconds, `root` |
| Windows script timeout and user | 600 seconds, `SYSTEM` |
| Recommended CloudWatch agent version | 1.300051.0 or later |
| Linux workload types | `sap-abap`, `cloud-connector`, `dp-agent`, `job-scheduler` |
| Windows workload types | `wwi`, `print` |
| Environment tokens | `sbx`, `dev`, `pp`, `prd` |
| Retention | 365 days for audit, security, kdump, SM20, SAP HANA backup and audit, and Cloud Connector audit. 90 days for the others |
| Log group forms | `/sap/<sid>/<layer>/<log-name>`, `/sap/<component>/<env>/<layer>/<log>` |
| Batch exit codes | 0 all passed, 1 a config failed or no start, 2 bad arguments |
| Batch lock file default | `/opt/ai-log-analyst/run/ai-log-analyst-batch.lock` |
| Windows tool folder | `C:\ProgramData\AILogAnalyst` |
| Windows document size limit | 64 KiB |

## Authoritative references

The following references are the public sources for this file:

- Amazon CloudWatch agent installation: https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Install-CloudWatch-Agent.html
- Amazon CloudWatch agent configuration file: https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-Configuration-File-Details.html
- AWS Systems Manager Run Command: https://docs.aws.amazon.com/systems-manager/latest/userguide/run-command.html
- This repository: [`README.md`](README.md), [`AGENTS.md`](AGENTS.md), [planning guide](cloudwatch-agent/linux-sap/planning-guide.md)

## Revision history

The following table lists the changes to this file:

| Date | Change |
|------|--------|
| 2026-11-25 | First draft. |
| 2026-12-14 | `CloudWatchAgentServerPolicy` includes `logs:PutRetentionPolicy`. The retention check now covers custom policies, SCPs and permissions boundaries. |
| 2026-12-21 | Intake asks for the SAP systems, Ingestion and AIOps accounts. The assembly order has a step for roles. |
| 2026-12-21 | Delivery to an Ingestion account uses the optional parameter `LogsTargetRoleArn`. |
| 2026-12-21 | The deployment order in `AGENTS.md` puts the analyst stack before the reader role. The agent creates the log groups. |
