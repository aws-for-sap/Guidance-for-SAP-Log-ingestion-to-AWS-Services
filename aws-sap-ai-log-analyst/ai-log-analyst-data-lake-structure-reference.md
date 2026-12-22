<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst data lake structure reference

**Applies to:** SAP AI Log Analyst v5.8.5
**Record schema version:** `1.0`

This document describes the structure and contents of the Amazon S3 data lake. SAP AI Log Analyst writes the data lake when its data lake output is enabled. Use it to understand what is stored in each folder and file. With this knowledge, you or an AI assistant can find runs, read analysis results and answer questions about your workloads. AI assistants include AWS Quick and Claude Code. You do not need to run the tool again.

> **Tip for AI assistants:** Give the assistant this document and the S3 location of your data lake. Sections 2 to 5 describe the folders and every field. Section 6 describes recommended ways to query the data. Section 7 lists common pitfalls.

---

## Contents

This document has the following sections:

1. [Overview](#1-overview)
2. [Folder layout and file naming](#2-folder-layout-and-file-naming)
3. [Manifest records](#3-manifest-records)
4. [Analysis records](#4-analysis-records)
5. [Compressed-logs records](#5-compressed-logs-records)
6. [Querying the data lake with an AI assistant](#6-querying-the-data-lake-with-an-ai-assistant)
7. [Pitfalls checklist](#7-pitfalls-checklist)
8. [Appendix A: Querying with Amazon Athena](#appendix-a-querying-with-amazon-athena)
9. [Appendix B: Enabling data lake output](#appendix-b-enabling-data-lake-output)

---

## 1. Overview

Each run of SAP AI Log Analyst analyzes logs for one **workload** (one YAML configuration file = one workload). When data lake output is enabled, a run writes up to three JSON files to S3, one in each of these folders:

| Folder | Contents | Typical size | Use it for |
|---|---|---|---|
| `manifests/` | Run metadata: time window analyzed, log groups, line counts, which other files exist | A few KB | Finding and filtering runs |
| `analysis/` | The final AI-generated analysis report (issues, severities, action list) | Tens of KB | Findings, trends, summaries |
| `compressed-logs/` | Compressed log templates per log group that the AI analyzed | MBs | Drill-down and evidence |

All files from the same run have the **same file name** and the **same partition path**, so you can move between them directly. Multiple workloads can share one bucket; each workload has its own `workload=` folder.

---

## 2. Folder layout and file naming

The following layout shows the folders and files that a run writes:

```text
s3://<bucket>/<prefix>/
├── manifests/
│   └── workload=<WORKLOAD_NAME>/
│       └── year=YYYY/
│           └── month=MM/
│               └── day=DD/
│                   └── run_<run_timestamp>.json
├── analysis/
│   └── workload=<WORKLOAD_NAME>/year=YYYY/month=MM/day=DD/run_<run_timestamp>.json
└── compressed-logs/
    └── workload=<WORKLOAD_NAME>/year=YYYY/month=MM/day=DD/run_<run_timestamp>.json
```

### 2.1 Path elements

The following table describes the path elements:

| Element | Description |
|---|---|
| `<bucket>/<prefix>` | The data lake location set in the workload configuration. The prefix can be empty (bucket root). |
| `workload=<WORKLOAD_NAME>` | The workload name. 1 to 64 characters: `A-Z`, `a-z`, `0-9`, `-`, `_`. Case is preserved. |
| `year=YYYY/month=MM/day=DD` | The date of the **end of the log time window analyzed** (`log_time_range_end`), in UTC. **This is not the date the run executed.** Month and day are always two digits (`month=08`, `day=05`). |
| `run_<run_timestamp>.json` | One file per run. File names are unique, so multiple runs on the same day never overwrite each other. |

### 2.2 `run_timestamp` format

The `run_timestamp` has the following format and use:

- Format: `YYYYMONDD-HHMMSS-ffffff`: UTC run start time, three-letter upper-case month and six-digit microseconds.
- Example: `2026AUG15-143022-418903` → file `run_2026AUG15-143022-418903.json`.
- It is the key that links the manifest, analysis, and compressed-logs files for a run. It also matches the name of the tool's report files (for example `ai_log_analyst_final_analysis_RUN_2026AUG15-143022-418903.txt`).
- Because the month is text, `run_timestamp` does **not** sort chronologically across months. Sort runs by `run_start_utc` instead.

### 2.3 Example

A run executed on August 15, 2026 that analyzes the previous 3 days of logs (August 12 to 14) writes:

```
s3://amzn-s3-demo-bucket/ai-log-analyst/manifests/workload=SAP-PRD-Production/year=2026/month=08/day=14/run_2026AUG15-143022-418903.json
s3://amzn-s3-demo-bucket/ai-log-analyst/analysis/workload=SAP-PRD-Production/year=2026/month=08/day=14/run_2026AUG15-143022-418903.json
s3://amzn-s3-demo-bucket/ai-log-analyst/compressed-logs/workload=SAP-PRD-Production/year=2026/month=08/day=14/run_2026AUG15-143022-418903.json
```

The files are in the `day=14` folder because the analyzed logs end on August 14.

### 2.4 Which files exist for a run

The following table shows when each file exists:

| File | Written when |
|---|---|
| Manifest | Always, whenever data lake output is enabled. It is written after the other two files. |
| Analysis | Analysis output is enabled. Written even when no log lines were found (the record then contains a "no logs found" report). |
| Compressed logs | Compressed-logs output is enabled **and** algorithmic log compression is enabled **and** at least one log group produced compressed output. Not written when the result would be 4.5 GB or larger. |

Before reading an analysis or compressed-logs file, check `has_analysis_text` or `has_compressed_logs` in the manifest. Each is `true` only if that file was successfully written for the run.

### 2.5 Retention

SAP AI Log Analyst never deletes data lake objects. It deletes only the test object that it writes at start-up. Retention is managed with S3 Lifecycle rules. Each file can carry S3 object tags from the workload configuration (for example `retention=90d`), which Lifecycle rules can use as filters.

---

## 3. Manifest records

Path: `manifests/workload=<name>/year=YYYY/month=MM/day=DD/run_<run_timestamp>.json`

The manifest is small. Use it to find runs and decide which ones to open, without reading the larger files.

### 3.1 Example

The following example shows a manifest record:

```json
{
  "schema_version": "1.0",
  "log_time_range_start": "2026-08-12T00:00:00Z",
  "log_time_range_end": "2026-08-14T23:59:59Z",
  "log_time_range_mode": "lookback",
  "workload_name": "SAP-PRD-Production",
  "log_groups": [
    {
      "name": "/sap/prd/hana",
      "account_id": "111122223333",
      "region": "us-east-1",
      "log_lines": 45230,
      "total_chars": 12340000,
      "cross_account": true
    },
    {
      "name": "/sap/prd/basis",
      "account_id": "444455556666",
      "region": "us-west-2",
      "log_lines": 12100,
      "total_chars": 3200000,
      "cross_account": false
    }
  ],
  "has_compressed_logs": true,
  "has_analysis_text": true,
  "model_id": "us.anthropic.claude-sonnet-4-6",
  "bedrock_region": "us-west-2",
  "algorithmic_compression_used": true,
  "total_llm_input_chars": 8500000,
  "run_timestamp": "2026AUG15-143022-418903",
  "run_start_utc": "2026-08-15T14:30:22Z",
  "run_end_utc": "2026-08-15T14:35:47Z",
  "run_duration_seconds": 325.4,
  "program_version": "5.8.5 (October 2026)",
  "config_file_name": "sap-prd-prod.yaml",
  "config_file_path": "s3://amzn-s3-demo-bucket/configs/sap-prd-prod.yaml",
  "metadata": {
    "environment": "production",
    "team": "basis-ops"
  },
  "customer_guidance": {
    "focus_areas": ["HANA system replication"],
    "ignore_areas": ["Printer and spool messages"]
  },
  "lookback_days": 3
}
```

### 3.2 Field reference

The following table describes the fields of a manifest record:

| Field | Type | Description |
|---|---|---|
| `schema_version` | string | Record schema version. Currently `"1.0"`. |
| `log_time_range_start` | string (ISO-8601 UTC) | Start of the log time window analyzed. |
| `log_time_range_end` | string (ISO-8601 UTC) | End of the log time window analyzed. Its date is the partition date. |
| `log_time_range_mode` | string | `"lookback"` (rolling number of days) or `"override"` (explicit start/end times given on the command line). |
| `lookback_days` | integer | Number of days analyzed. **Present only in lookback mode.** |
| `workload_name` | string | Workload name; matches the `workload=` folder. |
| `log_groups` | array | One entry per log group entry in the configuration, in configuration order. |
| `log_groups[].name` | string | CloudWatch Logs log group name. |
| `log_groups[].account_id` | string | AWS account ID of the log group, or `"unknown"` if the analyst cannot determine it (for example, when it cannot assume the cross-account role). |
| `log_groups[].region` | string | AWS Region of the log group. |
| `log_groups[].log_lines` | integer | Number of log lines retrieved. `0` means no logs in the window or the log group was not accessible. |
| `log_groups[].total_chars` | integer | Number of characters retrieved. |
| `log_groups[].cross_account` | boolean | `true` if a cross-account AWS Identity and Access Management (IAM) role is configured for this log group. |
| `has_compressed_logs` | boolean | A compressed-logs file exists for this run. |
| `has_analysis_text` | boolean | An analysis file exists for this run. |
| `model_id` | string | Amazon Bedrock model ID used for analysis. |
| `bedrock_region` | string | AWS Region used for Amazon Bedrock. |
| `algorithmic_compression_used` | boolean | Algorithmic log compression was enabled. |
| `total_llm_input_chars` | integer | Total characters sent to the model. Useful as a cost indicator. `0` when no logs were found. |
| `run_timestamp` | string | Run identifier (see 2.2). |
| `run_start_utc` | string (ISO-8601 UTC) | When the run started. |
| `run_end_utc` | string (ISO-8601 UTC) | When the run finished analysis and began writing data lake records. |
| `run_duration_seconds` | number | Run duration in seconds. |
| `program_version` | string | SAP AI Log Analyst version. |
| `config_file_name` | string | File name of the workload configuration. |
| `config_file_path` | string | Configuration path as provided when the tool was run (local path or S3 URI). |
| `metadata` | object (string → string) | Custom key/value pairs from the workload configuration (for example environment, team, cost center). `{}` if none. |
| `customer_guidance` | object | Analysis scoping from the workload configuration. `focus_areas` and `ignore_areas` are lists of strings; both are empty lists when not configured. |

### 3.3 Notes

Note the following about manifests:

- A log group that appears in the configuration more than once (for example, with different log stream filters) can appear more than once in `log_groups`. Group by `name` to get one row per log group.
- `log_lines: 0` together with `cross_account: true` and `account_id: "unknown"` indicates that the analyst failed to assume the cross-account role. The analysis record's `footnotes` field then contains a message stating that the log group was skipped.

---

## 4. Analysis records

Path: `analysis/workload=<name>/year=YYYY/month=MM/day=DD/run_<run_timestamp>.json`

This record contains the AI-generated findings for the run. Use it for questions about issues, severity, trends, and recommended actions.

### 4.1 Example

The following example shows an analysis record:

```json
{
  "schema_version": "1.0",
  "log_time_range_start": "2026-08-12T00:00:00Z",
  "log_time_range_end": "2026-08-14T23:59:59Z",
  "workload_name": "SAP-PRD-Production",
  "analysis_text": "<analysis>\n<significant_observations>\n...\n</significant_observations>\n...\n</analysis>\n<footnotes>\n...\n</footnotes>",
  "footnotes": "Customer guidance applied - Focus areas: HANA system replication.\n",
  "run_timestamp": "2026AUG15-143022-418903"
}
```

| Field | Type | Description |
|---|---|---|
| `analysis_text` | string | The full analysis report. Structure described in 4.2. |
| `footnotes` | string | Notes and warnings recorded during the run, separated by newlines. `""` if none. |
| `schema_version`, `log_time_range_start`, `log_time_range_end`, `workload_name`, `run_timestamp` | | Same as in the manifest. |

### 4.2 Structure of `analysis_text`

The report is **plain text organized by XML-style tags**. It is not Markdown, and it is not guaranteed to be well-formed XML. Extract sections by locating the opening and closing tags in the text. Do not use an XML parser.

```
<analysis>
<significant_observations>
  (AI-generated report warning banner)
  - Patterns, trends, timeline, and observations across the analyzed period
</significant_observations>

<detailed_issues>
  One entry per issue, including:
   - Severity: CRITICAL | HIGH | MEDIUM | LOW | NOISE
   - Date range and how often it occurred
   - Description and realistic impact (actual vs. theoretical)
   - Confidence that action is needed: HIGH | MODERATE | LOW
   - Likely root causes
   - Recommended timeframe: now | today | this week | next maintenance window | ignore
</detailed_issues>

<follow_up_worklist>
  One item for each CRITICAL, HIGH, or MEDIUM issue:
   - Summary, error messages, affected programs, timestamps,
     verbatim sample log lines, and action steps
</follow_up_worklist>

<benign_entries>
  Items that look alarming but are normal or self-resolving,
  with an explanation of why no action is needed
</benign_entries>
</analysis>

<footnotes>
CloudWatch Log groups included in this analysis:
              - /sap/prd/hana
              - /sap/prd/basis  [stream filter: <pattern>]
(same notes as the footnotes field)
</footnotes>
```

Interpreting the report:

- **Severity scale:** The report uses five severities. CRITICAL is an active or imminent outage, data loss or security breach. HIGH is user impact or a likely outage soon. MEDIUM needs investigation during business hours. LOW is minor and can wait for maintenance. NOISE is normal behavior that looks like a problem.
- **Health statements are scoped to the logs analyzed.** Components with no log evidence are reported as UNKNOWN. The absence of errors is not treated as proof of health.
- **Wording varies between runs.** The report is written by a language model, so exact formatting of each issue can differ. When counting issues by severity, match the severity words rather than relying on a fixed layout, and treat counts as approximate.
- **Scoping:** If `customer_guidance.ignore_areas` is set, issues in those areas are left out except CRITICAL issues, which are labeled `OUT OF SCOPE - CRITICAL`.

### 4.3 Runs with no log lines

When no log lines were found, `analysis_text` contains a short plain-text report instead of the `<analysis>` structure:

```
AI Log Analyst Report
==================================================
No log lines were found for the current run.

Log groups queried:
  - /sap/prd/hana

Config file: sap-prd-prod.yaml
Lookback: 3 day(s) from today

Run timestamp: 2026AUG15-143022-418903
```

Identify these runs by the text `No log lines were found`, or by a manifest whose `log_groups[].log_lines` values sum to `0`. Treat them as **no data available** for that period, not as **no issues found**.

### 4.4 Common `footnotes` messages

The following table lists the common messages:

| Message begins with | Meaning |
|---|---|
| `Customer guidance applied - Focus areas: …` | The analysis was scoped by configured focus and/or ignore areas. |
| `Cross-account access failed for log group '…'. Skipped.` | The named log group was not analyzed. |
| `WARNING: Final summary had to be split due to model input limits…` | The report can have less correlation across the full period. |
| `WARNING: Compressed logs JSON is … MB (>= 50 MB threshold)…` | The compressed-logs output for the run was large. |
| `Direct email send error…` / `Unexpected email error…` | Email delivery of the report failed. The report content is unaffected. |

---

## 5. Compressed-logs records

Path: `compressed-logs/workload=<name>/year=YYYY/month=MM/day=DD/run_<run_timestamp>.json`

These records hold the compressed form of the raw logs that the model analyzed. Use them to look up evidence behind a finding, not for high-level summaries.

### 5.1 Example

The following example shows a compressed-logs record:

```json
{
  "schema_version": "1.0",
  "log_time_range_start": "2026-08-12T00:00:00Z",
  "log_time_range_end": "2026-08-14T23:59:59Z",
  "workload_name": "SAP-PRD-Production",
  "compressed_logs_by_group": {
    "/sap/prd/hana": "\n=== COMPRESSED LOG TEMPLATES FOR LOG GROUP: /sap/prd/hana ===\n...",
    "/sap/prd/basis": "\n=== COMPRESSED LOG TEMPLATES FOR LOG GROUP: /sap/prd/basis ===\n..."
  },
  "run_timestamp": "2026AUG15-143022-418903"
}
```

`compressed_logs_by_group` is an object keyed by log group name. Each value is the compressed text for that log group. Log groups with no log lines, or whose compression did not complete, are not included.

### 5.2 Structure of each value

Log lines are grouped into **templates** using the Drain3 log template mining library. Variable parts of a line are replaced with `<*>`. Empty sections are left out.

```
=== COMPRESSED LOG TEMPLATES FOR LOG GROUP: <name> ===
=== ORIGINAL RAW LOGS WERE COMPRESSED WITH PYTHON DRAIN3. ===
==================================================

--- CRITICAL / RARE EVENTS (full lines preserved) ---
[<SEVERITY> | <category>] <explanation>
  <raw log line>
  (+ N more occurrences)

--- ERRORS (aggregated) ---
[<SEVERITY> | <category>] <explanation>
  Template: <template text with <*> placeholders>
  Occurrences: <count> | Period: <first seen> to <last seen>
  Param<n>: <unique count> unique - Top: value(count), ...
  Param<n>: constant = <value>
  Sample Log Lines:
    <raw log line>

[MULTI-LINE EVENT GROUP] <explanation -> explanation>
  Co-occurrences: <count>
  Template sequence:
    -> T<id>: <template>
  Range: <first seen> -> <last seen>
  Sample (one complete event):
    <raw log line>

--- WARNINGS ---
  (same entry format as ERRORS)

--- INFORMATIONAL / OBSERVATIONS ---
[INFO] <template> - <count> occurrences (<first seen> to <last seen>)

--- FILTERED NOISE (<count> lines) ---
  - <count>x <template>

==================================================
=== END COMPRESSED LOG TEMPLATES FOR THE LOG GROUP ===
```

The severity labels in this file come from an early classification step. They can differ from the severities in the final analysis report. When reporting severity, use the analysis record.

---

## 6. Querying the data lake with an AI assistant

AI assistants such as AWS Quick or Claude Code can answer questions by reading the JSON files directly from S3 (or from a local copy). This approach needs no table setup.

### 6.1 Recommended approach

Use the following steps to read the data lake:

1. **Start with manifests.** List `manifests/workload=<name>/` for the date folders you need. Manifests are small and tell you which runs exist, what each one covered, and whether analysis and compressed-logs files are available.
2. **Select runs by time window.** A run is relevant to a window `[W_start, W_end]` when:
   ```
   log_time_range_start <  W_end
   AND log_time_range_end >= W_start
   ```
   Only date folders on or after `W_start` can contain matching runs. ISO-8601 UTC strings compare correctly as text.
3. **Open the matching analysis file** (same path, with `analysis/` in place of `manifests/`) when `has_analysis_text` is `true`.
4. **Open compressed logs only when needed** for evidence such as exact error lines, counts, or first and last occurrence times.
5. **Combine runs carefully. Do not rely on only the latest run.** A workload can have several runs with the same or overlapping time windows. This happens for two different reasons, so compare each run's `log_groups[].name` list before combining:
   - **Different log groups** (for example, one run for operating system and database logs, another for SAP application logs): the runs complement each other. Use **all** of them; the most recent run does not replace the others.
   - **Same log groups, overlapping windows** (for example, daily runs with a multi-day lookback): the same issue can appear in several runs. Group similar issues, and use the most recent of *these* runs for that issue's current status.

### 6.2 Where to find common answers

The following table shows where to find common answers:

| Task | Where to look |
|---|---|
| Find the runs that exist for a workload and period | Manifests: `log_time_range_start`, `log_time_range_end`, `run_start_utc` |
| Check that logs were collected for every log group | Manifest `log_groups[].log_lines`, `account_id`; analysis `footnotes` |
| Find the issues and their severity | Analysis `<detailed_issues>` |
| Find the next actions | Analysis `<follow_up_worklist>` |
| Find the false alarms | Analysis `<benign_entries>` |
| Find out whether an issue is new, recurring or resolved | Compare `<detailed_issues>` across runs **that cover the same log groups**, in time order. An issue missing from a run that does not cover its log group is not resolved. |
| Find the exact log lines that support a finding | Compressed logs for that log group |
| See how log volume changed over time | Manifest `log_groups[].log_lines` across runs |
| Check whether the analysis was intentionally scoped | Manifest `customer_guidance`; analysis `footnotes` |
| Find the environment or team that owns the workload | Manifest `metadata` |
| Find the model and the amount of input that it processed | Manifest `model_id`, `total_llm_input_chars` |

### 6.3 Example questions

You can ask an AI assistant questions such as these:

- "List all runs for workload `SAP-PRD-Production` in October 2026 and show any runs with no log lines."
- "Summarize all HIGH and CRITICAL issues for `SAP-PRD-Production` in the last 7 days, with first-seen and last-seen dates."
- "Identify the issues that appeared in every run this week and the issues that stopped appearing."
- "Show the sample log lines behind the HANA replication issue in the most recent run that includes the HANA log groups."
- "Compare issue counts by severity between workloads `SAP-PRD-Production` and `SAP-PRD-DR` for September 2026."
- "List the log groups that had zero log lines in any run this month."

### 6.4 Guidance to include in your prompts

Include the following guidance in your prompts:

- Point the assistant to this document and to `s3://<bucket>/<prefix>/`.
- Ask it to read manifests first and to open analysis or compressed-logs files only for selected runs.
- Ask it to include every run that covers the period, and not the latest run only. Ask it to combine runs that cover different log groups.
- Ask it to report runs with no log lines as gaps in coverage, not as healthy periods.
- Ask it to note any `customer_guidance` scoping and any `footnotes` warnings that affect the answer.
- Remind it that findings are AI-generated and that you must verify them before you take action.

### 6.5 Permissions needed to read the data lake

The identity used by the assistant or by your tools needs read access to the data lake, for example:

```json
{
  "Effect": "Allow",
  "Action": ["s3:ListBucket", "s3:GetObject"],
  "Resource": [
    "arn:aws:s3:::amzn-s3-demo-bucket",
    "arn:aws:s3:::amzn-s3-demo-bucket/ai-log-analyst/*"
  ]
}
```

If the bucket uses SSE-KMS encryption, `kms:Decrypt` on the key is also required.

---

## 7. Pitfalls checklist

Check the following points before you read the data lake:

1. Date folders are based on the **end of the analyzed log window**, not the run date.
2. Read `run_timestamp` from the manifest or file name. Do not type it by hand. It includes microseconds.
3. Sort runs by `run_start_utc`, not by `run_timestamp`.
4. A workload can have multiple runs with the same or overlapping time windows. Combine runs that cover different log groups; remove duplicate issues only across runs that cover the same log groups.
5. `lookback_days` is present only when `log_time_range_mode` is `"lookback"`.
6. A run with zero log lines means **no data**, not **no issues**.
7. `cross_account: true` with `account_id: "unknown"` means that the log group was not accessible.
8. A non-empty `customer_guidance` means the analysis was intentionally scoped.
9. Severity labels are AI-assessed and wording varies, so treat counts as approximate.
10. Files are pretty-printed JSON, with each record spread over multiple lines. This matters for some query engines (see Appendix A).

---

## Appendix A: Querying with Amazon Athena

You can also query the data lake with SQL in Amazon Athena.

### A.1 JSON format

Each file contains one JSON record, **pretty-printed over multiple lines**. Athena's standard JSON SerDes expect each record on a single line ([Best practices for reading JSON data](https://docs.aws.amazon.com/athena/latest/ug/parsing-json-data.html)). For multi-line JSON, use the Amazon Ion Hive SerDe ([Resolve JSON errors in Amazon Athena](https://repost.aws/knowledge-center/error-json-athena)). Test the following table definitions in your account before relying on them.

### A.2 Table definitions

Replace `amzn-s3-demo-bucket/ai-log-analyst/` with your bucket and prefix. Partition columns are `STRING` because folder values are zero-padded (for example `month='08'`).

```sql
CREATE EXTERNAL TABLE ai_log_analyst_manifests (
  schema_version STRING,
  log_time_range_start STRING,
  log_time_range_end STRING,
  log_time_range_mode STRING,
  lookback_days INT,
  workload_name STRING,
  log_groups ARRAY<STRUCT<
    name:STRING, account_id:STRING, region:STRING,
    log_lines:BIGINT, total_chars:BIGINT, cross_account:BOOLEAN>>,
  has_compressed_logs BOOLEAN,
  has_analysis_text BOOLEAN,
  model_id STRING,
  bedrock_region STRING,
  algorithmic_compression_used BOOLEAN,
  total_llm_input_chars BIGINT,
  run_timestamp STRING,
  run_start_utc STRING,
  run_end_utc STRING,
  run_duration_seconds DOUBLE,
  program_version STRING,
  config_file_name STRING,
  config_file_path STRING,
  metadata MAP<STRING,STRING>,
  customer_guidance STRUCT<focus_areas:ARRAY<STRING>, ignore_areas:ARRAY<STRING>>
)
PARTITIONED BY (workload STRING, year STRING, month STRING, day STRING)
ROW FORMAT SERDE 'com.amazon.ionhiveserde.IonHiveSerDe'
STORED AS ION
LOCATION 's3://amzn-s3-demo-bucket/ai-log-analyst/manifests/';

CREATE EXTERNAL TABLE ai_log_analyst_analysis (
  schema_version STRING,
  log_time_range_start STRING,
  log_time_range_end STRING,
  workload_name STRING,
  analysis_text STRING,
  footnotes STRING,
  run_timestamp STRING
)
PARTITIONED BY (workload STRING, year STRING, month STRING, day STRING)
ROW FORMAT SERDE 'com.amazon.ionhiveserde.IonHiveSerDe'
STORED AS ION
LOCATION 's3://amzn-s3-demo-bucket/ai-log-analyst/analysis/';

CREATE EXTERNAL TABLE ai_log_analyst_compressed_logs (
  schema_version STRING,
  log_time_range_start STRING,
  log_time_range_end STRING,
  workload_name STRING,
  compressed_logs_by_group MAP<STRING,STRING>,
  run_timestamp STRING
)
PARTITIONED BY (workload STRING, year STRING, month STRING, day STRING)
ROW FORMAT SERDE 'com.amazon.ionhiveserde.IonHiveSerDe'
STORED AS ION
LOCATION 's3://amzn-s3-demo-bucket/ai-log-analyst/compressed-logs/';
```

Load partitions after new runs with `MSCK REPAIR TABLE <table_name>;`, or use an AWS Glue crawler or partition projection.

### A.3 Example queries

Runs that overlap October 5 to 10, 2026:

```sql
SELECT run_timestamp, log_time_range_start, log_time_range_end,
       has_analysis_text, has_compressed_logs
FROM ai_log_analyst_manifests
WHERE workload = 'SAP-PRD-Production'
  AND year = '2026' AND month = '10' AND day >= '05'
  AND log_time_range_start <  '2026-10-11T00:00:00Z'
  AND log_time_range_end   >= '2026-10-05T00:00:00Z'
ORDER BY run_start_utc;
```

Log volume per log group per run:

```sql
SELECT run_start_utc, lg.name AS log_group, lg.log_lines, lg.account_id
FROM ai_log_analyst_manifests
CROSS JOIN UNNEST(log_groups) AS t(lg)
WHERE workload = 'SAP-PRD-Production' AND year = '2026' AND month = '10'
ORDER BY run_start_utc, lg.name;
```

Runs with warnings:

```sql
SELECT run_timestamp, footnotes
FROM ai_log_analyst_analysis
WHERE workload = 'SAP-PRD-Production' AND year = '2026' AND month = '10'
  AND footnotes <> '';
```

---

## Appendix B: Enabling data lake output

Data lake output is controlled by these keys in the workload YAML configuration:

```yaml
data_lake_output_compressed_logs: "Y"   # requires use_algorithmic_log_compression: "Y"
data_lake_output_analysis_text: "Y"

data_lake_location:
  path: "s3://amzn-s3-demo-bucket/ai-log-analyst/"
  region: "us-east-1"                   # optional

data_lake_workload_name: "SAP-PRD-Production"

data_lake_metadata:                     # optional; copied into every manifest
  environment: "production"
  team: "basis-ops"

data_lake_object_tags:                  # optional; max 10, values must be strings
  retention: "90d"
```

Output is written when at least one of the two output keys is `"Y"` and both `data_lake_location` and `data_lake_workload_name` are set.
