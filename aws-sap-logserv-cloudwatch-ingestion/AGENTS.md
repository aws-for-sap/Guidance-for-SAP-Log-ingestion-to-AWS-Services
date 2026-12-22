<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> Written for an AI agent that works in a local clone of this repository. The agent changes a file, validates a change, or deploys the connector to test it. For the domain knowledge and the workflow that turns a requirement into a deployment, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md).

The CloudWatch Ingestion connector (the connector) runs in the Ingestion account. In the recommended pattern, it reads the Destination bucket in the Staging account.

## Find your way around

The following table lists the files and folders of this repository:

| Path | Contains | Organized by |
|------|----------|--------------|
| `logserv_cw_connector.py` | Command-line entry point, run modes, cursor and lock flow | One file |
| `connector/` | Modules: `config`, `routing`, `enumerate`, `process`, `batching`, `writer`, `cursor`, `lock`, `cw_filter`, `clients`, `summary`, `run_log`, `runtime_budget`, `handler` (Lambda entry) | One module for each step of the pipeline |
| `logserv_cw_connector_log_group_naming_rules.yaml` | Routing rules from source folder to log group | `groups:` keyed by `<clz_dir>/<clz_subdir>` |
| `logserv_config_sample.yaml` | Annotated sample configuration | One block for each config section |
| `deployment/logserv-cw-connector-ec2.yaml` | CloudFormation template for the EC2 deployment, with the AWS Identity and Access Management (IAM) instance role | Parameters, resources, outputs |
| `run_logserv_connector_INGEST_LATEST_LOGS.sh`, `sample-crontab.txt` | Wrapper script and cron schedule for scheduled runs | One file each |

A log group is a result of the routing rules and the record content. Do not look for a folder that matches a log group.

## Rules that a change can break

[`README.md`](README.md) is the contract. These rules are the ones that a change is most likely to break without an error.

- **Follow the mode ladder.** `--mode` accepts `dry-run` (default), `preview` and `live`. Run `dry-run`, then `preview`, on the same window before any `live` run. Only `live` writes to CloudWatch Logs.
- **`--reset-cursor` deletes cursors in every mode, including `dry-run`.** The deletion happens before the run starts. Never add it to a check.
- **The cursor advances only when `--mode live` and `--continue` are both set**, and `--max-files` and `--max-records` are not set. A `live` run without `--continue` writes events and saves no cursor. The next run writes them again.
- **Run one writer for each source.** The S3 lock object is the only guard across hosts. A lock that is not refreshed for 1200 seconds is taken over. `dry-run`, `preview` and `--process-file` take no lock.
- **Records older than their log group are skipped.** The cursor moves past them. After someone deletes a `/sap-logserv/` log group, the connector creates it again and drops the older records. Do not delete log groups to test.
- **A rename of a `log_name` in the rules file creates a new log group.** The connector does not move the events that it already wrote.
- **The window start limits catch-up.** The wrapper starts at yesterday 00:00 UTC. The connector skips files before the start and records older than 14 days. A longer outage needs a manual run with an earlier start.
- **Keep the exit codes.** `0` also means that another run holds the lock. `3` means the time limit and `5` means a lost lock or cursor conflict. Neither is a failure. Keep `pipefail` and `PIPESTATUS` in the wrapper.
- **A change of `source.bucket` or `source.prefix` invalidates the cursor.** The next `--continue` run stops with `Source path changed`.
- **Config is written once.** The stack writes `logserv_config.yaml` at first boot. A stack update does not change it. The `ReapplyConfigCommand` output overwrites it.
- **Keep LF line endings** in the wrapper script, as `.gitattributes` requires. The cron job line must not start with `sudo`.
- **Add the MIT-0 license header to every new source file**, after any shebang. The header is the Amazon copyright line and `SPDX-License-Identifier: MIT-0`.
- **Use placeholder values only**: AIOps account `111122223333`, SAP managed account `222233334444`, Ingestion account `444455556666`, SAP systems account `555566667777`, Staging account `777788889999`, any other account as a `<name-account-id>` token, bucket `amzn-s3-demo-bucket`, Region `us-east-1`, domain `example.internal`, CIDR `10.0.0.0/16`.
- **Treat file paths as a public interface.** `README.md` links to the template, the sample config and the rules file by path. Call out a rename or a move in the pull request.

## Validate a change

The repository has unit tests in `tests/` that use only the Python standard library. Run them from the repository root with `python -m unittest`. They need no AWS credentials. There is no linter configuration and no CI file. The real gate is a `dry-run` on a short window, then `preview`. Both read the source bucket (the Destination bucket) and call `DescribeLogGroups`. In window mode they also write one run log to the workspace bucket.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| Python in `connector/` or the entry point | `python logserv_cw_connector.py --config logserv_config.yaml --start-datetime <YYYY-MM-DDTHH:MM> --end-datetime <YYYY-MM-DDTHH:MM> --mode dry-run`, with a 2-hour window | Yes, S3 read, `logs:DescribeLogGroups`, workspace write |
| Output format or batching | The same command with `--mode preview` and `--max-files 5` | Yes |
| Routing rules file | `--mode dry-run`. Read the `Unmapped groups` and `Records skipped` lines and the log group table | Yes |
| Config handling | `--mode dry-run`. The connector validates the whole config file before it starts | Yes |
| Lambda entry (`connector/handler.py`) | Ask the user to invoke it on a test function. The handler always runs `live` | Yes |
| CloudFormation template, existing stack | `aws cloudformation deploy --template-file deployment/logserv-cw-connector-ec2.yaml --stack-name <stack> --capabilities CAPABILITY_IAM --no-execute-changeset`, then review the change set | Yes, read-only |
| Wrapper script or cron file | Ask the user to run the wrapper once on a test instance | Yes |

Say which checks ran and which did not. If Python 3.11 or later or the AWS Command Line Interface (AWS CLI) is not installed, say so. Do not report the check as passed.

## Deploy safely

Follow these rules when you deploy or run the connector:

- **Ask before you deploy or run `live`.** The stack creates a NAT gateway, a public IPv4 address, an EC2 instance and optional VPC Flow Logs. The connector adds CloudWatch Logs ingestion. Quote the Cost estimate section of `README.md`.
- **Recommend a non-production account.** Run the Clean up section of `README.md` when the test ends.
- **Run `dry-run` first.** The repository has no separate precheck script.
- **Keep secrets out of files.** The connector uses the IAM instance role and AWS Security Token Service (AWS STS). Put role ARNs in `source.role_arn` and `cloudwatch.role_arn`, never keys.
- **Review a change to an existing stack** with the change set command in the preceding table.
- **Leave mutating commands to the user.** This covers `--mode live`, `--reset-cursor`, `aws cloudformation deploy`, `delete-stack`, `aws s3 rm` and `aws logs delete-log-group`.

## Contribute

Follow these rules when you contribute:

- Work on a branch. Do not push to `main`. Open a pull request, and a person approves and merges it.
- Open an issue first for significant work.
- Fill in the pull request template if the repository has one.

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as a `live` run, a role trust policy or a crontab change.
