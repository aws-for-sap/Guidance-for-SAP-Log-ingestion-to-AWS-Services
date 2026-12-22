<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> **Purpose.** Written for an AI agent that works in a local clone of this repository. The agent changes a file, validates a change, or deploys the forwarder to test it. For domain knowledge and intake questions, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md). Where this file and `template.yaml` disagree, `template.yaml` wins.

## Find your way around

The repository is one AWS SAM application. The following table maps every top-level path.

| Path | Contains | Organized by |
|------|----------|--------------|
| `template.yaml` | Parameters, conditions, AWS Identity and Access Management (IAM) role, Lambda function, Amazon Simple Queue Service (Amazon SQS) event source mapping, destination bucket, dead-letter queue, three alarms | One SAM template |
| `lambda/aws_sap_logserv_forwarder/lambda_function.py` | The only function source. Handler `lambda_function.lambda_handler` | Functions: parse, validate key, filter, process file |
| `deploy.sh` | Wrapper that detects a new stack and runs the two-step first deployment | Bash script |
| `samconfig.toml` | Default SAM build and deploy settings with blank values | One `default` environment |
| `README.md` | Overview, deployment, parameters, configuration, verification, troubleshooting, design decisions, security, monitoring, cost, clean up | Sections |
| `LICENSE` | MIT-0 license text | Single file |
| `.gitignore` | Files that Git ignores, such as local `samconfig-<name>.toml` files | Single file |
| `.gitattributes` | Line ending rules for text files | Single file |
| `architecture.png` | Architecture diagram image that `README.md` shows | Single file |
| `architecture.drawio` | Architecture diagram source | Single file |
| `architecture.svg` | Architecture diagram in SVG format | Single file |
| `architecture.tsx` | Scene file that generates the architecture diagram | Single file |

The repository has a `tests/` folder with standard library unit tests, no `docs/` folder and no `requirements.txt`. The function uses the `boto3` that the Python 3.12 runtime provides. A log category is a filter value in `lambda_function.py`, not a folder.

## Rules that a change can break

The following rules come from `template.yaml`, `lambda_function.py` and `deploy.sh`. Each one fails without a clear error.

- **The first deployment to a new account takes two `sam deploy` runs.** Run 1 sets `EnableSQSTrigger=false` and `CreateDestBucket=false`. Run 2 sets both to `true`. After run 1 the stack looks healthy and forwards nothing.
- **`deploy.sh` forces `CreateDestBucket=true` in run 2.** For an existing destination bucket, deploy by hand with `CreateDestBucket=false` in both runs.
- **Do not set `CreateDestBucket=false` on a stack that created the bucket.** The bucket has `DeletionPolicy: Retain` and stays. The bucket policy has no such setting and is deleted, so the TLS rules and `AllowedPrincipalArns` access are lost.
- **`AllowedPrincipalArns` and `AccessLogBucketName` act only on a bucket that the stack creates.**
- **The CloudWatch Ingestion connector reads the destination bucket through a reader role.** The connector runs in the Ingestion account. The reader role is in the Staging account and trusts the instance role of the connector. The stack does not create this role.
- **`DestPrefix` applies to every key.** The code adds the prefix to `logserv/`, `AWSLogs/` and `fwaas/` keys unless the key already starts with it. The connector `SourcePrefix` equals `DestPrefix` without the trailing slash.
- **`Decompress=false` stores `.json.gz` objects.** The CloudWatch Ingestion connector reads them as gzip files. The function logs a warning at start when the value is `false`.
- **`SourceBucketName` is the read scope and the source allowlist.** A blank value disables pinning and writes only a log warning. The four required values default to blank, and nothing blocks a deployment that leaves them blank. They are `DestBucketName`, `SourceBucketName`, `SourceSqsQueueName` and `SourceAwsAccountId`.
- **Filters drop files without an error.** Category and subcategory are lowercase path segments. A key that fails the key pattern is logged as a warning and its message is deleted.
- **Permanent failures are skipped and not retried.** These are an oversized object and a corrupt gzip file. Keep the per-record `try`, `ReportBatchItemFailures`, the real `ContentLength` check, the conditional write `IfNoneMatch="*"` and `_sanitize_for_log`.
- **The module reads `DEST_BUCKET_NAME` when it loads.** An import or test without this variable fails with `KeyError`.
- **A new setting needs three edits.** Add the parameter and the `Environment.Variables` entry in `template.yaml`, then the README parameter table. `SKIP_IF_EXISTS`, `SOURCE_BUCKET_ALLOWLIST` and `MAX_DECOMPRESSED_SIZE_MB` are read by the code and have no template entry.
- **Names depend on `Environment`.** Two stacks in one account and Region with the same value collide on the role, function, queue and alarm names. The named role needs `CAPABILITY_NAMED_IAM`.
- **The role has no KMS permission.** A change to bucket encryption must add one. See the "Use a customer-managed KMS key" section of `README.md`.
- **Keep `samconfig.toml` blank.** It is committed. Put real values in `samconfig-<name>.toml`, which `.gitignore` excludes.
- **Add the MIT-0 license header to every new source file**, after any shebang. The header is the Amazon copyright line and `SPDX-License-Identifier: MIT-0`.
- **Use placeholder values only**: AIOps account `111122223333`, SAP managed account `222233334444`, Ingestion account `444455556666`, SAP systems account `555566667777`, Staging account `777788889999`, bucket `amzn-s3-demo-bucket`, Region `us-east-1`, domain `example.internal`, CIDR `10.0.0.0/16`. Use a token only for an account that is none of these five.
- **Treat file paths as a public interface.** Call out a rename or a move in the pull request.

## Validate a change

This repository has unit tests for the key check, the destination key and the decompression limit. Run the checks that match what you changed. In your hand-back, say which checks ran and which did not. If a tool is not installed, say so. Do not report the check as passed.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| `lambda_function.py` | `python -m unittest discover -s tests` | No |
| `lambda_function.py` or `template.yaml` | `sam build`, then read the diff against the rules in this file | No |
| `deploy.sh` | `./deploy.sh --help` prints usage and changes nothing | No |
| `template.yaml` on an existing stack | `sam deploy` with the default `confirm_changeset = true`. The user reviews the change set and answers | Yes |
| `README.md` | Check each parameter against the `Parameters` block of `template.yaml` | No |

`deploy.sh` uses `--no-confirm-changeset` and applies a change without review. The user runs `deploy.sh`, not the agent.

## Deploy safely

Follow these rules before any deployment:

- **Ask before you deploy.** The stack has no resource that bills by the hour. Cost grows with log volume and storage. `README.md` estimates about 27 to 39 USD in the first month and 110 to 120 USD each month at steady state, with metrics off.
- **Recommend a non-production account.** The SAP LogServ Amazon SQS queue and S3 bucket belong to SAP, and access must exist first. See Prerequisites in `README.md`.
- **No precheck script exists.** Read the `Parameters` block and confirm the four required values with the user.
- **Cleanup is manual.** The destination bucket has `DeletionPolicy: Retain` and versioning. Deleting the stack leaves the bucket and its objects. The "Clean up" section of `README.md` describes the manual removal.
- **Mutating commands stay with the user.** This covers `sam deploy`, `deploy.sh` and any stack or bucket change. Give the exact command and the parameters.

## Contribute

Follow this rule when you change the repository:

- Work on a branch. Do not commit to the default branch. A person approves and merges.

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as the second deployment run or an SAP request.
5. The next step: set the following values in the [CloudWatch Ingestion connector](../aws-sap-logserv-cloudwatch-ingestion/README.md). `SourceBucketName` is the destination bucket name (stack output `DestBucketNameOutput`, or your existing bucket). `SourceRegion` is the Region. `SourcePrefix` is `logserv`.
