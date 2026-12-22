<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# Data lake contract: what the MCP server relies on

This document lists the data lake rules the server's code relies on. It is for contributors and anyone extending the server.

Items marked *deployment requirement* go beyond the format specification.

**Source of truth:** `ai-log-analyst-data-lake-structure-reference.md` (SAP AI Log Analyst v5.8.5, record schema `1.0`).

**Rule:** the server can rely only on the **format** described there. The **contents** vary from one lake to another. Runs can have any time span, any frequency, any subset of log groups and any overlap. Objects can be added, replaced or deleted at any time. No rule in this document depends on what one particular lake contains.

## 1. Layout and identity

The following table lists the rules for layout and identity:

| # | Contract | Spec | Server must |
|---|---|---|---|
| L1 | Three record types per run (`manifests/`, `analysis/`, `compressed-logs/`) share the same file name and partition path | §1, §2 | Link records by path; never guess names |
| L2 | Partition `year/month/day` = UTC date of `log_time_range_end`, not the run date | §2.1, §7.1 | Find runs overlapping a window from `W_start` (inclusive) to `W_end` (exclusive) by each run's own time interval, in any partition. The code lists the whole workload prefix and tests every run interval. A partition filter that keeps only partitions inside the window drops runs |
| L3 | File names are unique; runs never overwrite each other | §2.1 | Use `run_timestamp` as the run ID |
| L4 | `run_timestamp` does not sort chronologically across months | §2.2, §7.3 | Order runs by `run_start_utc` (fall back to parsing `run_timestamp` if it is missing) |
| L5 | The tool never deletes data lake objects, except the test object that it writes at start-up; Amazon Simple Storage Service (Amazon S3) Lifecycle can delete. Objects can also be replaced in place (*deployment requirement*; not in the format specification) | §2.5 | Detect changes and deletions with Amazon S3 fingerprints (ETag, LastModified, Size from listings); never trust a cached copy whose fingerprint changed; ignore cached data for runs no longer listed |
| L6 | Manifest is written last | §2.4 | A run exists only after its manifest exists. A missing analysis or compressed-logs file is legitimate (check `has_*`) |
| L7 | Workload names: 1 to 64 characters of `A–Z a–z 0–9 - _` | §2.1 | Validate input; unknown name → `workload_not_found` listing valid names |
| L8 | Records carry `schema_version` (currently `1.0`) | §3.2 | Accept unknown fields. Report an unexpected `schema_version` with any answer that uses it |

## 2. Run scope

The following table lists the rules for run scope:

| # | Contract | Spec | Server must |
|---|---|---|---|
| S1 | A run analyzes `[log_time_range_start, log_time_range_end]` of any length (`lookback` or `override`) | §3.2 | Assume no span, frequency or alignment. Buckets inside a run are approximations unless the data carries its own timestamps |
| S2 | A run analyzes a list of `log_groups`; a name can repeat (different stream filters) | §3.2, §3.3 | Scope is per log group name: group by name, summing `log_lines` and `total_chars` |
| S3 | `log_lines: 0` means no logs, or no access. With `cross_account: true` and `account_id: "unknown"`, access failed | §3.2, §3.3, §7.7 | Coverage is per (log group, time). Report such groups as **gaps**, never as healthy |
| S4 | A run with no log lines means no data, not no issues | §4.3, §7.6 | Count as coverage gaps |
| S5 | `customer_guidance` scopes the analysis; `ignore_areas` hides non-critical issues | §3.2, §4.2 | Surface scoping with any answer built from that run |
| S6 | `footnotes` carry warnings that change meaning (split summary, skipped groups, large output) | §4.4 | Surface relevant footnotes with answers built from that run |

## 3. Combining runs

The following table lists the rules for combining runs:

| # | Contract | Spec | Server must |
|---|---|---|---|
| C1 | Runs over **different log groups** complement each other | §6.1.5, §7.4 | Use all of them. The latest never replaces the others |
| C2 | Runs over the **same log groups with overlapping windows** see the same underlying events | §6.1.5, §7.4 | Use all of them, but count each event once. Report every contributing run. Take an issue's current status from the most recent of these runs (by `run_start_utc`) |
| C3 | Issue status (new, recurring, resolved) only compares runs covering the same log groups | §6.2 | Never treat an issue as resolved because a run that did not cover its log group does not mention it |
| C4 | All overlapping reports are relevant (server design choice) | None | Return every overlapping analysis report, each with its scope and overlap flags |

## 4. Analysis records

The following table lists the rules for analysis records:

| # | Contract | Spec | Server must |
|---|---|---|---|
| A1 | `analysis_text` is XML-style tags in plain text, not guaranteed well-formed | §4.2 | Extract sections by locating tags. Tolerate missing or unclosed tags |
| A2 | Sections: `significant_observations`, `detailed_issues`, `follow_up_worklist`, `benign_entries`, then `footnotes` | §4.2 | Use these names only |
| A3 | Wording varies; severity words are CRITICAL, HIGH, MEDIUM, LOW, NOISE; counts are approximate | §4.2, §7.9 | Match severity words; never present report-derived counts as exact |
| A4 | Final severity comes from the analysis record | §5.2 | When severity is taken from compressed logs, label it as the early classification |
| A5 | Health statements are scoped to the logs analyzed; components with no log evidence are UNKNOWN; absence of errors is not proof of health. With `ignore_areas`, only CRITICAL issues in those areas appear, labeled `OUT OF SCOPE - CRITICAL` | §4.2 | Never turn missing evidence into "healthy". Keep the out-of-scope label |
| A6 | An analysis record is written even when no lines were found (short plain-text report) | §2.4, §4.3 | Recognize it as no data, not as a report without findings |

## 5. Compressed-logs records

The following table lists the rules for compressed-logs records:

| # | Contract | Spec | Server must |
|---|---|---|---|
| G1 | `compressed_logs_by_group` is keyed by log group name; groups with no lines or failed compression are absent. The whole file is not written when it would be 4.5 GB or more (`has_compressed_logs: false` although `log_lines > 0`) | §2.4, §5.1 | An absent group is a gap for that run, not an empty result. Report the reason: no lines, or no compressed output |
| G2 | Text grammar: header, sections (`CRITICAL / RARE EVENTS`, `ERRORS (aggregated)`, `WARNINGS`, `INFORMATIONAL / OBSERVATIONS`, `FILTERED NOISE (<n> lines)`), footer | §5.2 | Parse every entry form in the following rules; unknown lines must not corrupt neighboring entries |
| G3 | Rare event: `[<SEV> \| <category>] <explanation>`, raw lines, optional `(+ N more occurrences)` | §5.2 | Count = raw lines + N |
| G4 | Aggregated: `Template:`, `Occurrences: <count> \| Period: <first> to <last>`, `Param…`, `Sample Log Lines:` | §5.2 | Count = Occurrences. Time span = Period (can be empty) |
| G5 | Multi-line group: `[MULTI-LINE EVENT GROUP] …`, `Co-occurrences: <n>`, `Template sequence: -> T<id>: …`, `Range: <first> -> <last>`, sample | §5.2 | Count = Co-occurrences; time span = Range |
| G6 | Informational one-liner: `[INFO] <template> - <count> occurrences (<first> to <last>)` | §5.2 | Parse as an entry with count and span. Also accept the `[INFO \| <category>]` block form, accepted for robustness although the format specification does not list it |
| G7 | Noise: `- <count>x <template>` under `FILTERED NOISE` | §5.2 | Parse as NOISE entries with counts |
| G8 | Severity labels are an early classification, and labels outside the documented set occur | §5.2 | Accept any label; rank unknown labels neutrally |
| G9 | Files can be large (50 MB warning; not written at 4.5 GB or more) | §2.4, §4.4 | Budget work by size (manifest `total_chars` per group). Do not load unbounded files whole |

## 6. Known limits

The following limits apply:

- The same message can be a template in one run and preserved lines in another (the compressor decides per run). Across overlapping runs these are different keys, so they can both count. `compare_periods` matches them for new/gone; counts do not.
- A template without a Period in a run longer than an hour is spread evenly over the run. Hour-of-day results for it are estimates (flagged).
- Report-derived counts are mentions, not events.
