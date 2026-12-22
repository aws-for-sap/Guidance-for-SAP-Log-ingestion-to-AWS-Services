<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP LogServ Log Forwarder

> **Important:** This sample code is a non-production reference implementation. It is for demonstration and evaluation. It is not intended for production use without your own review, testing and security assessment. Before you use it with production workloads, review the AWS Identity and Access Management (IAM) policies, the encryption settings and the network controls. See [Notices](#notices).

## Overview

RISE with SAP LogServ is an SAP Enterprise Cloud Services (SAP ECS) service for collection, storage, forwarding and access of logs. It centralizes logs from all systems, applications, and SAP ECS services that a RISE with SAP customer uses. The SAP LogServ architecture has the following parts:

- **Data Landing Zone (DLZ)**: Collection and pre-processing of logs
- **Customer Landing Zone (CLZ)**: An isolated data lake for each customer with the following components:
  - Customer Gateway Server (CGS): An intermediary forwarder
  - Object Store: Amazon Simple Storage Service (Amazon S3) for log storage with retention policies
  - Event Notifications: Amazon Simple Queue Service (Amazon SQS) notifies on new objects

The log format is **TCP JSON compressed (json.gz)**. These are gzip-compressed NDJSON files.

The forwarder is a high-throughput AWS Lambda function. It reads SAP LogServ log files from a cross-account Amazon SQS queue and decompresses the gzipped Newline-Delimited JSON (NDJSON) files. It applies category-based filtering and copies the qualifying files to a destination Amazon S3 bucket.

This folder is a component of the [Guidance for SAP Log ingestion to AWS Services](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services) repository. The forwarder copies SAP LogServ files to the destination bucket in the Staging account. The [CloudWatch Ingestion connector](../aws-sap-logserv-cloudwatch-ingestion/README.md) in the Ingestion account then reads the copies.

### Log categories and data sources

SAP LogServ groups logs into categories and subcategories. The following sections list the categories and the source of each category.

#### Infrastructure logs

The following table lists the infrastructure log categories:

| Category      | Subcategories                                                    | Source |
|---------------|------------------------------------------------------------------|--------|
| linux         | messages, localmessages, warn, sudolog, cron, linux_secure, lastlog, who, slapd, pacemaker, proxy | /var/log/* |
| dns           | binddns                                                           | /var/log/named/*.log |
| windows       | WinEventLog:Application, WinEventLog:System, WinEventLog:Security | Windows Event Log |

#### Application logs

In the following table, `<SID>` is the SAP System Identifier (SID), the unique three-character code that SAP assigns to each SAP instance.

| Category       | Subcategories                                                    | Source |
|---------------|------------------------------------------------------------------|--------|
| abap          | workprocess, dispatcher, transport, icm, gateway, event, sapstartsrv, messageserver, enqueueserver | /usr/sap/\<SID\>/D\<Inst\>/work |
| hana          | hanaaudit, tracelogs                                             | /var/log/hana, /usr/sap/*/HDB*/*/trace |
| java          | deploy_traces, jsmon_traces, jstart_traces, java_server_traces, icm_traces, security, traces_logs | /usr/sap/*/J*/work |
| webdispatcher | process, icm, sapstartsrv, accesslog, devicm                     | /usr/sap/\<SID\>/W\<Inst\>/work |
| sap           | saphostexec, saprouter, sapstartsrv                              | /usr/sap/* |
| scc           | audit, tracelogs                                                 | /opt/sap/scc/log |
| bobj_bi       | BI-IPS, webapp, tomcat                                           | /usr/sap/\<SID\>/SBO/sap_bobj/logging |
| sybase        | install                                                          | /sybase/\<SID\>/ASE-*/install |

> **Note:** The key check of the forwarder accepts letters, digits and underscores in the category name. It also accepts hyphens, dots and colons in the subcategory name, for example `BI-IPS`. The forwarder rejects a key with another character and logs `Rejected invalid S3 key`.

#### AWS infrastructure logs (AWSLogs)

In addition to SAP application logs, the SAP LogServ Amazon S3 bucket delivers AWS infrastructure logs under the standard `AWSLogs/` prefix. The forwarder passes these logs through without category filtering. It stores them under `<DEST_PREFIX>AWSLogs/` in the destination bucket. `<DEST_PREFIX>` is the value of the `DestPrefix` parameter. The default is `logserv/`.

The following table lists the log types:

| Log type | S3 path pattern | Format |
|----------|----------------|--------|
| Virtual Private Cloud (VPC) Flow Logs | `AWSLogs/<account-id>/vpcflowlogs/<region>/<year>/<month>/<day>/` | Plain text (space-delimited) |
| Elastic Load Balancing (ELB) Access Logs | `AWSLogs/<account-id>/elasticloadbalancing/<region>/<year>/<month>/<day>/` | Plain text (space-delimited) |
| AWS Web Application Firewall (WAF) Logs | `AWSLogs/<account-id>/WAFLogs/<region>/<waf-acl-name>/<year>/<month>/<day>/<hour>/<min>/` | JSON |

These logs originate from the SAP managed account. They give network, load balancer, and web application firewall visibility for the SAP landscape infrastructure.

#### SAP-managed firewall logs (fwaas)

The SAP LogServ Amazon S3 bucket can also deliver SAP-managed firewall (FWaaS) logs under the `fwaas/` prefix. Like `AWSLogs/`, these logs pass through without category filtering. The forwarder decompresses them and stores them under `<DEST_PREFIX>fwaas/` in the destination bucket.

The following table lists the log type:

| Log type | S3 path pattern | Format |
|----------|----------------|--------|
| SAP-managed firewall (FWaaS) logs | `fwaas/<subcategory>/<hec-id>/<year>/<month>/<day>/fwaas-<id>.json.gz` | JSON (gzip-compressed) |

For example, with the default `DestPrefix`, the forwarder writes the source key `fwaas/<subcategory>/<hec-id>/<year>/<month>/<day>/fwaas-<id>.json.gz` to `logserv/fwaas/<subcategory>/<hec-id>/<year>/<month>/<day>/fwaas-<id>.json`.

> **Note:** The forwarder sees fwaas objects only when the bucket notifications publish the `fwaas/` prefix to the SAP LogServ Amazon SQS queue. If no fwaas files arrive even though the objects exist in the bucket, ask SAP to include `fwaas/` in the notification configuration of the bucket.

### Log file format

Files arrive as gzip-compressed NDJSON (`.json.gz`). After decompression, each line contains the following fields:

```json
{
  "_raw": "<actual raw log content>",
  "_time": <unix_epoch_timestamp>,
  "source": "<original log file path>",
  "host": "<hostname>",
  "clz_dir": "<log category>",
  "clz_subdir": "<log subcategory>",
  "clzfilename": "<original filename>"
}
```

The **`_raw` field** contains the original log line content exactly as the source application or system wrote it. Its format varies by log type.

## Architecture

The following figure shows how a log file moves from the SAP managed account to the destination bucket in the Staging account.

Figure 1: SAP LogServ log forwarder architecture

![Architecture diagram of a Lambda function that copies SAP LogServ logs to a destination bucket in the Staging account](architecture.png)

The figure shows one Region with two accounts. In the SAP managed account, the SAP LogServ Amazon S3 bucket sends an event to the SAP LogServ Amazon SQS queue. In the Staging account, the SAP LogServ Log Forwarder AWS Lambda function pulls the event from the queue. The function reads the log file from the SAP LogServ bucket and copies the decompressed result to the destination bucket. Amazon CloudWatch monitors the function. The CloudWatch alarms and the function logs are in the Staging account. The figure shows Amazon CloudWatch at Region level.

SAP LogServ collects logs in the Data Landing Zone of the SAP managed account. The logs arrive as `json.gz` files in the SAP LogServ Amazon S3 bucket. The bucket publishes an S3 event notification to the SAP LogServ Amazon SQS queue for each new object.

The flow has the following steps:

1. The SQS event source mapping delivers the S3 event notification from the SAP LogServ Amazon SQS queue to the Lambda function in the Staging account.
2. The function validates the S3 key, checks the file size limit and reads the compressed file from the SAP LogServ Amazon S3 bucket across accounts.
3. The function decompresses the file as a stream with a size cap and applies the category and subcategory filters.
4. The function writes the decompressed `.json` object to the destination bucket. The key depends on the source prefix:
   - `logserv/` objects get the destination prefix unless the key already starts with it. With the default `DestPrefix`, the key is `logserv/<category>/<subcategory>/<year>/<month>/<day>/<filename>.json`.
   - `AWSLogs/` objects get the destination prefix: `<DEST_PREFIX>AWSLogs/<path>/<filename>.json`. With the default `DestPrefix`, the key starts with `logserv/AWSLogs/`.
   - `fwaas/` objects get the destination prefix: `<DEST_PREFIX>fwaas/<path>/<filename>.json`. With the default `DestPrefix`, the key starts with `logserv/fwaas/`.
5. The function returns the messages that it cannot process to the SAP LogServ Amazon SQS queue as batch item failures. It sends logs and the optional EMF metrics to CloudWatch.
6. The CloudWatch Ingestion connector in the Ingestion account reads the destination bucket through a reader role in the Staging account. The figure does not show this step.

The stack in `template.yaml` creates the resources in the following table:

| Resource | Details |
|----------|---------|
| Lambda function | Runtime Python 3.12, 512 MB of memory, 300-second timeout, reserved concurrency set by `ReservedConcurrency` |
| IAM execution role | Read access to the SAP LogServ Amazon S3 bucket, write access to the destination bucket, scoped permissions on the SAP LogServ Amazon SQS queue and the DLQ |
| SQS event source mapping | Created when `EnableSQSTrigger` is `true`. Uses `BatchSize`, `BatchWindow` and `ReportBatchItemFailures` |
| Destination bucket and bucket policy | Created when `CreateDestBucket` is `true`. The stack keeps the bucket when you delete the stack |
| Dead-Letter Queue (DLQ) | Amazon SQS queue with 14-day message retention and SQS-managed encryption. The function uses it as its dead-letter queue for asynchronous invocations. The SQS event source mapping does not send messages to it |
| Amazon CloudWatch alarms | Three alarms for the DLQ, Lambda errors and Lambda throttles |

## Folder layout

The folder is one AWS Serverless Application Model (AWS SAM) application. It has the following files:

```text
README.md                                     this guide
AGENTS.md                                     guidance for an AI agent that works in the repository
SKILLS.md                                     domain knowledge for an AI agent
LICENSE                                       MIT-0 license
.gitignore                                    files that Git ignores, such as local deployment settings
.gitattributes                                line ending rules for text files
architecture.png                              architecture diagram
architecture.drawio                           editable source of the architecture diagram
architecture.svg                              architecture diagram in SVG format
architecture.tsx                              scene file that generates the architecture diagram
template.yaml                                 AWS SAM template: parameters, IAM role, Lambda function, queue, bucket, alarms
deploy.sh                                     deployment script that detects a first deployment
samconfig.toml                                default AWS SAM build and deploy settings with blank values
lambda/aws_sap_logserv_forwarder/             Lambda function source (lambda_function.py)
tests/                                        unit tests (run: python -m unittest discover -s tests)
```

## Prerequisites

Before you deploy, make sure that you have the following:

- The [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html) is installed.
- The [AWS Command Line Interface (AWS CLI) credentials](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html) are configured for the Staging account.
- Cross-account Amazon SQS and Amazon S3 access is configured for the Staging account. Request the access with the [SAP ECS Service Request "Manage security LogServ"](https://me.sap.com/servicessupport/myservices).

### Information required from SAP

SAP provides the details in the following table when LogServ is enabled on the RISE with SAP landscape:

| Detail | Example | Description |
|--------|---------|-------------|
| SAP LogServ Amazon S3 bucket | `sap-hec-clz-222233334444-us-east-1-hec99-xyz` | The bucket where LogServ writes logs |
| SAP LogServ Amazon SQS queue name | `sap-hec-clz-222233334444-us-east-1-hec99-xyz-queue` | Notification queue for new log files |

The SAP managed account ID is part of the bucket and queue name. Provide this ID as the `SourceAwsAccountId` parameter. The template constructs the Amazon SQS ARN automatically from the queue name, the account ID and the deployment Region.

## Deployment

Deploy the forwarder with the AWS SAM CLI. Run all deployment commands in this section from the forwarder folder. After you clone the repository, change to that folder:

```bash
cd aws-sap-logserv-forwarder
```

### Deploy with the script

Use the included deploy script. The script detects whether the deployment is a first deployment or an update:

```bash
# Linux/macOS/WSL
chmod +x deploy.sh
./deploy.sh --region us-east-1 --profile <aws-profile>
```

The script does the following steps:

1. It detects whether the stack already exists.
2. If the stack is new, it runs a two-step deploy. The first step deploys the infrastructure. The second step adds the bucket and the SQS trigger.
3. If the stack exists, it runs a single update.

### Deploy manually

Deploy manually with the AWS SAM CLI. A first deployment needs two steps. An update needs one step.

#### Deploy to a new account in two steps

A first deployment to a new AWS account requires **two sequential `sam deploy` commands**. AWS CloudFormation causes this requirement through its documented pre-deployment validation. The forwarder itself has no such limitation.

Since November 2025, CloudFormation runs a pre-deployment validation hook (`AWS::EarlyValidation::ResourceExistenceCheck`) on all `CreateStack`, `UpdateStack`, and `CreateChangeSet` operations. This hook checks that the Lambda execution role can access the resources that the template references, such as SQS queues in event source mappings. The check runs *before* CloudFormation provisions any resource.

The forwarder uses a cross-account SQS event source mapping to poll the queue that RISE with SAP owns. On a brand-new stack, the validation fails for the following reasons:

1. The Lambda execution role does not exist yet. The same stack creates it.
2. CloudFormation cannot verify the cross-account SQS permissions of the role.
3. The validation fails and CloudFormation rejects the entire stack operation.

Deploy in two steps:

```bash
sam build

# Step 1: Create IAM role, Lambda, DLQ, and alarms (no SQS trigger, no dest bucket)
sam deploy --guided --region <region> --profile <aws-profile> \
  --parameter-overrides EnableSQSTrigger=false CreateDestBucket=false

# Step 2: Add destination bucket and enable SQS trigger (role now exists)
sam deploy --region <region> --profile <aws-profile> \
  --parameter-overrides EnableSQSTrigger=true CreateDestBucket=true
```

Step 1 creates the Lambda execution role with cross-account SQS permissions. Step 2 then passes the CloudFormation validation because the role already exists and CloudFormation can verify it against the SQS queue.

> **Note:** The two-step process is only necessary for the **first** deployment to a new account. All later updates (code changes, parameter changes, scaling) are single-step deploys with the default parameters (`EnableSQSTrigger=true`, `CreateDestBucket=true`).

#### Update an existing deployment

After the first deployment, update the stack with a single deployment:

```bash
sam build
sam deploy --region <region> --profile <aws-profile>
```

Replace `<region>` with the target AWS Region (for example `us-east-1`) and `<aws-profile>` with your AWS CLI profile name. The first guided deploy saves these values to `samconfig.toml`, so later runs need only `sam deploy`.

### Set the stack name and the configuration file

You can set the CloudFormation stack name in `samconfig.toml` under `stack_name`. The convention is `aws-sap-logserv-forwarder-<environment>` (for example `aws-sap-logserv-forwarder-test`).

To use a specific configuration file, run the following command:

```bash
sam deploy --config-file samconfig-test.toml
```

## Parameters

The following table lists the parameters of the template:

| Parameter | Required | Default | Description |
|-----------|----------|---------|-------------|
| `Environment` | No | *(blank)* | Environment suffix appended to resource names (for example `dev` or `prod`). Leave blank for no suffix. |
| `DestBucketName` | **Yes** | | Destination bucket name for processed logs. |
| `SourceBucketName` | **Yes** | | Name of the SAP LogServ Amazon S3 bucket. Also acts as an allowlist: events naming a different bucket are rejected before the object is read. You can permit additional buckets with the `SOURCE_BUCKET_ALLOWLIST` environment variable. |
| `SourceSqsQueueName` | **Yes** | | Name of the SAP LogServ Amazon SQS queue (as provided by SAP). The full ARN is constructed automatically using this name, the `SourceAwsAccountId`, and the deployment Region. Example: `sap-hec-clz-222233334444-us-east-1-hec99-xyz-queue` |
| `SourceAwsAccountId` | **Yes** | | AWS account ID of the SAP managed account that owns the SAP LogServ Amazon SQS queue and S3 bucket. The ID is part of the bucket and queue name. |
| `IncludeCategories` | No | all | Comma-separated log categories to include. Leave blank to forward all categories (no filtering). When you specify categories, only the listed categories are forwarded. Unlisted categories are silently dropped. Options: `abap`, `dns`, `hana`, `linux`, `sap`, `scc`, `webdispatcher`, `bobj_bi`, `bobj_bods`, `bobj_sacagent`, `sybase`, `java`, `windows`. |
| `ExcludeSubcategories` | No | *(none)* | Comma-separated subcategories to exclude (for example `audit`, `proxy` and `slapd`). |
| `MaxFileSizeMB` | No | `50` | Maximum file size in MB to process. Enforced against the real size of the object before download. The forwarder skips files that exceed the limit and logs a warning. The value must be less than ~400 MB because of the Lambda memory constraints (512 MB allocated). Recommended: 50. |
| `DestPrefix` | No | `logserv/` | S3 key prefix for all objects (`logserv/`, `AWSLogs/` and `fwaas/` keys) in the destination bucket. |
| `Decompress` | No | `true` | Decompress `.gz` files before storing in destination. With `false`, the forwarder stores `.json.gz` objects. The CloudWatch Ingestion connector reads them as gzip files. The function logs a warning at start when the value is `false`. |
| `LogLevel` | No | `INFO` | Lambda logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |
| `ForwardAWSLogs` | No | `true` | Forward AWS infrastructure logs (VPC Flow Logs, ELB Access Logs, WAF Logs) from the `AWSLogs/` prefix. Set to `false` to skip. |
| `ForwardFwaasLogs` | No | `true` | Forward SAP-managed firewall (FWaaS) logs from the `fwaas/` prefix, written to `<DEST_PREFIX>fwaas/...`. Set to `false` to skip. |
| `BatchSize` | No | `10` | Number of SQS messages per Lambda invocation. Range: 1 to 10,000. Recommended: 10. Higher values increase per-invocation duration and memory pressure. Values greater than 100 risk Lambda timeouts (5 min limit) when processing large files. |
| `BatchWindow` | No | `5` | Maximum batching window in seconds. Range: 0 to 300. Set to 0 for immediate processing (no batching). Higher values reduce invocations but increase delivery latency. |
| `ReservedConcurrency` | No | `50` | Reserved concurrent Lambda executions. Recommended: 10 to 100. A setting greater than 500 can starve other Lambda functions in the account (the default account limit is 1,000 unreserved concurrency). A setting less than 5 can cause an SQS message backlog during bursts. The value must not exceed the unreserved concurrency quota of your account. |
| `CreateDestBucket` | No | `true` | Set to `false` if the destination bucket already exists. |
| `EmitMetrics` | No | `false` | Enable CloudWatch EMF custom metrics. Adds ~$15 to $20/month in CloudWatch costs (see [Cost estimate](#cost-estimate)). |
| `RetentionDays` | No | `365` | S3 lifecycle expiration in days for the destination bucket. Minimum: 1. LogServ source retention is 365 days. A shorter setting means that you cannot re-forward logs from the source after the local copies expire. |
| `NoncurrentVersionRetentionDays` | No | `30` | Days after which S3 deletes noncurrent object versions of the destination bucket. Minimum: 1. |
| `AllowedPrincipalArns` | No | *(blank)* | Comma-separated IAM role/user ARNs granted read access to the destination bucket. Use specific ARNs (for example `arn:aws:iam::444455556666:role/MyAnalyticsRole`) for least-privilege cross-account access. The read scope is `DestPrefix`. |
| `EnableSQSTrigger` | No | `true` | Whether to create the SQS event source mapping. Set to `false` on the **first deployment** to a new account, then immediately redeploy with `true`. See [Deploy to a new account in two steps](#deploy-to-a-new-account-in-two-steps). For all later updates, leave this set to `true`. |
| `AlarmNotificationTopicArn` | No | *(blank)* | Amazon Simple Notification Service (Amazon SNS) topic ARN for CloudWatch alarm notifications (DLQ, errors, throttles). Leave blank to disable notifications. |
| `AccessLogBucketName` | No | *(blank)* | S3 bucket name for server access logging on the destination bucket. Leave blank to disable. See [Enable S3 access logging](#enable-s3-access-logging). |

## Configure

This section describes the settings that control which logs the forwarder copies, and the optional features of the destination bucket.

### Filter the logs

Two parameters control which logs the forwarder copies:

- **`IncludeCategories`**: Allowlist mode. Only forward logs that match these categories. Leave blank to forward all categories.

  ```text
  IncludeCategories: "hana,linux,abap"
  ```

- **`ExcludeSubcategories`**: Denylist mode. Skip specific subcategories regardless of their parent category.

  ```text
  ExcludeSubcategories: "audit,proxy,slapd"
  ```

The forwarder applies the filters to the S3 key path structure `logserv/<category>/<subcategory>/...`.

> **Note:** AWS infrastructure logs (`AWSLogs/` prefix) bypass category filtering when `ForwardAWSLogs` is `true` (default). Set it to `false` to exclude them entirely. SAP-managed firewall logs (`fwaas/` prefix) work the same way under `ForwardFwaasLogs` (default `true`).

### Read the output with the CloudWatch Ingestion connector

The CloudWatch Ingestion connector reads the forwarder output when you set its `SourcePrefix` parameter to the `DestPrefix` value without the trailing slash. For the default `logserv/`, set `SourcePrefix` to `logserv`. The forwarder applies `DestPrefix` to every key, so the same rule holds for a custom prefix.

The connector runs in the Ingestion account. It reads the destination bucket through a reader role in the Staging account. The role allows `s3:ListBucket` and `s3:GetObject` on the bucket and trusts the instance role of the connector. Set the ARN of the role in `source.role_arn` of the connector. Use `AllowedPrincipalArns` for readers in other accounts that do not assume a role, for example an analytics role.

Next step: set the following values in the [CloudWatch Ingestion connector](../aws-sap-logserv-cloudwatch-ingestion/README.md):

- `SourceBucketName`: the `DestBucketNameOutput` value, or your bucket name when `CreateDestBucket` is `false`.
- `SourceRegion`: the Region of the destination bucket.
- `SourcePrefix`: `logserv`.

### Set environment variables that are not parameters

The Lambda function reads the environment variables in the following table. The template does not expose them as CloudFormation parameters:

| Variable | Default | Description |
|----------|---------|-------------|
| `MAX_DECOMPRESSED_SIZE_MB` | `150` (the smaller of 10× `MaxFileSizeMB` and 150) | Maximum allowed decompressed file size in MB. The forwarder skips files that exceed this size as potential decompression bombs. The function holds the compressed data, the decompressed data and one copy of it in memory. With 512 MB of memory, keep `MaxFileSizeMB` plus twice this value under about 400. The function logs a warning at start when the limits are too high. |
| `SOURCE_BUCKET_ALLOWLIST` | *(blank)* | Comma-separated source buckets allowed in addition to `SourceBucketName`. Use it when a single deployment reads from more than one SAP LogServ Amazon S3 bucket. |
| `SKIP_IF_EXISTS` | `true` | Use a conditional PUT (`IfNoneMatch="*"`) so that each key is written at most once, for idempotency on SQS redelivery. Set to `false` to always overwrite. |

### Enable S3 access logging

S3 server access logging gives detailed records of the requests that the destination bucket receives. It is optional. Use it for production environments that need audit trails or compliance evidence.

#### Step 1: Create or identify a logging bucket

The access log bucket must be in the same AWS Region as the destination bucket. If you do not have one, create a dedicated logging bucket:

```bash
aws s3api create-bucket \
  --bucket amzn-s3-demo-logging-bucket \
  --region us-east-1

aws s3api put-public-access-block \
  --bucket amzn-s3-demo-logging-bucket \
  --public-access-block-configuration \
    BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
```

#### Step 2: Grant the S3 logging service write access

Add the following bucket policy to the logging bucket:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "S3ServerAccessLogsPolicy",
      "Effect": "Allow",
      "Principal": {
        "Service": "logging.s3.amazonaws.com"
      },
      "Action": "s3:PutObject",
      "Resource": "arn:aws:s3:::amzn-s3-demo-logging-bucket/*",
      "Condition": {
        "StringEquals": {
          "aws:SourceAccount": "777788889999"
        }
      }
    }
  ]
}
```

Replace `777788889999` with the ID of your Staging account.

#### Step 3: Deploy with access logging enabled

Deploy the stack with the name of the logging bucket:

```bash
sam deploy --parameter-overrides AccessLogBucketName=amzn-s3-demo-logging-bucket
```

S3 writes the access logs to `s3://amzn-s3-demo-logging-bucket/<dest-bucket-name>-access-logs/`.

> **Cost:** Access logging adds ~$0.01 per 1,000 log records delivered, plus standard S3 storage costs. For a typical LogServ deployment (~750K PUT requests/month from the forwarder plus downstream reads), expect ~$1 to $5/month.

## Verify

After a deployment, use the following checks to confirm that the forwarder works. Replace the placeholders with your values. If you set `Environment`, the function name has the suffix `-<Environment>`. The checks use AWS CLI version 2.

1. Check the stack status. The expected result is `CREATE_COMPLETE` or `UPDATE_COMPLETE`:

   ```bash
   aws cloudformation describe-stacks --stack-name <stack-name> --region <region> --profile <aws-profile> \
     --query "Stacks[0].StackStatus" --output text
   ```

2. Check that the SQS event source mapping exists and is enabled. The expected state is `Enabled`, with the ARN of the SAP LogServ Amazon SQS queue. After step 1 of a first deployment, the mapping does not exist yet:

   ```bash
   aws lambda list-event-source-mappings --function-name aws-sap-logserv-forwarder --region <region> --profile <aws-profile> \
     --query "EventSourceMappings[].[State,EventSourceArn]" --output table
   ```

3. Check that the destination bucket has objects. The expected keys have the form `logserv/<category>/<subcategory>/<year>/<month>/<day>/<filename>.json`. Objects appear after SAP delivers new files:

   ```bash
   aws s3api list-objects-v2 --bucket <dest-bucket-name> --prefix logserv/ --max-items 5 \
     --query "Contents[].Key" --output text --region <region> --profile <aws-profile>
   ```

4. Check that the DLQ is empty. Use the `DLQUrl` stack output as the queue URL. The expected value is `0`:

   ```bash
   aws sqs get-queue-attributes --queue-url <dlq-url> --attribute-names ApproximateNumberOfMessagesVisible \
     --region <region> --profile <aws-profile>
   ```

5. Read the function logs of the last hour. The default Lambda log group is `/aws/lambda/<function-name>`. The expected result has no `Failed to process S3 record` and no `Skipping object - permanent processing failure` entries:

   ```bash
   aws logs tail /aws/lambda/aws-sap-logserv-forwarder --since 1h --region <region> --profile <aws-profile>
   ```

6. Check the alarms. The expected result is three alarms, and none of them is in the `ALARM` state:

   ```bash
   aws cloudwatch describe-alarms --alarm-name-prefix aws-sap-logserv-forwarder --region <region> --profile <aws-profile> \
     --query "MetricAlarms[].[AlarmName,StateValue]" --output table
   ```

The stack has the outputs in the following table:

| Output | Description |
|--------|-------------|
| `LogForwarderFunctionArn` | ARN of the Lambda function |
| `LogForwarderFunctionName` | Name of the Lambda function |
| `DestBucketArn` | ARN of the destination bucket. Present only when the stack creates the bucket |
| `DestBucketNameOutput` | Name of the destination bucket. Present only when the stack creates the bucket |
| `DLQUrl` | URL of the DLQ |
| `DLQArn` | ARN of the DLQ |
| `SourceSqsArn` | ARN of the SAP LogServ Amazon SQS queue, constructed from the queue name, the SAP managed account ID and the Region |

## Operate

This section describes the routine tasks for a running forwarder.

### Update the forwarder

To change a parameter or the code, run `sam build` and `sam deploy` as described in [Update an existing deployment](#update-an-existing-deployment). The default parameters keep `EnableSQSTrigger` and `CreateDestBucket` set to `true`.

### Change the filters

To change the categories that the forwarder copies, update `IncludeCategories` or `ExcludeSubcategories` and deploy again. The forwarder drops unlisted categories silently. See [Filter the logs](#filter-the-logs).

### Handle failed messages

The DLQ keeps failed messages for 14 days, with SQS-managed encryption at rest. The DLQ alarm triggers when any message lands in the queue. LogServ source retention is 365 days, so you have time to reprocess.

The forwarder returns a message to the queue for retry only when one of its records fails with a transient error. The forwarder logs permanent failures, such as an oversized object or a corrupt gzip file, and skips them. See [Troubleshoot](#troubleshoot).

### Tune the throughput

Use the following parameters to tune the throughput:

- `BatchSize` and `BatchWindow` control how many SQS messages one invocation reads and how long the event source mapping waits to fill a batch.
- `ReservedConcurrency` limits the number of parallel invocations. The SQS integration scales the Lambda invocations up to this limit.
- `MaxFileSizeMB` limits the size of the files that the forwarder processes.

For the recommended values, see [Parameters](#parameters). To decide when a container costs less than Lambda, see [Analyze the Lambda cost](#analyze-the-lambda-cost).

## Troubleshoot

The following entries describe problems that the template, the function logs and this guide document.

### The stack is healthy but the forwarder copies no files

**Symptom**: The stack status is `CREATE_COMPLETE`, but the destination bucket stays empty after a first deployment.

**Cause**: Step 1 of a first deployment sets `EnableSQSTrigger=false` and `CreateDestBucket=false`. In this state the stack has no SQS event source mapping.

**Fix**: Run step 2 of [Deploy to a new account in two steps](#deploy-to-a-new-account-in-two-steps), or run `deploy.sh`.

**Verification**: The `list-event-source-mappings` command in [Verify](#verify) shows the state `Enabled`.

### The first deployment fails in the pre-deployment validation

**Symptom**: CloudFormation rejects the stack operation, and the error names `AWS::EarlyValidation::ResourceExistenceCheck`.

**Cause**: On a new stack, the Lambda execution role does not exist yet. CloudFormation cannot verify the cross-account SQS permissions of the role.

**Fix**: Deploy in two steps, as described in [Deploy to a new account in two steps](#deploy-to-a-new-account-in-two-steps).

**Verification**: The stack status is `CREATE_COMPLETE` after step 2.

### No fwaas files arrive

**Symptom**: The objects exist in the SAP LogServ Amazon S3 bucket under `fwaas/`, but the destination bucket has no objects under `logserv/fwaas/`.

**Cause**: The S3 event notifications of the SAP LogServ Amazon S3 bucket do not publish the `fwaas/` prefix to the SAP LogServ Amazon SQS queue. `ForwardFwaasLogs` can also be `false`.

**Fix**: Ask SAP to include `fwaas/` in the notification configuration of the bucket. Check that `ForwardFwaasLogs` is `true`.

**Verification**: New objects appear under `logserv/fwaas/` in the destination bucket.

### A file in the SAP LogServ Amazon S3 bucket is not forwarded

**Symptom**: A log file exists in the SAP LogServ Amazon S3 bucket, but the destination bucket does not have it.

**Cause**: A filter excludes the file. `IncludeCategories` drops unlisted categories silently, and `ExcludeSubcategories` skips the listed subcategories. `ForwardAWSLogs` or `ForwardFwaasLogs` set to `false` skips the `AWSLogs/` or `fwaas/` prefix. A key that does not match the expected path patterns is also rejected and logged as `Rejected invalid S3 key`. The category accepts letters, digits and underscores. The subcategory also accepts hyphens, dots and colons, for example `BI-IPS`.

**Fix**: Compare the parameter values with the category names in [Log categories and data sources](#log-categories-and-data-sources). Correct the values and deploy again.

**Verification**: New files from the category appear in the destination bucket, and the function logs show no `Rejected invalid S3 key` entry for them.

### The function skips a large file

**Symptom**: The function logs show `Skipping oversized file`.

**Cause**: The real size of the object is larger than `MaxFileSizeMB` (default 50 MB).

**Fix**: Increase `MaxFileSizeMB`. The value must be less than ~400 MB because the function has 512 MB of memory.

**Verification**: The next delivery of a file of this size produces an object in the destination bucket and no `Skipping oversized file` entry.

### The function rejects a file as a decompression bomb

**Symptom**: The function logs show `Decompression bomb detected - file skipped`, and the error name is `DecompressionBombError`.

**Cause**: The decompressed size exceeds `MAX_DECOMPRESSED_SIZE_MB` (default 150 MB, or 10× `MaxFileSizeMB` when that is smaller).

**Fix**: Confirm that the file is valid. If the file is valid and larger than the limit, increase the `MAX_DECOMPRESSED_SIZE_MB` environment variable of the function.

**Verification**: The destination bucket has the decompressed object, and the function logs show no `Decompression bomb detected` entry for it.

### The function rejects events from a source bucket

**Symptom**: The function logs show `Rejected S3 event: source bucket not in allowlist`.

**Cause**: The bucket in the S3 event is not `SourceBucketName` and is not in `SOURCE_BUCKET_ALLOWLIST`.

**Fix**: Correct `SourceBucketName`. If one deployment reads from more than one SAP LogServ Amazon S3 bucket, add the other buckets to `SOURCE_BUCKET_ALLOWLIST`.

**Verification**: The next event from the bucket produces an object in the destination bucket and no rejection entry.

### The function logs a warning that source-bucket pinning is disabled

**Symptom**: The function logs show `Source-bucket pinning disabled` at cold start.

**Cause**: Neither `SOURCE_BUCKET_NAME` nor `SOURCE_BUCKET_ALLOWLIST` is set. The function then reads from any bucket that an event names.

**Fix**: Set `SourceBucketName` to the SAP LogServ Amazon S3 bucket and deploy again.

**Verification**: After the next cold start, the function logs show no pinning warning.

### The DLQ alarm is in the ALARM state

**Symptom**: The DLQ alarm triggers, and the `ApproximateNumberOfMessagesVisible` value of the DLQ is 1 or more.

**Cause**: Messages landed in the DLQ because the function cannot process them.

**Fix**: Read the function logs for `Failed to process S3 record` entries and correct the cause. The DLQ keeps the messages for 14 days.

**Verification**: The DLQ is empty, as in step 4 of [Verify](#verify), and the alarm returns to `OK`.

### Messages build up in the queue or the function is throttled

**Symptom**: The throttle alarm triggers, or an SQS message backlog builds up during bursts.

**Cause**: `ReservedConcurrency` is too low. A value less than 5 can cause a backlog during bursts. `BatchSize` greater than 100 risks Lambda timeouts (5-minute limit) with large files.

**Fix**: Set `ReservedConcurrency` between 10 and 100. Set `BatchSize` to 10.

**Verification**: The throttle and error alarms return to `OK`.

## Key design decisions

The forwarder follows these design decisions:

1. **Gzip decompression**: LogServ delivers files in `json.gz` format. The forwarder decompresses the files and stores them as plain `.json` for downstream consumption, for example by Amazon CloudWatch, Amazon Athena or Amazon OpenSearch Service.

2. **Batch processing with partial failures**: The function uses `ReportBatchItemFailures` so that only failed messages return to the queue, not the entire batch. Each S3 record within a message is processed in its own `try`/`except`, so a failure on one record does not abort its siblings. A message returns to the queue for retry only if one of its records fails with a transient error. The forwarder logs permanent failures, such as an oversized object or a corrupt gzip file, and skips them without returning the message.

3. **arm64 and Python 3.12**: Better price/performance than x86_64 and Python 3.9.

4. **512 MB memory**: Compressed files can expand significantly. Audit logs can be 20 MB or more compressed. 512 MB provides headroom for decompression. The function holds the compressed data, the decompressed data and a copy of it in memory. The default decompressed limit is therefore 150 MB.

5. **Reserved concurrency of 50**: This value prevents runaway scaling while the function handles burst loads. The SQS integration automatically scales Lambda invocations up to this limit.

6. **Adaptive retry mode**: The boto3 adaptive retries handle S3 throttling gracefully.

7. **Dead-Letter Queue (DLQ) with 14-day retention**: The DLQ preserves failed messages for investigation, with SQS-managed encryption at rest. LogServ retention is 365 days, so there is time to reprocess.

8. **Amazon CloudWatch alarms**: The stack monitors DLQ depth, errors, and throttles. When you provide `AlarmNotificationTopicArn`, all alarms send notifications (Alarm, OK, and InsufficientData state changes) to the specified Amazon SNS topic.

9. **Streaming decompression with size limit**: This design prevents decompression bomb attacks. The function decompresses files in 64 KB chunks with a configurable ceiling (`MAX_DECOMPRESSED_SIZE_MB`, default 150 MB). It rejects files that exceed the limit with a `DecompressionBombError`.

10. **S3 key path validation**: The function validates all incoming S3 keys against the expected LogServ path patterns (`logserv/<category>/<subcategory>/...`, `AWSLogs/<account-id>/...` or `fwaas/<subcategory>/...`). It rejects keys that contain path traversal sequences (`../`), backslashes, or control characters before it makes any S3 API call.

11. **Strict message parsing**: The function accepts only the standard S3 event notification format (with `Records[].s3.bucket.name` and `Records[].s3.object.key`). It logs non-standard message formats as warnings and skips them.

12. **Least-privilege IAM**: The Lambda execution role grants only `s3:PutObject` on the destination bucket, not full CRUD. Access to the source bucket is read-only. SQS permissions are scoped to the specific queue ARN.

13. **Principal-level cross-account access**: The destination bucket policy accepts specific IAM role and user ARNs (`AllowedPrincipalArns`) instead of account-root principals. This design enforces least privilege for cross-account consumers.

14. **Source bucket pinning**: An attacker can influence the bucket name in the S3 event. The forwarder therefore checks the name against an allowlist (`SOURCE_BUCKET_NAME` plus any entries in `SOURCE_BUCKET_ALLOWLIST`) before it reads the object. The forwarder rejects events that name a bucket outside the allowlist. When the allowlist is empty, pinning is disabled and the function logs a warning at cold start. In production, set `SOURCE_BUCKET_NAME` to constrain the source.

15. **Authoritative size check**: The forwarder enforces the file size limit against the real `ContentLength` of the object (from `get_object`) before it reads the body into memory. It uses the size that the event reports only as an advisory pre-filter. If `ContentLength` is absent, the forwarder reads the body with a hard cap of the limit plus 1 byte. It rejects the object if the body exceeds the limit, so the read is never unbounded. The forwarder closes the source stream on the reject path, so oversized objects cannot exhaust the connection pool. An understated event size therefore cannot bypass the limit or exhaust memory.

16. **Idempotent writes**: When `SKIP_IF_EXISTS` is set (default `true`), the upload uses a conditional PUT (`IfNoneMatch="*"`). S3 accepts this PUT only if the key does not already exist. A pre-existing key returns `412 PreconditionFailed`, and the forwarder treats it as already written and skips it. This check is atomic, so it also holds when two invocations process the same object at the same time (SQS at-least-once redelivery). It needs only `s3:PutObject` on the destination and no read permission. This design assumes that source objects are immutable under a given key. If a key is rewritten with new content, the destination keeps the first copy.

17. **Fail on undecompressable input**: A file can signal gzip by its extension, its `Content-Encoding` or its header bytes. If such a file fails to decompress, the forwarder treats it as a permanent failure. It logs the file, counts it as filtered and drops it. It does not store the file as is under a `.json` name. The same object fails identically on every retry, so the forwarder does not return it for SQS redelivery. Redelivery would otherwise process its healthy siblings again on each attempt. This rule prevents corrupt or mislabeled content from entering the destination as apparent JSON.

18. **Log sanitization**: The forwarder escapes untrusted values before it writes them to logs. These values are S3 keys, bucket names, exception strings, message IDs and parsed message body keys. Control characters or newlines in a crafted value therefore cannot forge or inject CloudWatch log lines.

## Security

The forwarder applies the security controls in the following sections.

### Input validation

The following controls validate the input:

| Control | Description |
|---------|-------------|
| **S3 key format validation** | The function validates all S3 keys against expected path patterns before processing. Keys must match `logserv/<category>/<subcategory>/...`, `AWSLogs/<account-id>/...` or `fwaas/<subcategory>/...`. The function rejects path traversal (`../`), backslashes, and control characters. |
| **Strict message parsing** | The function accepts only the standard S3 event notification format. It does not process arbitrary JSON payloads. Messages must contain valid `Records[].s3.bucket.name` and `Records[].s3.object.key` structures. |
| **Source bucket pinning** | The function checks the bucket in the S3 event against an allowlist (`SOURCE_BUCKET_NAME` plus `SOURCE_BUCKET_ALLOWLIST`) before it reads the object. It rejects events that name any other bucket. The check is disabled if the allowlist is empty (the function logs a warning at cold start). |
| **File size limit** | The function rejects files that exceed `MaxFileSizeMB` (default 50 MB). It enforces the limit against the real `ContentLength` of the object before it reads the body into memory. The size that the event reports is only an advisory pre-filter. |
| **Decompression bomb protection** | Streaming decompression aborts if the output exceeds `MAX_DECOMPRESSED_SIZE_MB` (default: 150 MB, or 10× `MaxFileSizeMB` when that is smaller). This control prevents a small malicious `.gz` file from exhausting Lambda memory. |
| **Fail on undecompressable input** | The function treats a file that signals gzip but fails to decompress as a permanent failure. It logs the file and skips it. It does not store the file as is under a `.json` name, and it does not return the message to the queue. |
| **Log sanitization** | The function escapes untrusted values (S3 keys, bucket names, exception strings, message IDs, parsed body keys) before logging. Control characters or newlines cannot forge CloudWatch log lines. |

### IAM and access control

The following controls limit access:

| Control | Description |
|---------|-------------|
| **Least-privilege execution role** | The Lambda role grants only `s3:PutObject` on the destination bucket, `s3:GetObject` on the source bucket, and scoped SQS permissions on the specific queue ARN. |
| **Principal-scoped cross-account access** | `AllowedPrincipalArns` accepts specific IAM role and user ARNs, not account-root principals. Only designated identities can read from the destination bucket. |
| **SecureTransport condition** | Cross-account read access is conditional on `aws:SecureTransport: true`, which prevents unencrypted access. |

### Data protection

The following controls protect the data:

| Control | Description |
|---------|-------------|
| **Encryption at rest (S3)** | The destination bucket uses AES-256 server-side encryption (SSE-S3) by default. |
| **Encryption at rest (SQS)** | The DLQ uses SQS-managed server-side encryption (SSE-SQS). |
| **Key management (SSE-KMS)** | *Known limitation.* The template does not expose a parameter for SSE-KMS with a customer-managed key (CMK). See [Use a customer-managed KMS key](#use-a-customer-managed-kms-key) if your compliance framework requires one. |
| **Network (VPC)** | The Lambda function runs outside a VPC. It reaches the cross-account SQS queue and S3 buckets over public AWS service endpoints (TLS 1.2 or later). See [Run the Lambda function in a VPC](#run-the-lambda-function-in-a-vpc) if you need private networking. |
| **Versioning** | The destination bucket has versioning enabled for object recovery and auditability. |
| **Encryption in transit** | The bucket policy enforces TLS 1.2 or later and denies insecure transport. |
| **Public access blocked** | All four S3 public access block settings are enabled. |
| **Access logging** | Optional. When you provide `AccessLogBucketName`, S3 server access logging records all requests to the destination bucket. See [Enable S3 access logging](#enable-s3-access-logging). |

### Use a customer-managed KMS key

The destination bucket is encrypted with SSE-S3 (`AES256`), which the `LogServDestBucket` resource in `template.yaml` hardcodes. There is no parameter to switch it to SSE-KMS. The DLQ uses the AWS managed `alias/aws/sqs` key instead of a customer-managed key.

Your compliance framework (for example SOX, GDPR, or an industry-specific regime) can require a customer-managed AWS Key Management Service (AWS KMS) key. In that case, you have two options:

1. **Modify the template.** Change the `BucketEncryption` of the destination bucket to use `aws:kms` and reference your key:

   ```yaml
   BucketEncryption:
     ServerSideEncryptionConfiguration:
       - ServerSideEncryptionByDefault:
           SSEAlgorithm: aws:kms
           KMSMasterKeyID: <your-kms-key-arn>
         BucketKeyEnabled: true
   ```

2. **Bring your own bucket.** Set `CreateDestBucket=false` and point the forwarder at an existing bucket that already has an SSE-KMS default encryption rule.

In **both** cases, you must extend the `LogForwarderExecutionRole` (in `template.yaml`) with permission on your key, because the reference role does not grant any KMS actions:

```yaml
- PolicyName: DestKmsAccess
  PolicyDocument:
    Version: "2012-10-17"
    Statement:
      - Effect: Allow
        Action:
          - kms:GenerateDataKey
          - kms:Decrypt
        Resource: <your-kms-key-arn>
```

If cross-account principals (`AllowedPrincipalArns`) read the objects, grant them usage of the same key through the key policy as well.

### Run the Lambda function in a VPC

By default, the forwarder Lambda function is **not** attached to a VPC. The template has no `VpcConfig`. The function talks only to Amazon SQS and Amazon S3 over public AWS service endpoints that use TLS 1.2 or later. It needs no access to private VPC resources. Running outside a VPC is the recommended setup for this workload. It avoids the cold-start latency of an elastic network interface (ENI) and does not use subnet IP addresses.

Attach the function to a VPC only if your security posture requires AWS API traffic to stay on private networking. If you do, you must also do the following:

- Add a `VpcConfig` (subnets and a security group) to the `LogForwarderFunction` resource.
- Provide an **Amazon S3 gateway VPC endpoint** and an **Amazon SQS interface VPC endpoint** in those subnets. The function can then reach the SAP LogServ Amazon SQS queue and both buckets without internet egress.
- Make sure that the subnets have enough free IP addresses for the peak concurrency of the function.

The reference template does not configure any of this.

### Configure cross-account access

The SAP LogServ Amazon S3 bucket (`sap-hec-clz-*`) has a bucket policy that grants the Staging account read access.

The SAP LogServ Amazon SQS queue policy grants the Staging account receive, delete and get-attributes permissions.

The destination bucket can grant read access to specific IAM principals in other accounts through the `AllowedPrincipalArns` parameter. The connector reads the bucket through a reader role in the Staging account, and that role needs no entry in this parameter. The access has the following properties:

- It is scoped to specific IAM role and user ARNs (not account-root).
- It is restricted to the `DestPrefix` path only.
- It is conditional on secure transport (TLS).

## Monitoring and alerting

The following alarms and logs support monitoring:

| Control | Description |
|---------|-------------|
| **DLQ alarm** | Triggers when any message lands in the DLQ. Sends notifications to the configured SNS topic (`AlarmNotificationTopicArn`). |
| **Error alarm** | Triggers when the Lambda `Errors` sum is 10 or more in each of 2 consecutive 5-minute periods. Sends notifications to the configured SNS topic. |
| **Throttle alarm** | Triggers when the Lambda `Throttles` sum is 5 or more in one 5-minute period. Sends notifications to the configured SNS topic. |
| **Structured logging** | The function logs all operations with source and destination paths and processing metadata. |

### CloudWatch custom metrics

When you set `EmitMetrics` to `true`, the Lambda function emits custom metrics in the Amazon CloudWatch Embedded Metric Format (EMF) under the **`SAP/LogServ`** namespace. No additional infrastructure is necessary, because CloudWatch extracts the metrics from the log output automatically.

The function emits the following metrics for each file:

| Metric | Unit | Description |
|--------|------|-------------|
| `FilesProcessed` | Count | 1 per file successfully forwarded |
| `FilesFiltered` | Count | 1 per file skipped (category filter or size) |
| `FilesFailed` | Count | 1 per file that errored |
| `ProcessingTime` | Milliseconds | Time to download, decompress, and upload a single file |
| `FileSize` | Bytes | Decompressed file size written to destination |

The function emits the following metrics for each batch:

| Metric | Unit | Description |
|--------|------|-------------|
| `BatchSize` | Count | Number of SQS messages in the Lambda invocation |
| `BatchProcessingTime` | Milliseconds | Total invocation duration (end-to-end) |
| `FilesFiltered` | Count | Total files filtered in the batch |
| `FilesFailed` | Count | Total files that errored in the batch |

The metrics use the following dimensions:

| Dimension | Example values | Purpose |
|-----------|---------------|---------|
| `Environment` | dev, prod, *(blank)* | Separate metrics by deployment |
| `Category` | abap, hana, linux, sap, webdispatcher | Volume and latency by log type |

### Analyze the Lambda cost

Use these metrics to find the point where Lambda costs more than an always-on container (Amazon ECS on AWS Fargate) or a provisioned Lambda instance. The key metric is **files per minute** (`FilesProcessed` Sum over 1-minute periods). Do not use SQS messages per minute. Lambda cost depends on compute duration, and compute duration is proportional to the number of files that the function downloads, decompresses and uploads.

#### Why files per minute

The following table explains why files per minute is the key metric:

| Factor | Why it matters |
|--------|---------------|
| Lambda cost model | AWS bills per invocation plus (duration × memory). Each file incurs download, decompress and upload time. |
| SQS message count | One SQS message can contain multiple S3 event records. The message count understates or overstates the compute that the function uses. |
| Container cost model | Fixed vCPU and memory cost regardless of throughput. Higher sustained throughput amortizes the fixed cost. |

#### Break-even calculation

Use the following formulas to estimate the monthly cost:

```text
Lambda monthly cost ≈ (files/month × avg_ProcessingTime_sec × 0.512 GB × $0.0000166667/GB-sec)
                    + (invocations/month × $0.20 / 1,000,000)

Container monthly cost ≈ vCPU_hours × $0.04048/hr + GB_hours × $0.004445/hr  (Fargate pricing)
```

When the sustained `FilesProcessed` Sum (1-min) is consistently greater than the crossover threshold for hours at a time, a container becomes cheaper. Use the dashboard widgets in the next section to monitor this threshold.

#### Recommended CloudWatch dashboard widgets

The following table lists the recommended widgets:

| Widget | Metric / Statistic | Purpose |
|--------|-------------------|---------|
| Files per minute | `FilesProcessed` Sum, 1-min period | Primary throughput signal for cost crossover |
| Avg processing time | `ProcessingTime` Average, 5-min period | Cost-per-file indicator |
| Batch fill | `BatchSize` Average, 5-min period | SQS batching efficiency. Low values (less than 3) mean excess invocation overhead |
| Sustained throughput | `FilesProcessed` Sum, 1-hour period | Long-window view for trend analysis |
| P99 processing time | `ProcessingTime` p99, 5-min period | Tail latency and large file detection |
| Error rate | `FilesFailed` Sum / (`FilesProcessed` Sum + `FilesFailed` Sum) | Pipeline health |
| Throughput (bytes/sec) | `FileSize` Sum / period seconds | Data volume indicator |

#### Decide when to migrate off Lambda

Monitor the following signals over a 7-day rolling window:

1. **Sustained high throughput**: `FilesProcessed` Sum (1-hour) is consistently higher than about 3,000 files per hour (50 files per minute) for 18 or more hours each day.
2. **Batch size already high**: `BatchSize` Average is near 10 (the maximum), so you cannot reduce invocations further by increasing the batch size.
3. **Stable, predictable volume**: Hourly file counts have a coefficient of variation less than 0.3, so the workload gains little from Lambda elasticity.
4. **Cost projection exceeds the container equivalent**: The monthly Lambda bill is more than $50 to $80. This is the approximate cost of a 0.5 vCPU, 1 GB Fargate task that runs 24 hours a day.

If none of these conditions are met, Lambda remains the more cost-effective option because of zero idle cost, no operational overhead, and automatic scaling.

## Cost estimate

The following sections give the estimated monthly costs for a typical RISE with SAP landscape (single SID, ~27 log subcategories, ~20 GB/day raw log volume).

Prices are AWS list prices for US East (N. Virginia) from the AWS Price List API, effective 2026-10-01. S3 Standard costs $0.023 per GB-month for the first 50 TB. S3 Standard-IA and the Intelligent-Tiering Infrequent Access tier cost $0.0125 per GB-month. S3 Glacier Flexible Retrieval costs $0.0036 per GB-month. S3 PUT requests cost $0.005 per 1,000. All figures are estimates. Prices vary by Region and change over time, so check [Amazon S3 pricing](https://aws.amazon.com/s3/pricing/) before you plan a budget.

### Lambda

The following table lists the Lambda costs:

| Component | Estimate | Basis |
|-----------|----------|-------|
| Invocations | ~$0.50 | ~2.5M invocations/month (batch size 10, ~25K files/day) |
| Duration | ~$5 to $15 | 512 MB × ~500 ms avg × 2.5M invocations (arm64 pricing) |
| **Lambda total** | **~$6 to $16/month** | |

### S3 storage

The following table lists the Amazon S3 costs:

| Component | Estimate | Basis |
|-----------|----------|-------|
| Storage, first month | ~$14 | ~600 GB in S3 Standard × $0.023 per GB-month |
| Storage, steady state | ~$96 | 365-day retention holds ~7.2 TB: the newest ~600 GB at $0.023, the rest in the Intelligent-Tiering Infrequent Access tier at $0.0125 per GB-month (plus the monitoring fee) |
| PUT requests | ~$4 | ~750K PUT requests/month × $0.005 per 1,000 |
| GET requests | Varies | Depends on downstream consumption, for example by Athena or OpenSearch |
| **S3 total** | **~$18 in the first month, ~$100/month at steady state** | Storage grows each month until the oldest logs reach the 365-day expiry |

### CloudWatch

The following table lists the CloudWatch costs:

| Component | Estimate | Basis |
|-----------|----------|-------|
| Custom metrics (EMF) | < $15 | ~10 to 50 metrics (2 dimensions × 5 metric types) |
| Log ingestion | ~$3 to $5 | Lambda logs (~1 GB/month at structured INFO level) |
| Alarms | < $1 | 3 alarms (DLQ, errors, throttles) |
| **CloudWatch total** | **~$15 to $20/month** | When `EmitMetrics` is enabled |

### SQS

The following table lists the Amazon SQS costs:

| Component | Estimate | Basis |
|-----------|----------|-------|
| Requests | < $1 | Included in the free tier for most volumes |

### Total estimated cost

The following table shows the total estimated cost for two scenarios:

| Scenario | First month | Steady state (365-day retention) |
|----------|-------------|----------------------------------|
| Metrics disabled | **~$27 to $39** | **~$110 to $120/month** |
| Metrics enabled | **~$40 to $55** | **~$125 to $135/month** |

*Costs scale linearly with log volume. For multi-SID landscapes, multiply by the number of active SIDs. Actual costs depend on Region, data volume, and access patterns. Use the [AWS Pricing Calculator](https://calculator.aws/) for precise estimates.*

### Storage optimization

The default lifecycle configuration transitions objects to S3 Intelligent-Tiering after 30 days. S3 Intelligent-Tiering automatically moves data between the frequent and infrequent access tiers based on usage patterns. Log data is written once and rarely read directly from S3. For this data, a transition to S3 Standard-Infrequent Access (S3 Standard-IA) can reduce cost.

#### Compare the storage strategies

The following table compares the storage strategies:

| Strategy | Best for | Configuration | Storage savings compared with Standard (estimate) |
|----------|----------|--------------|---------------------|
| **Default (Intelligent-Tiering)** | Unknown or mixed access patterns | Included in template (30-day transition) | ~46% on objects not accessed for 30 days ($0.0125 compared with $0.023 per GB-month) |
| **S3 Standard-IA (immediate)** | Logs ingested into SIEM or analytics on arrival, rarely re-read from S3 | Transition to IA at 0 days | ~46% from day 1 |
| **S3 Standard-IA (delayed)** | Logs queried directly from S3 for the first few days, then idle | Transition to IA after 7 to 14 days | ~46% after transition |
| **S3 Standard-IA + Glacier** | Long-term compliance retention | IA at 0 to 14 days, Glacier at 90 days | ~84% on data in S3 Glacier Flexible Retrieval ($0.0036 compared with $0.023 per GB-month) |

Savings compare storage prices only, using the list prices given in the [Cost estimate](#cost-estimate) introduction. They exclude request, lifecycle transition, retrieval and Intelligent-Tiering monitoring charges. They also exclude the minimum storage duration and minimum object size charges of S3 Standard-IA and S3 Glacier Flexible Retrieval.

#### Decide when to use S3 Standard-IA

S3 Standard-IA is recommended in the following cases:

- Logs are primarily ingested into a SIEM or analytics platform (OpenSearch, Athena, Splunk) shortly after arrival and rarely re-read from S3 directly.
- Direct S3 access is only necessary during incident investigations (infrequent by definition).
- You want predictable costs without the Intelligent-Tiering monitoring fee ($0.0025 per 1,000 objects/month).
- Minimum object size is not a concern (most log files from LogServ are larger than 128 KB decompressed).

> **Note (July 2026):** AWS has [removed the previous 30-day minimum retention requirement](https://aws.amazon.com/about-aws/whats-new/2026/07/s3-removes-30-day-transitions-standard-ia-one-zone-ia/) for S3 Standard-IA transitions. You can transition objects to IA as soon as the day they are created (0 days). This change makes IA a good fit for write-once log workloads.

S3 Standard-IA is **not recommended** in the following cases:

- Logs are frequently queried directly from S3 (for example, Athena queries that run daily against raw log files). S3 Standard-IA has a per-GB retrieval fee.
- Object sizes are small (less than 128 KB). S3 Standard-IA has a 128 KB minimum charge per object.

#### Customize the lifecycle policy

To use S3 Standard-IA instead of (or alongside) Intelligent-Tiering, modify the `LifecycleConfiguration` in `template.yaml`.

The following example shows an immediate IA transition (best for logs that a SIEM ingests):

```yaml
LifecycleConfiguration:
  Rules:
    - Id: LogRetention
      Status: Enabled
      ExpirationInDays: !Ref RetentionDays
    - Id: TransitionToIA
      Status: Enabled
      Transitions:
        - StorageClass: STANDARD_IA
          TransitionInDays: 0
```

The following example shows a delayed IA transition (keep Standard for the first 7 days):

```yaml
LifecycleConfiguration:
  Rules:
    - Id: LogRetention
      Status: Enabled
      ExpirationInDays: !Ref RetentionDays
    - Id: TransitionToIA
      Status: Enabled
      Transitions:
        - StorageClass: STANDARD_IA
          TransitionInDays: 7
    # Optional: archive to Glacier for long-term compliance
    # - Id: TransitionToGlacier
    #   Status: Enabled
    #   Transitions:
    #     - StorageClass: GLACIER
    #       TransitionInDays: 90
```

#### Compare the monthly storage cost

The following table compares the monthly storage cost for each storage class (600 GB/month ingest, 365-day retention, steady state):

| Storage class | Monthly cost | Notes |
|--------------|-------------|-------|
| Standard (all data) | ~$166 | ~7.2 TB × $0.023; no lifecycle transitions |
| Intelligent-Tiering (default) | ~$96 + monitoring fee | Newest ~600 GB at $0.023, the rest at $0.0125; auto-tiers after 30 days |
| Standard-IA from day 0 | ~$90 | ~7.2 TB × $0.0125; best for write-once-read-rarely; no monitoring fee |
| Standard (7d) then IA (358d) | ~$92 | ~140 GB at $0.023, the rest at $0.0125; brief Standard period for immediate queries |
| Standard-IA (0d) then Glacier (90d) | ~$42 | ~1.8 TB at $0.0125 and ~5.4 TB at $0.0036; maximum savings; Glacier retrieval takes minutes to hours |

Steady state is the monthly storage bill once the bucket holds 365 days of logs. The figures cover storage only and use the list prices given in the [Cost estimate](#cost-estimate) introduction.

## Clean up

To remove the forwarder, delete the CloudFormation stack. Use the stack name from `samconfig.toml`:

```bash
sam delete --stack-name <stack-name> --region <region> --profile <aws-profile>
```

The stack deletion removes the Lambda function, the IAM role, the DLQ, the alarms and the SQS event source mapping. It keeps the destination bucket, because the template sets `DeletionPolicy: Retain` on that bucket. The bucket keeps all forwarded logs.

To remove the destination bucket, empty it first. The bucket has versioning enabled, so delete all object versions and delete markers, and then delete the bucket. Do this only after you confirm that no downstream consumer needs the logs.

## Documentation

The repository has the following reference files:

- [CloudFormation template](template.yaml): the parameters, the IAM role, the Lambda function, the queue, the bucket and the alarms.
- [Deployment script](deploy.sh): the script that detects a first deployment and runs the two-step deploy.
- [Default AWS SAM settings](samconfig.toml): the build and deploy settings with blank values.
- [Architecture diagram source](architecture.drawio): the editable source of the architecture diagram.
- [Architecture diagram image](architecture.png): the architecture diagram in PNG format.
- [CloudWatch Ingestion connector](../aws-sap-logserv-cloudwatch-ingestion/README.md): the next component, which reads the destination bucket and writes the records to Amazon CloudWatch Logs.
- [AGENTS.md](AGENTS.md) and [SKILLS.md](SKILLS.md): guidance and domain knowledge for an AI agent that works in the repository.

## Notices

Customers are responsible for making their own independent assessment of the information in this Guidance. This Guidance: (a) is for informational purposes only, (b) represents AWS current product offerings and practices, which are subject to change without notice, and (c) does not create any commitments or assurances from AWS and its affiliates, suppliers or licensors. AWS products or services are provided "as is" without warranties, representations, or conditions of any kind, whether express or implied. AWS responsibilities and liabilities to its customers are controlled by AWS agreements, and this Guidance is not part of, nor does it modify, any agreement between AWS and its customers.

This forwarder is sample code for demonstration and reference. It is not intended for production use without your own review, testing and security assessment.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/blob/main/LICENSE) file.

## Revision history

The following table lists the changes to this README:

| Date | Change |
|------|--------|
| 2026-12-20 | Restructured to the common section order and the documentation style rules. |
| 2026-12-21 | Aligned names, placeholder account IDs and key-prefix behavior with the other components. |
| 2026-12-21 | Applied `DestPrefix` to all keys, allowed hyphens in subcategories, lowered the default decompressed limit to 150 MB, added `NoncurrentVersionRetentionDays` and unit tests. |
| 2026-12-22 | Corrected the `Decompress` and connector `SourcePrefix` statements to match the code. |
