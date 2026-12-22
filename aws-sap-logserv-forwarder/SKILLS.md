<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP LogServ Log Forwarder skill

> **Purpose.** Written for an **AI agent**. If you are reading it yourself, start with [`README.md`](README.md). Load this file to reason about the SAP LogServ forwarder. It covers what the forwarder is, when it fits, and how to turn a requirement into a correct, validated deployment.
>
> **Order of authority.** (1) The `Parameters` block of [`template.yaml`](template.yaml). (2) The matching section of [`README.md`](README.md). (3) The public documentation linked at the end of this file. (4) This file. Where a higher source and this file disagree, the higher source wins.
>
> **If you cannot read a source,** say so in the hand-back and name what you were unable to check. Never build a command or a parameter from memory.
>
> **Version.** Dated 2026-12-21.

## How to use this skill

Match the request, then read the section that the table names. You do not need to read this file from start to finish.

| The user asks | Section | Read |
|---------------|-------|------|
| What is this, and how does it work | [What it is](#what-it-is) | Knowledge |
| Is this the right tool for us | [When to use it](#when-to-use-it) | Knowledge |
| Deploy it for us | [Intake](#intake), then [Hand back](#hand-back) | Generator |
| Only some logs arrive, or none | [Troubleshoot](#troubleshoot) | Both |
| Change a filter or a setting | [Extend an existing deployment](#extend-an-existing-deployment) | Generator |
| Give another account read access | [Constraints that bite](#constraints-that-bite), then [Extend an existing deployment](#extend-an-existing-deployment) | Both |

Five rules always apply:

1. **Ground the request first.** Read [What it is](#what-it-is) before you answer.
2. **Check the fit before you recommend the sample.** Say when it is the wrong tool.
3. **Never invent a parameter, an environment variable or an API field.** Read `template.yaml`.
4. **Read the source, then review your result against the same source.**
5. **The authoritative gate is the CloudFormation change set.** `sam build` does not replace it, and the user runs it.

## What it is

The forwarder is one AWS Lambda function. It reads Amazon S3 event notifications from a cross-account Amazon Simple Queue Service (Amazon SQS) queue that SAP owns. Each notification names a LogServ file in the SAP Customer Landing Zone bucket.

The function checks the key, applies the category filters, decompresses `.json.gz` files and writes plain `.json` objects to a destination bucket in the Staging account. See the architecture and design sections of [`README.md`](README.md).

The next component is the [CloudWatch Ingestion connector](../aws-sap-logserv-cloudwatch-ingestion/README.md) in the Ingestion account. It reads the destination bucket through a reader role in the Staging account. Set `SourceBucketName` to the destination bucket name (stack output `DestBucketNameOutput`, or your existing bucket), `SourceRegion` to the Region and `SourcePrefix` to `logserv`.

The stack also creates an AWS Identity and Access Management (IAM) execution role, a dead-letter queue and three alarms. It can create the destination bucket with versioning, SSE-S3 encryption and a lifecycle rule.

## Constraints that bite

Each item gives the constraint, the symptom and the fix.

- **Two-step first deployment.** CloudFormation checks cross-account queue access before it creates the role. A single run on a new stack is rejected. The fix is run 1 with `EnableSQSTrigger=false CreateDestBucket=false`, then run 2 with both `true`.
- **Stopping after run 1.** The stack is healthy and forwards nothing, because no event source mapping exists. The fix is run 2.
- **Queue Region.** The template builds the queue ARN from the deployment Region, `SourceAwsAccountId` and `SourceSqsQueueName`. A queue in another Region cannot be reached.
- **`DestPrefix` and key families.** The code adds `DestPrefix` to `logserv/`, `AWSLogs/` and `fwaas/` keys unless the key already starts with it. The connector `SourcePrefix` equals `DestPrefix` without the trailing slash.
- **`Decompress=false`.** The forwarder then stores `.json.gz` objects, and the CloudWatch Ingestion connector reads them as gzip files. The function logs a warning at start when the value is `false`.
- **Existing destination bucket.** With `CreateDestBucket=false` the stack creates no bucket policy. `AllowedPrincipalArns` and `AccessLogBucketName` have no effect.
- **Source allowlist.** `SourceBucketName` pins the source. A mismatch rejects the event with a warning. A blank value turns pinning off.
- **Filters.** `IncludeCategories` drops every category that is not listed. `ExcludeSubcategories` drops a subcategory in any category. `AWSLogs/` and `fwaas/` keys ignore both and follow `ForwardAWSLogs` and `ForwardFwaasLogs`.
- **fwaas files.** The forwarder sees them only when SAP publishes the `fwaas/` prefix to the queue. Ask SAP to add it.
- **Size limits.** A file larger than `MaxFileSizeMB` is skipped. The function has 512 MB of memory, and the README sets the practical limit at less than about 400 MB.
- **Skipped without retry.** An oversized object and a corrupt gzip file are logged and counted as filtered. They do not return to the queue.
- **Write once.** A conditional write keeps the first copy of a key. A source file that SAP rewrites under the same key is not updated in the destination.
- **Encryption.** The role has no KMS permission. See the "Use a customer-managed KMS key" section of the README before you change the bucket encryption.

## When to use it

The forwarder fits a RISE with SAP landscape where LogServ is enabled. SAP must have granted the Staging account access to the SAP LogServ Amazon S3 bucket and Amazon SQS queue. It suits teams that want filtered, decompressed logs in their own bucket. The CloudWatch Ingestion connector, Amazon Athena and Amazon OpenSearch Service can read those logs.

It does not fit in these cases:

- SAP has not granted queue and bucket access. Ask SAP first. The README names the service request.
- The function must run inside a VPC. The template has no `VpcConfig`. The README lists the endpoints that a change needs.
- Sustained volume is high enough that a container costs less. The README gives the signals in the "Analyze the Lambda cost" section.

## Intake

Ask in the customer's words. Translate to parameters yourself. Each tier has a default and a flag in the hand-back.

**Required.** The result is wrong on a guess. Ask, offer options, and proceed without an answer only if the user says so. Mark the part 🔴.

- Ask whether this is the first deployment of this stack in this account and Region. The answer decides the two-step path.
- Ask for the names of the SAP LogServ Amazon S3 bucket and Amazon SQS queue. Ask for the SAP managed account ID. SAP gave these values to the user (`SourceBucketName`, `SourceSqsQueueName`, `SourceAwsAccountId`).
- Ask which bucket receives the logs and whether it exists already (`DestBucketName`, `CreateDestBucket`).
- Ask whether the deployment Region is the Region of the SAP queue.

**Important.** A safe default exists. Ask once. Then use the default and mark the part 🟡.

- Log categories to forward (`IncludeCategories`, `ExcludeSubcategories`). Default: all.
- Need for VPC Flow Logs, load balancer, WAF and firewall logs (`ForwardAWSLogs`, `ForwardFwaasLogs`). Default: both `true`.
- Roles in other accounts that read the destination bucket (`AllowedPrincipalArns`). The reader role of the CloudWatch Ingestion connector is in the Staging account and needs no entry. Default: none.
- Destination of alarm notifications (`AlarmNotificationTopicArn`). Default: no notification.
- Log retention (`RetentionDays`). Default: 365.
- Name suffix for more than one stack (`Environment`). Default: blank.

**Good to have.** A safe default exists. Do not press. Apply the default and mark the part 🟢.

- `MaxFileSizeMB`. Default: 50.
- `BatchSize`. Default: 10. `BatchWindow`. Default: 5.
- `ReservedConcurrency`. Default: 50.
- `Decompress`. Default: `true`.
- `LogLevel`. Default: `INFO`.
- `EmitMetrics`. Default: `false`.
- `DestPrefix`. Default: `logserv/`.
- `AccessLogBucketName`. Default: blank.

## Choose the deployment option

The following table maps each need to the deployment option:

| If the user needs | Use |
|-------------------|-----|
| A new stack and a new bucket | `deploy.sh --region <region> --profile <profile>`, or the two manual runs |
| A new stack and an existing bucket | The two manual runs with `CreateDestBucket=false` in both |
| A change to an existing stack | One `sam deploy` after `sam build`, with the change set reviewed |
| More than one stack in one account | A distinct `Environment` value for each stack |

## Assembly order

Read the page in the second column before you write the part in the third column.

| Step | Read first | Produces | Depends on |
|------|------------|----------|------------|
| 1 | Prerequisites in `README.md` | Confirmation that SAP granted access | None |
| 2 | `Parameters` in `template.yaml` | The four required values | Step 1 |
| 3 | "Filter the logs" in `README.md` | `IncludeCategories`, `ExcludeSubcategories`, the two forward switches | Step 2 |
| 4 | Parameters table in `README.md` | Optional values | Step 2 |
| 5 | Deployment in `README.md` | The run 1 and run 2 commands, or the update command | Steps 2 to 4 |

## Constraint checklist

**Accepted by CloudFormation.**

- [ ] The four required values are set and none is blank.
- [ ] The bucket name is unique, or `CreateDestBucket=false` names an existing bucket.
- [ ] Each `AllowedPrincipalArns` entry is a role or user ARN, not an account root.
- [ ] The stack name and `Environment` do not collide with another stack in the account and Region.
- [ ] The command includes `CAPABILITY_NAMED_IAM`.

**Does what the user meant.**

- [ ] Run 2 happened, so the event source mapping exists.
- [ ] `DestPrefix` is `logserv/`, or the user sets the connector `SourcePrefix` to the same value without the trailing slash.
- [ ] The category names are lowercase and match the README category tables.
- [ ] SAP publishes the `fwaas/` prefix, if the user wants firewall logs.
- [ ] A bucket that exists already has its own policy for cross-account readers.

**Checked afterward against the real state.**

- [ ] The user ran `aws lambda list-event-source-mappings` for the function and sees state `Enabled`.
- [ ] The Lambda log shows `Batch complete` with `processed` greater than zero.
- [ ] The destination bucket holds objects under `logserv/<category>/<subcategory>/`.

## Validate

Creating or changing billable resources belongs to the user. Give the exact command, say what to review in the output, and ask the user to send back the error if it fails.

```bash
sam build
sam deploy --region us-east-1 --parameter-overrides EnableSQSTrigger=false CreateDestBucket=false
```

Review the change set that `sam deploy` shows. The repository sets `confirm_changeset = true`. Run 2 uses the same command with both values set to `true`. `deploy.sh` runs both runs without a review.

Read-only commands are different. You can run `sam build`, and `describe`, `list` and `get` calls when the user has set up the profile.

## Hand back

Deliver all five items:

1. **The result**: the parameter set, the commands or the diff, with the checks that ran.
2. **The deployment option and why.**
3. **The residual manual steps** that no template can do. These are the SAP access grant and the request to add `fwaas/` to the notification configuration. They also include the second deployment run, the SNS subscription for alarms and the read policy on an existing bucket.
4. **The flag report**: every default or assumption, with the part it affects, marked 🔴, 🟡 or 🟢.
5. **What cannot be observed here**, and why. For example, the content of the SAP queue and bucket.

## Troubleshoot

Work through the causes in this order. Ask for the evidence in the second column. The user runs every command and pastes the result.

| Symptom | Ask for | Likely cause, most likely first |
|---------|---------|---------------------------------|
| The first `sam deploy` is rejected before any resource exists | The error text | Single run on a new stack. Use the two-step path |
| The stack is healthy and the bucket stays empty | `aws lambda list-event-source-mappings` for the function | Run 2 did not happen. Then no SAP access. Then Region mismatch |
| The mapping is `Enabled` and no objects arrive | Lambda log lines `Batch complete`, `Rejected invalid S3 key`, `Rejected S3 event` | Source bucket mismatch. Filter drops the category. Key does not match the pattern |
| One category is missing | `IncludeCategories` value, and a key from the source bucket | Category name not lowercase or not listed. `ExcludeSubcategories` match |
| `fwaas/` files are missing | A source key under `fwaas/` and the queue message count | SAP does not publish the prefix. `ForwardFwaasLogs=false` |
| Log says `Skipping object, permanent processing failure` | The key and the object size | Object larger than `MaxFileSizeMB`, or corrupt gzip |
| Timeouts or throttle alarm | `BatchSize`, `ReservedConcurrency`, the file sizes | Large batch of large files. Function timeout is 300 seconds |
| `deploy.sh` runs a single update on a failed stack | `aws cloudformation describe-stacks` status | The script treats any existing stack as an update, including a failed create |
| Users cannot read `logserv/` objects | The bucket policy and `DestPrefix` | Existing bucket without a policy. Custom `DestPrefix` |

Set `LogLevel` to `DEBUG` to see `Filtered out` lines. Report the finding in the customer's terms, name the section, and propose the fix as a minimal diff.

## Extend an existing deployment

Follow these steps to change a deployment that exists:

1. Read the existing configuration and follow its names and conventions.
2. Run only the intake questions that the change needs.
3. Check how the change interacts with what exists, for example `CreateDestBucket` on a stack that owns the bucket.
4. Hand back a minimal diff, the affected sections and the flag report.

If the sample cannot do what the user asks, say so and name what can.

## Worked example

> *We run SAP with RISE with SAP. SAP gave us a bucket and a queue. We want the HANA and Linux logs in our own bucket, and our analytics role must read them.*

**Translate.** `IncludeCategories=hana,linux`. The analytics role goes into `AllowedPrincipalArns`. The bucket is new, so `CreateDestBucket=true`.

**Intake.** The user gives the bucket name, the queue name and the SAP managed account ID (🔴 answered). The Region is `us-east-1` and matches the queue. No alarm topic (🟡 default). Everything else uses defaults (🟢).

**Assemble.** Step 2 sets the four required values. Step 3 sets the category filter. Step 5 gives the two-step commands, because the stack is new.

**Constraint check.** `DestPrefix` stays `logserv/`, so the read scope covers the logs. The AWS infrastructure and firewall switches stay `true`, and the user confirms SAP publishes `fwaas/`.

**Hand back.** The commands with the change set to review. The manual steps are the run 2 command and the SNS subscription. The flags are the missing alarm topic and the assumed Region. SAP queue content is not observable here.

## Quick-reference facts

The following table lists the key facts:

| Fact | Value |
|------|-------|
| Runtime and architecture | Python 3.12, arm64 |
| Function timeout and memory | 300 seconds, 512 MB |
| Default `DestPrefix` | `logserv/` |
| Key patterns accepted | `logserv/<category>/<subcategory>/...`, `AWSLogs/<12-digit account>/...`, `fwaas/<subcategory>/...` |
| Destination key | `.gz` removed when `Decompress=true`. All keys gain the value of `DestPrefix` (default `logserv/`) unless they already start with it |
| Default `MaxFileSizeMB`, decompressed limit | 50, the smaller of ten times `MaxFileSizeMB` and 150 |
| Default batch size, window | 10 messages, 5 seconds |
| Default reserved concurrency | 50 |
| Dead-letter queue retention | 1209600 seconds (14 days) |
| DLQ alarm | One or more visible messages in 5 minutes |
| Error alarm | 10 or more errors in each of 2 consecutive periods of 5 minutes |
| Throttle alarm | 5 or more throttles in 5 minutes |
| Metrics namespace | `SAP/LogServ`, when `EmitMetrics=true` |
| Retention default | 365 days. Transition to Intelligent-Tiering at 30 days |
| Required capabilities | `CAPABILITY_IAM`, `CAPABILITY_NAMED_IAM` |

## Authoritative references

Use the following sources:

- AWS SAM CLI: https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html
- Lambda with Amazon SQS and partial batch responses: https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-errorhandling.html
- Amazon S3 conditional writes: https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html
- This repository: [`README.md`](README.md), [`AGENTS.md`](AGENTS.md)

## Revision history

The following table lists the changes to this file:

| Date | Change |
|------|--------|
| 2026-11-25 | First draft. |
| 2026-12-21 | Aligned names, connector hand-off values and key-prefix behavior with the other components. |
