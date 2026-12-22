<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst MCP server v1.0.0 technical reference

**Audience:** developers who extend or integrate the server, and coding agents that change its code or call its tools.

This reference covers the internals: architecture, the core mechanisms, every tool's parameters and output fields, errors, the design rules contributors must keep, and known limits. For installing, configuring, running and using the server, see the repository [README](README.md).

**Related documents:**
- [README](README.md): deployment, settings, tools, agent usage, permissions, security, troubleshooting
- `ai-log-analyst-data-lake-structure-reference.md`: the data lake format (the only source of truth the server relies on). It is a copy of the document in [the `aws-sap-ai-log-analyst` folder](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst); keep it in sync with the SAP AI Log Analyst version you run.
- `data-lake-contract.md`: the format rules the server depends on, contract IDs (L1, S3, C2, ...) and known limits

---

## 1. Purpose

SAP AI Log Analyst analyzes Amazon CloudWatch log groups on a schedule. Each run writes three JSON records to an Amazon Simple Storage Service (Amazon S3) data lake. The records are a manifest, an analysis report written by a large language model (LLM), and compressed logs (templates, counts and preserved raw lines). The lake exists so that people and AI agents can find issues quickly without re-reading raw logs.

This server is a **read-only Model Context Protocol (MCP) server** over that lake. It lets an AI assistant (AWS Quick, Kiro, Claude Desktop, Amazon Q Developer or any MCP client) answer questions such as:

- "What security issues did PRD, QAS and DEV have in the last two weeks?"
- "Walk me through the restart on November 4."
- "Did the patch on Tuesday introduce any new errors?"
- "Is there an error at the same time every day?"
- "Which systems have gaps in log coverage this month?"

### 1.1 Design goals

The following table lists each design goal and how the server meets it:

| Goal | How the server meets it |
|---|---|
| **Fast answers** | Reports first: `get_issues` merges every report's issues across runs and systems in one call. Logs are for deep dives. |
| **Correct across any lake** | Only the documented **format** is assumed. Run span, frequency, overlap, log group sets and lake contents are free to vary. Objects can be added, replaced or deleted at any time. |
| **Honest about gaps** | Every window tool returns `coverage`: what the answer covers, and why the rest is missing. A gap means "no data", never "no issues". |
| **No double counting** | Runs that overlap in time and log group are counted once (`core/ledger.py`). |
| **Bounded cost per call** | Reads are budgeted by bytes, newest data first. A partial read is labeled as partial with exact gaps. |
| **Agent-friendly output** | Results lead with summaries, carry their criteria, and include hints that stop common misreadings (`later_related`, `similar_persisting`, `context`, `not_analyzed`). |
| **Read-only and local** | The server never writes to S3. It binds to loopback only, except in a container with `MCP_CONTAINER_MODE=1`, where the port publish or the platform's authenticated ingress is the boundary. Caches are local files. |

### 1.2 Non-goals

The server does not do the following:

- It does not read raw CloudWatch logs, run analyses or change any system.
- It has no authentication of its own. Access is controlled by where it runs (see the Security section of the [README](README.md#security)).
- It does not interpret content beyond the format, except for optional annotators that only add notes (section 4.8).

---

## 2. Concepts

The following table defines the terms that this reference uses:

| Term | Meaning |
|---|---|
| **Data lake** | `s3://<bucket>/<prefix>` holding `manifests/`, `analysis/` and `compressed-logs/`. The prefix can be empty. |
| **Workload** | A named set of log groups analyzed together, for example `SAP-PRD-Production`. The name is 1 to 64 characters of `A-Z a-z 0-9 - _`. |
| **Short name** | Any whole `-` or `_` separated part of a workload name (for example `PRD`). It resolves when it matches exactly one workload. |
| **Run** | One analysis execution, identified by `run_timestamp` (`YYYYMONDD-HHMMSS-ffffff`, for example `2026NOV04-020000-418903`). It covers `[log_time_range_start, log_time_range_end]`, which can be any length. |
| **Partition** | `year=/month=/day=` of the **UTC date of `log_time_range_end`**, not the run date. A run overlapping a window can sit in any later partition. |
| **Records** | Per run, sharing one path and file name: the manifest (written last; a run exists after its manifest exists), the analysis report (`analysis_text`) and the compressed logs (`compressed_logs_by_group`). |
| **Log group** | A CloudWatch log group listed in the manifest with `log_lines` and `total_chars`. A name can repeat with different stream filters; the server groups entries by name. |
| **Window** | The time range a question is about. `YYYY-MM-DD` means whole UTC days with the end day included. ISO datetimes (`2026-11-04T02:00:00Z`) have an exclusive end. |
| **Report sections** | `significant_observations`, `detailed_issues`, `follow_up_worklist`, `benign_entries`, `footnotes`. |
| **Severity** | Reports use CRITICAL, HIGH, MEDIUM, LOW, NOISE (final). Compressed logs use NOISE, INFO, WARNING, ERROR, CRITICAL (an early classification; other labels are accepted). |

---

## 3. Architecture

This section describes the modules and the request flow of a window tool.

### 3.1 Module map

The following listing shows each module and its role:

```
server.py                 FastMCP app: tool registration, descriptions, server instructions, transports, startup
core/config.py            Environment loading and validation, boto3 S3 client (adaptive retries, 50 connections)
core/s3_client.py         All boto3 calls: listings with ETags, If-Match reads, parallel reads, expired-credential retry
core/errors.py            Standard error objects {tool, error, message}
core/call_log.py          Per-call console line, and an optional JSONL record (path set by MCP_CALL_LOG)
core/cache.py             TTLCache and SizedLRU (byte-bounded, keyed by key#etag)
core/partition.py         run_timestamp parsing, window parsing, partition paths
core/ledger.py            Interval math and the counting rule for overlapping runs
core/logblocks.py         Parser for compressed-log text and report sections; line shapes; regex helpers
core/annotators.py        Optional content notes (default: sap_hana)

tools/catalog.py          Run catalog: full listing per workload, manifest scopes cached by ETag, name resolution
tools/_window.py          read_window (budgeted reads) and coverage()
tools/_evidence.py        Parsed entries -> ledger contributions (event keys, points, spans)
tools/_select.py          "Unusual first" selection when results are truncated
tools/_related.py         later_related links (what happened after a one-off event)
tools/_resolve.py         Single-run lookup and fingerprint-checked reads
tools/hour_index.py       Per-run message index (WARNING and above) used by error_profile

tools/list_workloads.py   tools/find_runs.py        tools/get_manifest.py      tools/get_analysis.py
tools/get_compressed_logs.py                        tools/compare_workloads.py tools/search.py
tools/get_timeline.py     tools/error_profile.py    tools/compare_periods.py   tools/get_issues.py
tools/get_analyses.py

scripts/build_index.py    Prebuild the message index (--days N)
```

### 3.2 Request flow for a window tool

The following listing shows the steps of one request:

```
MCP client ──> server.py tool wrapper (@logged_tool)
                 └─> tools/<tool>.py
                       ├─ catalog.resolve_name(workload)                 short names -> full name
                       ├─ catalog.overlapping(workload, window)          runs by their own time range
                       │     └─ catalog.refresh()                        listing at most every CATALOG_TTL_S
                       ├─ _window.read_window(kinds=("logs"|"analysis")) byte budget, newest first,
                       │     └─ s3_client.parallel_get_json_checked()    If-Match ETag reads, object cache
                       ├─ logblocks.parse_blocks() / extract_section()   format parsing
                       ├─ _evidence + ledger.Ledger                      count each event once
                       ├─ _select / _related / annotators                truncation, hints, notes
                       └─ _window.coverage()                             gaps with reasons, scoping, footnotes
               <── JSON string result (or {tool, error, message})
```

Tools are `async`; blocking S3 work runs in threads. The HTTP transport is stateless, so no per-client state is kept between calls.

---

## 4. Core mechanisms

This section describes how the server builds and reads its data.

### 4.1 Run catalog (`tools/catalog.py`)

The catalog works as follows:

- Each workload's three record prefixes are listed in parallel with their ETag, size and LastModified.
- Manifests are matched to analysis and compressed-logs objects by partition path and file name (contract L1).
- Each manifest is reduced to a **scope**:
  - time range and mode
  - `run_start_utc`, falling back to the parsed `run_timestamp`
  - `has_*` flags and schema version
  - `customer_guidance`
  - per log group: lines, chars, entries, and the cross-account and inaccessible flags
- Scopes are cached on disk at `INDEX_DIR/catalog-v1/<workload>.json`, keyed by manifest ETag:
  - A replaced manifest is re-read.
  - A deleted run drops out.
  - The disk file is rewritten only on change.
- Listings repeat at most every `CATALOG_TTL_S` (default 60 s). `coverage.lake_changes_since_last_listing` reports new, changed and removed runs.
- Runs are ordered by `run_start_utc` (contract L4). If two runs share a `run_timestamp`, both are kept as `<ts>@<partition_date>` and flagged `duplicate_run_timestamp`.
- `overlapping(workload, window)` returns every run whose own interval overlaps the window, whatever its partition (contract L2).
- Edge cases:
  - A missing `log_lines` field is treated as **unknown**, never as zero.
  - A run is a no-data run when every log group reports 0 lines (contract S4).
  - A manifest without a valid time range is flagged `invalid`.
- `resolve_name(name)` returns the exact name, or the single workload containing it as a whole part. Otherwise it raises `WorkloadNotFound`, which lists the candidates or all names.

### 4.2 Budgeted window reads (`tools/_window.py`)

`read_window(workload, start, end, kinds)` selects the overlapping runs and reads the requested record kinds (`logs`, `analysis`):

1. Records are skipped, each with a reason:
   - the object is missing although the manifest says it exists: `object_missing`
   - the run did not write the file: `not_written`
   - the run had no data: `no_data_run`
   - the file is larger than `MAX_OBJECT_MB`: `too_large`
2. The remaining records are sorted **newest data first** and read until the byte budget is used up: `LOG_READ_BUDGET_MB` (160) for logs, `ANALYSIS_READ_BUDGET_MB` (96) for reports. Cached objects still count toward the budget, so results do not depend on cache state. Records past the budget get reason `budget`.
3. Reads use `If-Match: <listed ETag>`. A replaced object returns `changed` and a deleted one `missing`, so stale data is never served. Parsed objects are cached in `SizedLRU` (`CONTENT_CACHE_MB`, 512) under `key#etag`.

### 4.3 Coverage (`coverage()`)

Every window tool returns a `coverage` block per source (`logs`, `analysis`, or `before`/`after`):

| Field | Meaning |
|---|---|
| `complete` | `true` when no log group has a gap |
| `window`, `hours_with_data`, `time_with_data` | Window, covered hours, covered ranges |
| `runs_overlapping`, `runs_read`, `runs_not_read` | Run counts and reasons not read |
| `log_groups` | `total`, `fully_covered`, `with_gaps` |
| `gaps[]` | `{reason, time, hours, log_group_count, log_groups}`, largest first (up to 25; `gaps_omitted`) |
| `gap_reasons` | Text for each reason present |
| `partial` | Present when the budget stopped reading; tells the agent to say so |
| `overlapping_runs` | Log groups covered by several runs (counted once) |
| `approximate` | Counts spread over a run's range |
| `customer_guidance` | Focus and ignore areas that scoped the analysis |
| `run_footnotes` | Distinct report footnotes (warnings), with run counts |
| `schema_versions_unexpected`, `runs_with_invalid_manifest`, `duplicate_run_timestamps` | Format anomalies |
| `lake_changes_since_last_listing` | New, changed or removed runs since the previous listing |

The gap reasons are `no_run`, `zero_lines`, `inaccessible` (a cross-account group with `account_id: "unknown"`), `no_data_run`, `not_in_compressed_logs`, `not_written`, `object_missing`, `too_large`, `budget`, `changed`, `missing`, `error` and `index_pending`.

### 4.4 Counting rule (`core/ledger.py`)

Contributions are recorded per (log group, event key):

- **Points:** an event with its own timestamp (a preserved raw line). Exact. The same line from two overlapping runs counts once.
- **Spans:** a count spread uniformly over a template's `Period`/`Range`, or over the run's range when no period is given. A period of `n` events is padded by half a gap at each end, so density is not inflated where runs overlap.

Combining contributions:
- Within a run, contributions add up.
- Across runs, each elementary time segment takes the **maximum** over runs, not the sum. Disjoint runs therefore add up, and overlapping runs are not double counted.
- Different log groups always add up.
- Counts spread over a span partly outside the window or bucket are flagged `count_approximate`.

Run ranges are inclusive at the end and become half-open intervals (`end + 1 s`). A point timestamp can lie up to 1 hour outside its run's range (`POINT_TOLERANCE`).

### 4.5 Parser (`core/logblocks.py`)

The parser implements the compressed-log format in section 5.2 of `ai-log-analyst-data-lake-structure-reference.md`:

| Kind | Form | Count |
|---|---|---|
| `rare` | `[SEV \| category] explanation`, raw lines, optional `(+ N more occurrences)` | raw lines + N |
| `aggregated` | `Template:`, `Occurrences: n \| Period: a to b`, `Param…`, `Sample Log Lines:` | Occurrences |
| `multiline` | `[MULTI-LINE EVENT GROUP]`, `Co-occurrences: n`, `Template sequence: -> T<id>: …`, `Range: a -> b`, sample | Co-occurrences |
| `oneliner` | `[INFO] template - n occurrences (a to b)` (any label; also the `[INFO \| category]` block form) | n |
| `noise` | `- nx template` under `FILTERED NOISE (n lines)` | n |

- Any upper-case severity label is accepted; unknown labels rank like INFO.
- Categories can contain `/`.
- Unrecognized lines are counted in `ParseStats.unrecognized` and never attached to a neighboring entry.

Helpers:
- `extract_section` finds report sections by tag and tolerates missing or unclosed tags.
- `is_no_data_report` detects the short "No log lines were found" report.
- `line_shape` masks timestamps (including text dates), hex and UUID ids, numbers and whitespace, so repeated lines share a key.
- `extract_timestamp` reads ISO (with `T`, a space or a dash before the time, as in SAP enqueue logs: `2026-11-03-23:59:31,824`), `YYYY/MM/DD_hh:mm:ss` and syslog timestamps.
- `extract_host` returns the host token after a leading timestamp.
- `compile_pattern` builds a case-insensitive regex and raises a readable error when it is invalid.
- `split_alternatives` splits a pattern into its top-level `|` terms.

### 4.6 Selection, hints and links

The server uses the following mechanisms to select and explain results:

- **Unusual first (`_select.py`):** results are merged across hours, so each item knows the hours it was seen in. An item seen in only one hour is *unusual*: restarts and outages produce one-off messages. Routine messages repeat. When truncated:
  - Each hour gets a share of the budget in proportion to its unusual items.
  - Within a share, items rank unusual first, then rarest, then most severe. Delimiter-heavy table rows go last.
  - Up to 15 widespread items that would otherwise be dropped are added with `recurring: true`.
- **`later_related` (`_related.py`):** each one-off item can be linked to the closest recurring message from the same log group whose last occurrence comes after it. Closeness is word-set overlap of at least 0.7 with at least 5 words. The link carries `message`, `first_after_this_event`, `count`, `word_overlap`, and `outside_filters` when it came from outside the caller's filters. This stops "it never recovered" errors.
- **`before_window` (`get_timeline`):** The result says the sequence can have started earlier when two conditions are true. The window's first hour holds one-off events. The hour before has at least 3 matching events that never occur inside the window.
- **`hint`:** a plain-language pointer to the hours with unusual activity.

### 4.7 Per-run message index (`tools/hour_index.py`)

`error_profile` needs many days of logs, which can mean hundreds of MB. Instead, each run gets a small summary built once from its compressed logs:

- It keeps only entries of severity WARNING or higher.
- Per log group and message, it stores:
  - the template count with its period, or each preserved line's timestamp plus an 8-byte hash, so overlapping runs de-duplicate
  - up to 8 samples
- It is stored at `INDEX_DIR/<INDEX_VERSION>/<workload>/<run_id>.json` (currently `v6`) and tied to the compressed-logs ETag. A replaced object is rebuilt, and summaries of runs that left the lake are ignored.
- `load()` builds missing summaries newest first for about 15 s per call. The rest are built in a background thread and reported as `index_pending` / `partial`.
- At startup, `warm_recent(INDEX_WARM_DAYS)` indexes the last 30 days of every workload and refreshes every 15 minutes. Measured on one data lake: about 135 s for 5 workloads × 30 days on first start; later starts only process new runs.
- To prebuild: `.venv/bin/python scripts/build_index.py --days 30`.

The index contains log samples, so protect `INDEX_DIR` like the logs.

### 4.8 Annotators (`core/annotators.py`)

Annotators hold content-specific knowledge and are kept out of the core logic.

- They add a `context` note to matching items and a `context_notes` digest to the result.
- They never change counts, ranking, selection or filtering.
- `ANNOTATORS` is a comma-separated list. The default is `sap_hana`; `none` disables them all.
- `sap_hana` notes SAP HANA dump-file sections. It says whether a runtime dump was requested in the same run. A runtime dump is a diagnostic snapshot and not a crash.

### 4.9 Caching summary

The following table lists each cache:

| Cache | Where | Key | Invalidation |
|---|---|---|---|
| Workload names | memory | none | `CATALOG_TTL_S` |
| Workload list (`list_workloads`) | memory | none | TTL; a stale copy is returned at once and refreshed in the background |
| Run catalog scopes | `INDEX_DIR/catalog-v1/` | manifest key + ETag | ETag change or removal from the listing |
| Parsed objects | memory (`CONTENT_CACHE_MB`) | `key#etag` | LRU by bytes; a new ETag means a new key |
| Message index | `INDEX_DIR/<INDEX_VERSION>/` | run + compressed-logs ETag | ETag change |

Because cache folders are not keyed by bucket, **use a separate `INDEX_DIR` per data lake** when you switch buckets.

### 4.10 Execution model and limits

The server runs calls under the following rules:

- **Worker threads.** Tool bodies are synchronous. `server._offload` runs each call in a worker thread (`asyncio.to_thread`), so a slow call never blocks the event loop, other clients or the health resource. `MCP_MAX_CONCURRENT_CALLS` (default 4) caps calls in flight.
- **Error boundary.** `server._run_tool` turns botocore errors into `s3_error` with the error code only, and any other exception into `internal_error` with the exception type only. Details are logged on the server.
- **Regex safety.** `logblocks.compile_pattern` refuses patterns with a variable-length repeat inside an open-ended repeat (`(a+)+`, `(\w+\s?)*`), since a backtracking match can take exponential time. The check is a heuristic. It does not catch overlapping alternatives such as `(a|aa)+c`. The `regex` module runs every match with a 2 second timeout and releases the global interpreter lock (GIL) while it matches. A slow pattern therefore ends that one tool call with an error. It does not stall the other sessions or `health://status`. Internal parsing avoids backtracking-prone forms on log text (one-liner tails are parsed from the end of the line).
- **Input limits.** Windows up to 400 days; `max_chars` up to 1,000,000; `max_chars_per_run` up to 100,000 with a 2,000,000-character total for `get_analyses`; `compare_workloads` and `get_issues` take up to 10 workloads.
- **Local files.** The server sets `umask 077`. Catalog and index files are written through unique temp files (`catalog.write_json_atomic`), mode 0600; index paths are validated (`hour_index._path`).
- **Multi-line groups.** They carry no severity label in the format; they get the severity of their section (ERRORS gives ERROR, WARNINGS gives WARNING).

---

## 5. Tool reference

All tools return a JSON string. On error they return `{"tool", "error", "message"}` (section 7). Every result, including errors, starts with `content_notice`. This is a fixed sentence that marks the text fields as untrusted data from logs and AI-written reports. Every string in a result has hidden and bidirectional control characters removed (`server.py`, `_mark_untrusted`). All tools carry the MCP annotations `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: true`. Window parameters use the formats in section 2. The server instructions tell agents to use `default_window` (the last 7 days of data) when the user gives no time range.

### 5.1 `list_workloads()`

Lists every workload. Call it first when the name or time range is unknown.

The result has `count`, `default_window_rule`, and `workloads[]`. Each workload has:
- `name`, `run_count`, `estimated_run_count`
- `earliest_partition_date` / `latest_partition_date`
- `earliest_log_time` / `latest_log_time`
- `log_group_names` (count), `runs_with_no_data`
- `run_span_hours {min, median, max}`
- `default_window {window_start, window_end}`

### 5.2 `get_issues(workloads, window_start, window_end, pattern=None, min_severity="LOW", max_issues=40, full_coverage=False)`

**The reports-first tool.** It parses the `<detailed_issues>` section of every report overlapping the window, merges the same issue across runs, ranks the results. It does this for 1 to 10 workloads in one call.

| Parameter | Notes |
|---|---|
| `workloads` | List (or one string) of full or short names. Each unknown name gets its own error entry; the others still run. |
| `pattern` | Regex on each issue's title and description, for example `secur\|password\|certificate\|unauthori\|login\|scan\|audit\|vulnerab` |
| `min_severity` | NOISE, LOW, MEDIUM, HIGH, CRITICAL |
| `max_issues` | 1 to 200 per workload |
| `full_coverage` | `true` returns the full coverage block with gap time ranges |

**Parsing:** issues are found by `ISSUE <n>` headers, or by `1.` / `1)` numbered headers with a severity word nearby. Severity is taken from a `Severity:` field, the header, or the first lines. `OUT OF SCOPE - CRITICAL` maps to CRITICAL with `out_of_scope_critical: true`. The parser also extracts title, confidence, timeframe, date range and up to 3 description lines.

**Merging within a workload:**
- **Tokens:** title words, with compounds split (`NON-SHA512` gives `non` and `sha512`) and stop words removed. A failure marker (`fail*`, `denied`, `reject*`, `invalid`, ...) is kept as a token, so "failed SYSTEM login" never merges with "SYSTEM logins".
- **Identifiers:** distinctive parts of at least 5 characters that contain `_` or a digit. Identifiers found in more than 5% of entries (or more than 3) are ignored as common.
- **Rule:** two issues merge when their title overlap is at least 0.6, or at least 0.3 plus a shared distinctive identifier. Title overlap is the share of the shorter title. Each new issue is compared with each cluster's seed and latest member, never with a growing union of words.
- **Second pass:** clusters are merged largest first against fixed representatives, so chains (A~B~C) cannot form.

**Per issue output:**

| Field | Meaning |
|---|---|
| `title` | Most common title in the cluster |
| `severity_max`, `severity_latest` | Highest any report gave; rating from the most recent reporting run (the current status) |
| `severity_max_reports` | Distinct reports that gave `severity_max` |
| `ranked_as` | Corroborated severity used for ranking, when lower than `severity_max` |
| `severity_max_from_one_report` | `true` when a single report rated it HIGH or CRITICAL |
| `out_of_scope_critical` | Reported under `ignore_areas` as `OUT OF SCOPE - CRITICAL` |
| `runs`, `severity_counts` | Reports that listed it (mentions, not events) and their ratings |
| `first_seen_run`, `last_seen_run` | Run timestamps with range start and end |
| `confidence_latest`, `timeframe_latest`, `description_latest` | From the latest report |
| `merged_titles`, `title_variants` | Up to 2 other wordings; total variants when more than 3 |

**Ranking:** issues are ordered by corroborated severity, meaning the highest rating at least two reports gave. If only one report gave the top rating, the next rating is used (or one level lower if there is only one report). Ties are broken by `runs`.

**Per workload output:**
- `not_analyzed`, listed first: log groups with data in less than 10% of the runs that list them
- `reports_read`, `no_data_reports`, `reports_without_parsable_issues`
- `distinct_issues`, `issues_by_severity_max`, `issues_returned`, `truncated`, `issues[]`
- compact `coverage`: gap counts by reason; `full_coverage=true` restores the detail
- `resolved_from` when a short name was used

**Cross-system output:** with more than one workload, `cross_system` comes first. It lists issues found on two or more systems, with each system's `severity_max`, `severity_latest` and `runs`. Matching is stricter than within one workload:
- every system-neutral identifier must be shared (identifiers with 5 or more digits, such as host names and counters, are ignored)
- failure titles only match failure titles
- each system contributes at most one issue per group

`criteria` explains the source, merging, severity, counts, cross-system rule, ranking guidance and next step.

### 5.3 `search(workload, window_start, window_end, pattern, source="both", log_group=None, max_matches=100)`

Case-insensitive regex search across every overlapping run. It is the start for "what happened" questions.

| Parameter | Notes |
|---|---|
| `source` | `logs` (compressed logs: preserved lines, templates, summaries), `analysis` (reports), `both` |
| `pattern` | Use alternation for several terms; up to 20 terms are profiled |
| `log_group` | Exact name, or a prefix ending in `/` |
| `max_matches` | 1 to 1000 |

**Behavior:** matching lines are merged by `line_shape` across runs and hosts. Counts follow the counting rule; a preserved sample line stands for its share of its template's count. Truncation uses unusual-first selection, with up to 15 `recurring` matches added and 2 representatives kept per term.

**Output:**
- `runs_searched`, `no_data_runs`, `distinct_matches`, `matches_returned`, `recurring_added`, `truncated`
- `matches_by_term {term: {count, distinct, hours_seen, hours, first_ts, last_ts}}`: complete per-term counts that ignore truncation (read this first)
- `matches_by_hour`, or `matches_by_day` for windows over 72 hours, and `unusual_matches_by_hour`
- `matches[]`, each with:
  - `line`, `source`, `section` (analysis matches), `log_group`, `also_in`
  - `severity`, `category`, `count`, `count_approximate`
  - `hours`, `hours_seen`, `first_hour`/`last_hour`, `first_ts`/`last_ts`
  - `hosts`, `runs`, `run_timestamp`, `partition_date`, `terms`
  - `recurring`, `table_dump`, `later_related`, `context`
- `later_related_links`, `context_notes`, `hint`, `coverage {analysis, logs}`, `criteria`

For analysis matches, `count` is the number of report lines, not events. Identical-looking lines from several runs are merged. `line` shows the earliest sample whose own time is inside the window. `line_time_outside_window: true` marks a line whose written time is outside the window (date the event by `first_ts` or `hours`).

### 5.4 `get_timeline(workload, window_start, window_end, categories=None, min_severity="INFO", pattern=None, log_group=None, max_events=100)`

Time-ordered events from the compressed logs, for "walk me through what happened" questions.

| Parameter | Notes |
|---|---|
| `categories` | Omit or `["all"]` for every category, or a list of analyzer labels (`categories_seen` lists those present, for example `system_lifecycle`) |
| `min_severity` | NOISE, INFO, WARNING, ERROR, CRITICAL |
| `pattern`, `log_group` | As in `search` |
| `max_events` | 1 to 1000 |

**Output:**
- `events[]`, each with:
  - `first_ts`, `last_ts`, `count`, `count_approximate`, `hours`, `hours_seen`, `hosts`
  - `log_group`, `also_in`, `by_group`, `runs`
  - `severity`, `category`, `summary`, `sample`
  - `recurring`, `later_related`, `context`
- `untimed_events[]` (up to 20 lines without a timestamp)
- `runs_scanned`, `lines_matched`, `distinct_events`, `events_returned`, `recurring_added`, `truncated`, `most_frequent_dropped`
- `unusual_events_by_hour`, `distinct_events_by_hour`, `categories_seen`
- `before_window`, `hint`, `later_related_links`, `context_notes`, `coverage`, `criteria`

`later_related` is searched across every category and severity, including the ones that the filters exclude. For long windows, read `hint` and `unusual_events_by_hour`, then call again on those hours.

### 5.5 `compare_periods(workload, before_start, before_end, after_start, after_end, min_severity="WARNING", categories=None, log_group=None, change_factor=2.0, max_items=40, min_before_hours=24, gone_min_hours=2)`

Answers "what changed after X?" without the caller naming messages.

**Message identity:**
- A template is keyed by its template.
- A preserved line is keyed by its `line_shape`.
- A burst of unique preserved lines from one entry (such as a startup trace) is grouped into one item with a `lines` count.

**How messages are compared:**
- Every message of severity `min_severity` or higher is compared by occurrences per hour of **covered** log time (`hours_with_data`). Gaps then do not look like drops.
- The before window is extended backward to at least `min_before_hours` (0 to 744), keeping `before_end` fixed. `before.extended_from` shows the original start. Pass 0 for a deliberately short baseline.
- New and gone candidates are also matched by word skeleton and template wildcards. A message that appears as a raw line in one window and a template in the other is not reported as new or gone.
- A new or gone item whose word set overlaps a message in the other window by at least 0.9 (Jaccard) gets `similar_persisting {message, count, per_hour, word_overlap}`. Treat it as ongoing.
- Otherwise, a message in the same log group can match on its opening. The opening is at least 8 tokens and 75% of the shorter message, with timestamps and numbers masked. If the message differs only in a parameter (a table, path or ID), it gets `similar_persisting` with `same_message_other_parameter: true`. It is never linked when the differing part has a meaning-changing word (failed/successful, start/stop, denied/granted, ...). It is also never linked when a plain word appears on one side only ("Bad Gateway" compared with "Service Unavailable").
- A message present in both windows under different severity labels is listed in `severity_changed`, not as new or gone.
- Messages that only an estimate puts in the after window are left out of `new`. They are listed in `new_by_estimate_only` (up to 10, with `reason`; the total is in `counts.new_by_estimate_only`). They are templates or undated lines whose counts were spread over a run that only partly overlaps the window. Either every timestamp they carry is outside the window (`timestamps_outside_window`), or they carry none (`no_timestamp_run_at_window_edge`).
- `gone` lists only messages seen in at least `gone_min_hours` before-window hours. One-off messages are counted in `counts.gone_one_off_not_listed`.
- `increased` and `decreased` need a rate change of at least `change_factor` (more than 1) and at least 1 per hour.

**Output:**
- `before` / `after` `{window_start, window_end, hours_with_data, extended_from}`
- `counts {new, gone, severity_changed, increased, decreased, unchanged, new_messages, gone_messages, gone_one_off_not_listed}`
- `new[]`, `gone[]`, `severity_changed[]`, `increased[]`, `decreased[]`, and `persisting_top[]` (up to 15). Each item has:
  - `severity`, `category`, `summary`, `message`, `log_group`, `also_in`
  - `before` / `after` `{count, per_hour, hours, first_ts, last_ts}`
  - `lines`, `similar_persisting`, `context`, `note`
- `truncated`, `context_notes`, `coverage {before, after}`, `criteria`

`max_items` is 1 to 500.

### 5.6 `error_profile(workload, window_start, window_end, pattern=None, min_severity="WARNING", categories=None, source="logs", top=25, log_group=None, min_days=3, min_day_fraction=0.3, same_hour_fraction=0.8, concentration=0.7)`

Finds patterns across days from the message index.

| Parameter | Notes |
|---|---|
| `source` | `logs` (index), `analysis` (reports; needs `pattern`), `both` |
| `min_severity` | WARNING, ERROR, CRITICAL (the index holds WARNING and higher) |
| `top` | 1 to 200 |
| Fixed-time thresholds | A message qualifies when it is seen on at least `min_days` days and at least `min_day_fraction` of the days with data, at the same UTC hour of day on at least `same_hour_fraction` of those days, with at least `concentration` of all its hours in that hour of day |

**Output:**
- `fixed_time_messages[]`: message, hour of day, dates, `time_range`, days at that hour
- `top_messages[]`: `message`, `severity`, `category`, `log_group`, `count`, `days_seen`, `hours_seen`, `hours_of_day`, `terms`
- `hour_of_day_totals {"00".."23"}`, `distinct_messages`, `hours_with_data`, `days_with_data`
- `term_profiles {term: {count, days_seen, of_days, hours_of_day, peak_hour_of_day, days_at_peak_hour, dates_at_peak_hour}}`
- `analysis_term_profiles` (counts are report mentions)
- `index {from_cache, built, pending, seconds}`, `partial`, `coverage {logs, analysis}`, `criteria`, `note`

Template counts without a period, in runs longer than an hour, are spread over the run and flagged. While `index.pending > 0`, call again shortly.

### 5.7 `get_analyses(workload, window_start, window_end, section="significant_observations", max_chars_per_run=15000)`

Returns one section of every overlapping report, ordered by `run_start_utc`. `section` is one of the five section names or `all`. `max_chars_per_run` must be at least 100.

**Output:**
- `run_count`, `reports_returned`, `no_data_run_count`, `no_data_runs`, `runs_not_read`, and `texts_omitted` / `texts_omitted_note` when the 2,000,000-character total was reached (those reports carry `text_omitted: true`)
- `reports[]`, each with:
  - `run_timestamp`, `partition_date`, `run_start_utc`, time range, `partly_outside_window`
  - `log_groups_analyzed`, `log_group_names` (up to 12), `log_groups_without_data`
  - `customer_guidance`, `footnotes`
  - `overlaps_with` (reports over the same log group and overlapping time), `most_recent_in_overlap`
  - `no_data`, `report_chars`, `truncated`, `section_missing`, `section_incomplete`, `report_incomplete`, `text`
- `coverage`, `criteria`

### 5.8 `find_runs(workload, window_start, window_end, sort_order="desc", max_results=10, cursor=None, include_log_groups=False)`

Runs whose own range overlaps the window, sorted by `run_start_utc`. `max_results` is 1 to 100. To page, pass `next_cursor` back as `cursor`.

Each run has:
- `run_timestamp`, `partition_date`, `run_start_utc`, range, mode, `lookback_days`
- `has_*` flags, and `*_in_lake` (whether the file is actually listed)
- `compressed_logs_bytes`, `model_id`, `program_version`, `schema_version`, `metadata`
- `log_group_count`, `log_groups_with_data`, `log_groups_zero_lines`, `log_groups_inaccessible`, `log_groups_line_count_unknown` (no usable `log_lines` value: unknown, never zero)
- names with `include_log_groups=true`

### 5.9 `get_manifest(workload, run_timestamp, partition_date=None)`

Returns one run's full manifest: every manifest field, the raw `log_groups[]`, and `log_groups_by_name {name: {log_lines, total_chars, entries, status}}`, where status is `ok`, `zero_lines` or `inaccessible`. It also has `no_data`, `compressed_logs_in_lake` and `analysis_in_lake`. Passing `partition_date` (from `find_runs`) avoids an extra lookup.

### 5.10 `get_analysis(workload, run_timestamp, partition_date=None, max_chars=100000, offset=0, section=None)`

Returns one run's report in `analysis_text`.
- `section` limits the text to one part; `sections_available` lists those present.
- Paging: when `truncated` is true, pass `next_offset` as `offset`.
- `footnotes` is returned only at `offset=0`.
- Other fields: `total_chars`, `chars_returned`, `no_data`, `customer_guidance`.

### 5.11 `get_compressed_logs(workload, run_timestamp, partition_date=None, log_group=None, max_chars=50000, offset=0, categories=None, min_severity=None, pattern=None)`

Returns one run's compressed logs in `compressed_logs_text`, filtered on the server. With a pattern, matching templates keep only their matching raw lines.

Other fields:
- `log_groups_matched`, `log_groups_without_output`, `log_group_filter_mode`
- `blocks_matched`, `total_chars`, `offset`, `next_offset`, `truncated`

Files can be millions of characters, so filter instead of paging.

### 5.12 `compare_workloads(workloads, window_start, window_end, max_window_days=31)`

Compares coverage across two or more workloads. `max_window_days` is 1 to 366.

Per workload:
- `total_runs`, first and last run, `first_log_time_range_start`, `last_log_time_range_end`
- `hours_with_data`, `window_hours`, `time_with_data`
- `days_with_coverage`, `days_without_coverage`, `runs_with_no_data`, `log_groups`

`coverage_gaps[] {workload, reason (no_run | no_data_run), gap_start, gap_end, gap_hours}` lists the gaps.

### 5.13 Resource `health://status`

Returns `{status, s3_accessible, server_version, checked_at, error?}` from a one-object listing of the data lake. `error` is a generic message; the S3 error itself goes to the server log only.

---

## 6. Design rules and extending

This repository does not include automated tests. If you change the counting rule, the parser, coverage or `get_issues` merging, test the change before you rely on it. Use data lakes whose contents you know (runs that overlap, zero-line and inaccessible log groups, month boundaries, replaced and deleted runs).

### 6.1 Invariants (do not break these)

Keep the following rules when you change the code:

1. **Format only:** never depend on one lake's contents (span, frequency, names, log group sets). Content-specific rules belong in `core/annotators.py` and only add notes.
2. **Runs by their own range:** never select runs by partition folder.
3. **Fingerprints:** every read is `If-Match` on the listed ETag, and every cache key includes the ETag.
4. **Count once:** combine runs only through `ledger.Ledger`.
5. **Gaps are explicit:** anything not read or not covered appears in `coverage` with a reason. Missing fields are unknown, never zero.
6. **Byte budgets, newest first,** with `partial` set. No hidden caps by run count.
7. **Sources of truth are never shrunk:** issue lists, descriptions and coverage verdicts stay whole. Only repeated content can be compacted, and it must be restorable (`full_coverage=true`).
8. **Read-only and loopback:** no S3 writes. No non-loopback bind outside a container (`MCP_CONTAINER_MODE=1`, set only in a container's environment). Keep the SDK's Host-header (DNS-rebinding) protection on; in container mode `MCP_ALLOWED_HOSTS` can add names, and `*` turns it off only behind authenticated platform ingress.
9. **Thresholds are visible:** return them in `criteria`, and make them parameters where users can tune them.
10. **Tool descriptions are part of the interface:** agents act on them. Change them together with the behavior, and restart clients.

### 6.2 Extending

Use the following steps to add a tool, an annotator, a format change or an index change:

- **New tool:** implement `async def tool(...) -> dict` in `tools/`. Validate input with `build_error`. Use `read_window` + `coverage` for windows. Register it in `server.py` with `@mcp.tool(description=...)` on the line before `@logged_tool`, and test it against a data lake whose contents you know.
- **New annotator:** add a rule in `core/annotators.py` behind a name in `ANNOTATORS`. It can only set `context`.
- **Format change:** update `data-lake-contract.md` first, then `core/logblocks.py` / `catalog.py`, then test against data lakes in the new format.
- **Index change:** bump `INDEX_VERSION` (or `CATALOG_VERSION`), so old caches are ignored. Old folders can be deleted.

---

## 7. Errors

Errors use the shape `{"tool": "<name>", "error": "<code>", "message": "<readable text>"}`.

| Code | When |
|---|---|
| `invalid_input` | Missing or out-of-range parameter, bad window, invalid regex, end not after start |
| `workload_not_found` | Unknown or ambiguous name; the message lists the candidates or all names |
| `run_not_found` | The run is not in the catalog, or its manifest is gone |
| `no_analysis` / `no_compressed_logs` | The run has no such file, or it is not in the lake |
| `log_group_not_found` | The `log_group` filter matched nothing in the run |
| `invalid_offset` | `offset` is past the end of the text |
| `s3_error` | S3 failure (access denied, throttling after retries); the message gives the error code only |
| `internal_error` | An unexpected exception in a tool; the message gives the exception type only, and the details are in the server log |

`get_issues` reports per-workload errors inside `workloads[name]`, so one bad name does not fail the call.

---

## 8. Known limits

The server has the following limits:

- The same message can be a template in one run and preserved lines in another. Across overlapping runs these are different keys, so both can count. `compare_periods` matches them for new and gone. Their counts are not merged.
- A template without a period in a run longer than an hour is spread evenly over the run. Its hour-of-day placement is therefore an estimate (flagged).
- Report-derived counts are mentions, not events. Report wording varies, so one issue can still appear as two `get_issues` entries. Agents need to merge obvious duplicates.
- `get_issues` reads only `<detailed_issues>`. Findings that appear only in other sections or only in the logs need `search`.
- Large windows over large lakes reach the read budget. The answer is then partial (newest data first) until the window is narrowed or the budget is raised.
- The index and catalog folders are not keyed by bucket. Use a separate `INDEX_DIR` per lake.
