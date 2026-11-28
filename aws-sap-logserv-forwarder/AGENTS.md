<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> **Purpose.** Written for an **AI agent working in a local clone** of this repository: changing a file, validating a change, or deploying the forwarder to test it. For domain knowledge and intake questions, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md). Where this file and `template.yaml` disagree, `template.yaml` wins.

## Find your way around

The repository is one AWS SAM application. The following table maps every top-level path.

| Path | Contains | Organized by |
|------|----------|--------------|
| `template.yaml` | Parameters, conditions, IAM role, Lambda function, SQS event source mapping, destination bucket, dead-letter queue, three alarms | One SAM template |
| `lambda/aws_sap_logserv_forwarder/lambda_function.py` | The only function source. Handler `lambda_function.lambda_handler` | Functions: parse, validate key, filter, process file |
| `deploy.sh` | Wrapper that detects a new stack and runs the two-step first deployment | Bash script |
| `samconfig.toml` | Default SAM build and deploy settings with blank values | One `default` environment |
| `README.md` | Parameters, design decisions, security, cost | Sections |
| `architecture.drawio` | Architecture diagram source | Single file |

The repository has no test folder, no `docs/` folder and no `requirements.txt`. The function uses the `boto3` that the Python 3.12 runtime provides. A log category is a filter value in `lambda_function.py`, not a folder.

## Rules that a change often breaks

The following rules come from `template.yaml`, `lambda_function.py` and `deploy.sh`. Each one fails without a clear error.

- **The first deployment to a new account takes two `sam deploy` runs.** Run 1 sets `EnableSQSTrigger=false` and `CreateDestBucket=false`. Run 2 sets both to `true`. After run 1 the stack looks healthy and forwards nothing.
- **`deploy.sh` forces `CreateDestBucket=true` in run 2.** For an existing destination bucket, deploy by hand with `CreateDestBucket=false` in both runs.
- **Do not set `CreateDestBucket=false` on a stack that created the bucket.** The bucket has `DeletionPolicy: Retain` and stays. The bucket policy has no such setting and is deleted, so the TLS rules and `AllowedPrincipalArns` access are lost.
- **`AllowedPrincipalArns` and `AccessLogBucketName` act only on a bucket that the stack creates.**
- **`DestPrefix` does not apply to `logserv/` keys.** The code adds the prefix only to keys that do not start with `logserv/`. The bucket policy limits `AllowedPrincipalArns` reads to `DestPrefix`. A custom `DestPrefix` therefore puts the main logs outside that read scope.
- **`SourceBucketName` is the read scope and the source allowlist.** A blank value disables pinning and writes only a log warning. The five required values default to blank, and nothing blocks a deployment that leaves them blank.
- **Filters drop files without an error.** Category and subcategory are lowercase path segments. A key that fails the key pattern is logged as a warning and its message is deleted.
- **Permanent failures are skipped and not retried.** These are an oversized object and a corrupt gzip file. Keep the per-record `try`, `ReportBatchItemFailures`, the real `ContentLength` check, the conditional write `IfNoneMatch="*"` and `_sanitize_for_log`.
- **The module reads `DEST_BUCKET_NAME` when it loads.** An import or test without this variable fails with `KeyError`.
- **A new setting needs three edits.** Add the parameter and the `Environment.Variables` entry in `template.yaml`, then the README parameter table. `SKIP_IF_EXISTS`, `SOURCE_BUCKET_ALLOWLIST` and `MAX_DECOMPRESSED_SIZE_MB` are read by the code and have no template entry.
- **Names depend on `Environment`.** Two stacks in one account and Region with the same value collide on the role, function, queue and alarm names. The named role needs `CAPABILITY_NAMED_IAM`.
- **The role has no KMS permission.** A change to bucket encryption must add one. See the KMS section of `README.md`.
- **Keep `samconfig.toml` blank.** It is committed. Put real values in `samconfig-<name>.toml`, which `.gitignore` excludes.
- **Put the copyright line and `SPDX-License-Identifier: MIT-0` in every source file**, after any shebang, and in `README.md`.
- **Use placeholder values only**: account `111122223333`, bucket `amzn-s3-demo-bucket`, Region `us-east-1`, domain `example.internal`. Write no internal host name, account ID, ticket ID or alias in any file, commit message or merge request.
- **Treat file paths as a public interface.** Call out a rename or a move in the merge request.

## Validate a change

This repository has no automated tests. Run the checks that match what you changed. In your hand-back, say which checks ran and which did not. If a tool is not installed, say so. Do not report the check as passed.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| `lambda_function.py` or `template.yaml` | `sam build`, then read the diff against the rules in this file | No |
| `deploy.sh` | `./deploy.sh --help` prints usage and changes nothing | No |
| `template.yaml` on an existing stack | `sam deploy` with the default `confirm_changeset = true`. The user reviews the change set and answers | Yes |
| `README.md` | Check each parameter against the `Parameters` block of `template.yaml` | No |
| Any file, before a merge request | `python scripts/sanitization_scan.py .` from the repository folder. Expect exit code 0 and `Findings: 0`. The user sets `SANITIZE_RULES` to the internal rules file. Without it the scan skips the internal link and host name checks and prints a notice. Add `sanitize-ignore` to a line only for a confirmed false positive | No |

`deploy.sh` uses `--no-confirm-changeset` and applies a change without review. The user runs `deploy.sh`, not the agent.

## Deploy safely

- **Ask before you deploy.** The stack has no resource that bills by the hour. Cost grows with log volume and storage. `README.md` estimates about 27 to 39 USD in the first month and 110 to 120 USD each month at steady state, with metrics off.
- **Recommend a non-production account.** The source queue and bucket belong to SAP, and access must exist first. See Prerequisites in `README.md`.
- **No precheck script exists.** Read the `Parameters` block and confirm the five required values with the user.
- **Cleanup is manual.** The destination bucket has `DeletionPolicy: Retain` and versioning. Deleting the stack leaves the bucket and its objects. `README.md` has no cleanup section.
- **Mutating commands stay with the user.** This covers `sam deploy`, `deploy.sh` and any stack or bucket change. Give the exact command and the parameters.

## Contribute

- Work on a branch. Do not commit to the default branch. A person approves and merges.
- Keep ticket IDs out of commit messages and merge requests.

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as the second deployment run or an SAP request.
