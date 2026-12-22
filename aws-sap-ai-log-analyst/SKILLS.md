<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst skill

> **Purpose.** Written for an **AI agent**. If you are reading it yourself, start with [`README.md`](README.md). Load this file so that the agent can reason about the SAP AI Log Analyst. It explains what the tool is and when it fits. It also explains how to turn a requirement into a correct, validated run.
>
> **Order of authority.** (1) The settings reference and the sample YAML files, `ai-log-analyst-full-config` sample and `ai-log-analyst-customer-defaults.yaml`. (2) The matching section of [`README.md`](README.md). (3) The public documentation linked at the end of this file. (4) This file. Where a higher source and this file disagree, the higher source wins.
>
> **If you cannot read a source,** say so in the hand-back and name what you were unable to check. Never build a command or a setting name from memory.
>
> **Version.** Program 5.8.5 (October 2026). Read `program_version` in `ai-log-analyst-v5-8-5.py` to confirm.

## How to use this skill

Match the request, then read the section that the table names.

| The user asks | Section | Read |
|---------------|---------|------|
| What is this, and how does it work | [What it is](#what-it-is) | Knowledge |
| Is this the right tool for us | [When to use it](#when-to-use-it) | Knowledge |
| Set it up for our log groups | [Intake](#intake), then [Hand back](#hand-back) | Generator |
| Which deployment option | [Choose the deployment option](#choose-the-deployment-option) | Generator |
| Make the report focus on one topic | [Extend an existing deployment](#extend-an-existing-deployment) | Generator |
| The run failed or the report is empty | [Troubleshoot](#troubleshoot) | Both |
| Upgrade to a new release | [Constraint checklist](#constraint-checklist), group 2 | Generator |

Five rules always apply:

1. **Ground the request first.** Find out which log groups, which accounts and which time window before you write a config.
2. **Check the fit before you recommend the tool.** Say when it is the wrong tool.
3. **Check each setting name against the sample YAML.** A misspelled key falls back to the code default. The code reads each key with `get_config(key, default)`.
4. **Read the source, then review your result against the same source.**
5. **The authoritative gate is a short real run.** There is no dry run and no offline check that replaces it.

## What it is

The SAP AI Log Analyst is one Python program with three prompt files and two YAML files. It queries Amazon CloudWatch Logs with CloudWatch Logs Insights, read only. It removes known-benign lines, and it can compress repeated lines into templates. An Amazon Bedrock model analyzes each UTC day, then a second call combines the days into one report. It writes a text report and an HTML dashboard. It can publish the report to Amazon Simple Notification Service (Amazon SNS) and write data lake records to Amazon S3.

It keeps no state between runs. Each run is a batch over one time window. The model output can be wrong, so the report is a lead for an operator, not a verdict.

## Constraints that bite

These constraints have the largest effect on the result:

| Constraint | Symptom | Fix |
|------------|---------|-----|
| Prompt files from another release | No error when no guidance is set. With guidance set, a WARNING and no focus. v5.8.5 prompts with v5.8.4 code stop with an error | Deploy the program and all three prompt files from one release |
| A run with skipped blocks exits with code 0 | A short report that misses hours | Search the run log for `Max retries hit for block` and run the window again |
| A blank key in the workload YAML wins | `topic_arn: ""` turns SNS off, a blank list turns guidance off. A blank `system_prompt` selects the built-in generic AWS operations prompt, not the SAP Basis prompt of the shipped defaults | Delete the key to inherit the default |
| A relative path such as `./` depends on the current folder | Prompt or defaults file not found under cron | Use absolute paths in cron |
| The cost cap is a character count | `COST CONTROL LIMIT EXCEEDED`, exit code 1 | Shorten the window, add ignore patterns, turn on compression, or raise the cap |
| Only a trailing `*` works in a log group name | An ERROR, and the entry is skipped | Use a prefix wildcard or a stream filter after a colon. To cover two trees, write `/sap/*,/sap-logserv/*` in one entry |

## When to use it

Use it for a daily or hourly review of text logs in CloudWatch Logs, such as SAP system logs, SAP HANA, Oracle and Linux `messages`. Do not use it for alerting, for real time detection or for a service that must answer in minutes. It does not replace monitoring. It does not run on AWS Lambda, because a run can exceed 15 minutes.

## Intake

Ask in the customer's words. Translate to settings yourself.

**Required.** The result is wrong on a guess. Ask, offer options, and proceed without an answer only if the user says so. Mark the part 🔴.

- Name the log groups, the accounts and the Regions (`cloudwatch_log_groups_to_process`, `assume_role_arn`).
- Name the log group prefix. The SAP AI Log Analyst toolkit writes `/sap/*`. The CloudWatch Ingestion connector writes `/sap-logserv/*`. The default `LogGroupNamePattern` is `/sap/*`. To read both, enter the comma-separated list `/sap/*,/sap-logserv/*` (up to three patterns, no spaces). The single pattern `/sap*` is an alternative that matches both prefixes. The reader role in each Ingestion account must allow the prefix that you read. To read both, allow both. See the README section Cross-account log groups.
- Name the UTC window and the schedule (`number_of_days_to_look_back`, `--starttime`, cron).
- Name the model or inference profile, and confirm that the account has model access (`bedrock_model_id`, `bedrock_region`).
- Choose the deployment option: Amazon EC2, AgentCore Runtime or your own host.

**Important.** A safe default exists. Ask once. Then use the default and mark the part 🟡.

- Which topics matter and which to ignore (`customer_focus_areas`, `customer_ignore_areas`). Default: none.
- Name the report recipients (`topic_arn`). Default: nobody, SNS is off. The stack instance role has no `sns:Publish`. Add it for the topic before you set `topic_arn`. Without it, the run prints an ERROR, exits with code 0 and sends no email.
- Name where outputs go (`output_locations`, `log_locations`). Default: `./`.

**Good to have.** A safe default exists. Do not press. Apply the default and mark the part 🟢.

- Compression (`use_algorithmic_log_compression`). Default `N` in code, `Y` in the shipped files.
- Retention (`output_file_retention_days`). Default `0`, keep everything.
- Data lake output (`data_lake_location`). Default: off.

## Choose the deployment option

Choose the option that fits the need:

| If the user needs | Use |
|-------------------|-----|
| A private test environment with no host to prepare | Option A, Amazon EC2 with AWS CloudFormation |
| Amazon Bedrock calls only from AgentCore, or no instance to manage | Option B, AgentCore Runtime. See `deployment/agentcore/README.md` |
| An existing Linux host or container platform | Option C, your own host. Python 3.10 or later |

## Assembly order

Build the configuration in this order:

| Step | Read first | Produces | Depends on |
|------|------------|----------|------------|
| 1 | README, Prerequisites | Model access and quota check | None |
| 2 | README, Select log groups | `cloudwatch_log_groups_to_process` | Step 1 |
| 3 | README, Cross-account log groups | Reader role ARNs, or `default_assume_role_arn_on_all_cw_log_groups` | Step 2 |
| 4 | README, Choose the model | `bedrock_model_id`, `bedrock_region` | Step 1 |
| 5 | README, Steer the analysis | Focus and ignore lists | Step 2 |
| 6 | README, Set outputs and retention | Locations and retention | None |
| 7 | README, Verify | A 2-hour test window | Steps 2 to 6 |

## Constraint checklist

Check each group of constraints before and after a run. The first group lists what the program accepts:

- [ ] The five required keys exist in the workload or the defaults file: `cloudwatch_log_groups_to_process`, `number_of_days_to_look_back`, `bedrock_model_id`, `default_aws_services_region`, `bedrock_region`.
- [ ] `number_of_days_to_look_back` is a whole number from 1 to 30.
- [ ] Each `assume_role_arn` is a full AWS Identity and Access Management (IAM) role ARN.
- [ ] Each S3 location allows a test write and delete, so the role holds `s3:DeleteObject`.

The second group checks that the configuration does what you meant:

- [ ] The program and the three prompt files come from the same release.
- [ ] A workload key that you wanted to inherit is deleted, not blank.
- [ ] A focus or ignore item is not in both lists. The program drops it from the ignore list with a WARNING.
- [ ] Ignore areas steer the model. Use `list_of_regex_patterns_to_ignore` to remove exact lines before the model sees them.
- [ ] The inference profile Regions are all allowed by service control policies.

The third group lists what to check after the run:

- [ ] Every start-up setting shows `[CONFIG]` or `[DEFAULT]` as expected.
- [ ] The `TOTAL LOG LINES FOUND PER LOG GROUP` table lists every group with a plausible count.
- [ ] The run log has no `Max retries hit for block` line.
- [ ] The report and the dashboard exist in `output_locations`.

## Validate

Running the analyst bills Amazon Bedrock tokens and scans log data. The user runs it. Give this command and ask for the output if it fails:

```bash
S=$(date -u -d '-3 hour' +%Y-%m-%dT%H:00:00); E=$(date -u -d '-1 hour' +%Y-%m-%dT%H:00:00)
.venv/bin/python ai-log-analyst-v5-8-5.py --starttime "$S" --endtime "$E" my-workload.yaml
```

Review the start-up settings, the log line table, the `Total runtime` line and the exit code. Offline checks do not replace this run. The agent can read and edit YAML files, and it can run `aws logs describe-log-groups` when the user has set up a profile.

## Hand back

Deliver all five items:

1. **The result**: the workload YAML, the command or the diff, with the checks that ran.
2. **The deployment option and why.**
3. **The residual manual steps**: Amazon Bedrock model access and the one-time use case form. Add the reader roles in each Ingestion account, the SNS email subscription and the cron entry.
4. **The flag report**: every default or assumption, with the part it affects, marked 🔴, 🟡 or 🟢.
5. **What cannot be observed here**, such as log content, quotas and service control policies.

To report a wrong result, the user files an issue with the prompt, the output and the expected result.

## Troubleshoot

Work through the causes in this order. The user runs every command and pastes the result. The README section Troubleshoot holds the full table.

| Symptom | Ask for | Likely cause, most likely first |
|---------|---------|---------------------------------|
| Exit code 1, no report | The last 50 lines of `log/ai-log-analyst-stderr.log` | A missing key, a missing prompt file, a failed storage check, the cost cap |
| `0 log lines found` | The log group name and the Region | A wrong name or Region, an empty window |
| `AccessDeniedException` on `StartQuery` | The role ARN and the log group ARN | The log group does not match `LogGroupNamePattern` or the reader role policy |
| `AccessDeniedException` on `InvokeModel` | The model ID and `bedrock_region` | The use case form, a service control policy, a Region of the profile |
| Throttling lines | `cw_parallel_queries`, `bedrock_parallel_calls` | Quota reached. Lower the parallel settings or spread the schedules |
| Focus topic not in the report | The WARNING lines | Prompt files older than the program |

Report the finding in the customer's terms, name the section, and propose the fix as a minimal diff.

## Extend an existing deployment

To extend a deployment, do these steps:

1. Read the existing workload YAML and the defaults file. Follow their names and quoting.
2. Run only the intake questions that the change needs.
3. Check the interaction with what exists. A list in the workload file replaces the whole default list.
4. Hand back a minimal diff, the affected sections and the flag report.

If the analyst cannot do what the user asks, say so. It does not alert, does not change systems and does not analyze live streams.

## Worked example

> *"Look at the print and spool problems on our production SAP application servers every morning. Ignore batch job noise."*

**Translate.** Log groups under `/sap/s4h/`. Focus area: printer and spool queue problems. Ignore area: batch jobs. Daily at 06:00.

**Intake.** The user names the log group prefix and the Region. The model is not named, so the default `us.anthropic.claude-sonnet-4-6` applies, marked 🟡. SNS is off, marked 🟢.

**Assemble.** Set `cloudwatch_log_groups_to_process` to `/sap/s4h/*`, `customer_focus_areas` to `"Printer and spool queue problems (SP01, SPAD, spool work processes)"`, and `customer_ignore_areas` to `"Batch jobs"`. Use `number_of_days_to_look_back: 1`.

**Constraint check.** The prompt files match the program. The focus item is not in the ignore list. The Regions of the profile are allowed.

**Hand back.** The YAML, the 2-hour test command, the cron line without `sudo`, and the manual steps: model access and the use case form.

## Quick-reference facts

The following table lists the key facts:

| Fact | Value |
|------|-------|
| Program | `ai-log-analyst-v5-8-5.py`, `program_version` 5.8.5 (October 2026) |
| Prompt files | `ai-log-analyst-llm-prompt1-process-one-daily-log-chunk.txt`, `...prompt2-process-multiple-log-summaries-into-one-final-summary.txt`, `...prompt3-create-html-dashboard-from-summary-report.txt` |
| Default model | `us.anthropic.claude-sonnet-4-6` |
| Look-back | 1 to 30 whole UTC days |
| `cw_parallel_queries` | 8 |
| `bedrock_parallel_calls` | 5 |
| Cost cap | 100000000 characters for each run |
| Guidance lists | Up to 20 items of up to 200 characters |
| Exit codes | 0 completed, 1 stopped, 2 invalid arguments |
| Run time on AgentCore | About 10 to 50 minutes |
| Data lake record schema | `1.0` |
| Python | 3.10 or later |

## Authoritative references

For more information, see the following resources:

- [Simplified model access in Amazon Bedrock](https://aws.amazon.com/blogs/security/simplified-amazon-bedrock-model-access/)
- [Quotas for the bedrock-runtime endpoint](https://docs.aws.amazon.com/bedrock/latest/userguide/quotas-runtime.html)
- [Inference profile prerequisites](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html)
- This repository: [`README.md`](README.md), [`AGENTS.md`](AGENTS.md), [`ai-log-analyst-data-lake-structure-reference.md`](ai-log-analyst-data-lake-structure-reference.md)

## Revision history

The following table lists the changes to this file:

| Date | Change |
|------|--------|
| 2026-11-25 | First version. |
