<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> **Purpose.** Written for an AI agent that works in a local clone of this repository. The agent changes a file, validates a change, or deploys the SAP AI Log Analyst MCP server to test it. For the domain knowledge and the workflow that turns a requirement into a deployment, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md).

## Find your way around

The following table shows where to find each part of the repository:

| Path | Contains | Organized by |
|------|----------|--------------|
| `server.py` | The MCP server: 12 tool registrations with their descriptions, the instructions text, the transports and the startup checks | Top to bottom: rules text, tools, resource, startup |
| `tools/` | One module for each tool, plus shared helpers that start with `_` and the run catalog in `catalog.py` | Tool name |
| `core/config.py`, `core/s3_client.py` | Settings, and the only code that calls boto3 | Function |
| `core/partition.py`, `core/ledger.py`, `core/logblocks.py` | Partition paths and windows, the counting rule for overlapping runs, the parser for compressed logs | Data lake format section |
| `core/cache.py`, `core/call_log.py`, `core/errors.py`, `core/annotators.py` | Caches, the optional tool-call log, error codes, optional content notes | File |
| `scripts/build_index.py` | Prebuilds the local message index | One script |
| `clients/` | The chat agent instructions for AWS Quick | One file for each client |
| `architecture.*` | The architecture figure: PNG, SVG, draw.io source and the aws-archify scene | One file for each format |
| `deployment/` | The EC2 CloudFormation template, the reader AWS Identity and Access Management (IAM) policy, the container and AgentCore guides | Deployment option |
| `data-lake-contract.md` | The data lake rules that the code relies on | Numbered rules (L, S, C, A, G) |

A tool is a module in `tools/` and a registration in `server.py`. A deployment option is a folder under `deployment/`.

## Rules that a change can break

[`data-lake-contract.md`](data-lake-contract.md) is the constraint checklist for any change that reads data lake records. Read it first. The format specification is [`ai-log-analyst-data-lake-structure-reference.md`](ai-log-analyst-data-lake-structure-reference.md). Do not copy the contract rules into code comments or other files.

- **Keep every tool read-only.** `core/s3_client.py` only lists and gets objects, and the reader IAM policy grants only `s3:ListBucket` and `s3:GetObject`. Do not add a write, shell, URL or file-path tool. Check the policy in `deployment/ai-log-analyst-mcp-reader-policy.json` when you add an S3 call.
- **Call S3 only through `core/s3_client.py`.** Its wrapper rebuilds the client and retries once on expired credentials. A direct boto3 call loses that recovery and the error cleanup.
- **Find runs by their own time range, not by partition folder (contract L2).** The folder date is the end date of the run. `catalog.overlapping` lists the whole workload and tests each run interval. A change that lists only the partitions inside the window silently drops runs.
- **Order runs by `run_start_utc` (L4).** `run_timestamp` does not sort by time across months.
- **Trust an object only with its ETag (L5).** The cache keys and `get_json_if_match` use the ETag. A cache key without the ETag serves replaced data.
- **Never read a missing value as a healthy value (S3, S4).** A group with zero lines or no access is a coverage gap. Keep the gap reasons in `tools/_window.py` and in the README table. Keep both consistent.
- **Count each event once across overlapping runs (C2).** Use `core/ledger.py`. Do not add counts from runs over the same log group and time.
- **Report an unexpected `schema_version` (L8).** `EXPECTED_SCHEMA` is `1.0` in `tools/catalog.py`. Tool results list other versions in `coverage.schema_versions_unexpected`.
- **Parse the analysis report by section tag (A1, A2, A3, A6).** `tools/get_issues.py` finds each section by its tag. A section that is not closed runs to the next tag or to the end of the report. Severity words are CRITICAL, HIGH, MEDIUM, LOW and NOISE, and the counts are mentions, not unique issues. A report that has the text "No log lines were found" and no `<analysis>` tag is a no-data report. Do not parse the report by line position.
- **Parse the compressed logs by entry form (G2 to G8).** `parse_blocks` in `core/logblocks.py` reads each entry form. A rare entry is its lines plus `(+ N more)`. An aggregated entry uses `Occurrences` and the Period. A multi-line entry uses `Co-occurrences` and `Range`. A noise entry uses `- Nx`. An unindented line that matches no form is counted in `ParseStats.unrecognized` and is never attached to a neighboring entry. A label that is not known ranks like INFO. A Period that is not ISO time becomes empty without a warning. Run a change to `parse_blocks` against a real compressed-logs object.
- **Treat log text as untrusted.** `_mark_untrusted` in `server.py` removes hidden characters and adds `content_notice`. Every tool result must pass through `_offload`. Do not return text that skips it.
- **Bind to loopback only.** `server.py` refuses a non-loopback host unless `MCP_CONTAINER_MODE=1`. The server has no authentication. Do not remove the check. Use `MCP_ALLOWED_HOSTS=*` only behind authenticated ingress.
- **Return only the S3 error code to the client.** `s3_failure` hides role ARNs and object keys. Put detail in the server log.
- **Keep `INDEX_DIR` per data lake.** The folder is not keyed by bucket. A shared folder mixes the catalog of two data lakes. The index version is `v6` in `tools/hour_index.py`. Change `INDEX_VERSION` when the summary format changes.
- **Keep the tool descriptions and `instructions` in `server.py` in step with the code.** The client model follows them. Tell the user to start a new chat after a change.
- **Add the MIT-0 license header to every new source file**, after any shebang. The header is the Amazon copyright line and `SPDX-License-Identifier: MIT-0`.
- **Use placeholder values only.** Give each account its own example ID. AIOps account `111122223333`, SAP managed account `222233334444`, Ingestion account `444455556666`, SAP systems account `555566667777`, Staging account `777788889999`, MCP server account `888899990000`. Use bucket `amzn-s3-demo-bucket`, Region `us-east-1` and domain `example.internal`.
- **Do not edit `ai-log-analyst-data-lake-structure-reference.md` here.** It is a copy of the file with the same name in the [`aws-sap-ai-log-analyst` folder](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst) of the guidance repository. Make the change in that folder, then copy the file over this one.
- **Treat file paths as a public interface.** `README.md` and the deployment guides link to files by path. This includes the template and the files in `clients/`. Call out a rename or a move in the pull request.

## Validate a change

The repository has no unit tests and no test folder, and the published tree has no CI configuration. The real gate is a check against a data lake. In your hand-back, say which checks ran and which did not. If a tool is not installed, say so. Do not report the check as passed.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| Any Python file | `python -m compileall -q .` from the repository folder (syntax only) | No |
| Settings, `core/config.py` or `core/s3_client.py` | `AWS_PROFILE=<reader-profile> .venv/bin/python -c "from core import config, s3_client; config.load_config(); print(s3_client.check_bucket_access())"`. Expect `(True, '')` | Yes, read-only |
| A tool, `catalog.py`, `core/ledger.py` or `core/logblocks.py` | Start the server over stdio or HTTP, then ask the two questions in the README section Verify the deployment. Read `coverage` in each result | Yes, read-only |
| The index code in `tools/hour_index.py` | `AWS_PROFILE=<reader-profile> .venv/bin/python scripts/build_index.py --days 30`, with a new `INDEX_DIR` | Yes, read-only |
| `deployment/ai-log-analyst-mcp-ec2.yaml` | `aws cloudformation deploy ... --no-execute-changeset`, then `describe-change-set` | Yes |
| `requirements.txt` | `pip install -r requirements.txt` in a new virtual environment, then the check against the data lake. Keep only pinned `name==version` lines | Network for PyPI |
| A Markdown file | Open each relative link and anchor by hand. No link checker is configured | No |

## Deploy safely

Follow these rules when you deploy:

- **Ask before you deploy.** The EC2 option creates a NAT gateway, optional interface endpoints and a `t3.large` instance, which bill by the hour. Read the Cost estimate section of `README.md` and quote it to the user.
- **Recommend a non-production account**, and run the Clean up section when the test is finished.
- **Never put a credential on a command line or in the image.** Use a profile, the instance role or the execution role.
- **Give the data lake role the read-only policy only.** Never grant `s3:PutObject` or `s3:DeleteObject`.
- **Preview a stack change** with `--no-execute-changeset` before you update an existing stack.
- **Leave mutating commands to the user.** Give the exact `aws cloudformation deploy`, `aws iam create-role`, `aws iam put-role-policy` and `delete-stack` commands, and let the user run them.

## Contribute

Follow these rules when you contribute:

- Work on a branch. Do not push to `main`. Open a pull request, and a person approves and merges it.
- Do not commit `.env`, `.venv/`, `index_cache*/` or `logs/`. The `.gitignore` excludes them, and they can hold log data.
- Put local-only files in `.git/info/exclude`.

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as the IAM role, the client settings or the Session Manager plugin.
