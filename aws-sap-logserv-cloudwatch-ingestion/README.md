<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# CloudWatch Ingestion connector

**Version:** connector v1.2.

> **Important:** This sample code is a non-production reference implementation. It is for demonstration and evaluation. It is not intended for production use without your own review, testing and security assessment. Before you use it with production workloads, review the instance role permissions, the network setup, the cross-account roles and the cost estimate. See [Notices](#notices).

## Overview

RISE with SAP LogServ (SAP LogServ) is an SAP Enterprise Cloud Services offering. It delivers operating system, database and SAP application logs to an Amazon Simple Storage Service (Amazon S3) bucket.

The CloudWatch Ingestion connector (the connector) reads those log files from Amazon S3 and writes each record to Amazon CloudWatch Logs. You can then search the logs with CloudWatch Logs Insights, create metric filters and alarms, and set retention.

The connector has the following properties:

- **One log group for each SAP system and log type.** Each record goes to `/sap-logserv/<sid>/<layer>/<log-name>`, for example `/sap-logserv/prd/hana/indexserver-trace`. The log stream is the host name of the record.
- **Many file types.** The connector reads LogServ NDJSON files (`.json`), CSV files (`.csv`) and uncompressed AWS service logs (`.log`). It also reads these files with a `.gz` ending (gzip), for example the `.json.gz` files that the forwarder writes with `Decompress` set to `false`.
- **Incremental runs.** A cursor in an S3 workspace bucket records progress, so each run processes only new files.
- **Saved progress.** The connector saves the cursor about every 60 seconds. After a stop, the next run continues from the last saved point.
- **No overlapping runs.** A lock object in the workspace bucket stops two runs from processing the same source at the same time.
- **Cross-account access.** The connector assumes AWS Identity and Access Management (IAM) roles to read a bucket or write logs in other accounts.
- **Only events that Logs Insights can query.** Logs Insights cannot query events that are older than their log group. The connector skips these records and counts them.

The connector is one Python codebase. The AWS CloudFormation template in this repository deploys it on one Amazon Elastic Compute Cloud (Amazon EC2) instance. Cron runs the connector every 15 minutes. The same code runs on any host with Python 3.11 or later, and in an AWS Lambda function or a container that you build.

This repository is part of [Guidance for SAP Log ingestion to AWS Services](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services). In the recommended deployment pattern, the [SAP LogServ Log Forwarder](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-logserv-forwarder) first copies the LogServ files to a Destination bucket in a Staging account. The connector reads the files from that bucket.

The [SAP AI Log Analyst](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst) can analyze these log groups. Use the log group pattern `/sap-logserv/*`.

## Architecture

The following diagram shows the connector, the AWS services that it uses, and the data flow.

Figure 1: CloudWatch Ingestion connector architecture and data flow

![Architecture diagram of the CloudWatch Ingestion connector that reads a Destination bucket and writes to CloudWatch Logs](images/logserv-cloudwatch-ingestion-architecture.png)

The SAP LogServ Log Forwarder in the Staging account copies the log files from the SAP managed account to the Destination bucket. The connector runs in a private subnet of a new Amazon Virtual Private Cloud (Amazon VPC) in the Ingestion account. It reads the Destination bucket. It does not read the SAP managed account. The figure shows one Region, the Ingestion account, and the Staging account with the Destination bucket. It does not show the forwarder or the SAP managed account. The editable source of the figure is [`images/logserv-cloudwatch-ingestion-architecture.drawio`](images/logserv-cloudwatch-ingestion-architecture.drawio). The same folder has an SVG copy and the TSX scene that draws the figure.

The diagram shows the following flow:

1. The SAP LogServ Log Forwarder in the Staging account copies the log files from the SAP managed account to the Destination bucket. The figure does not show this step.
2. Every 15 minutes, cron starts the connector on the EC2 instance in the private subnet.
3. The connector assumes a reader role in the Staging account. It lists and reads the files in the Destination bucket (`s3:ListBucket`, `s3:GetObject`) through the S3 gateway endpoint.
4. The connector reads and writes its state (cursor, lock and run logs) in the workspace S3 bucket, through the same endpoint.
5. The connector sends the records to CloudWatch Logs (`PutLogEvents`) over HTTPS, through the NAT gateway and the internet gateway.
6. Administrators open a session on the instance with AWS Systems Manager Session Manager. The SSM agent opens the session outbound through the NAT gateway. The instance has no inbound rules.

The S3 gateway endpoint reaches only buckets in its own AWS Region. A source bucket in another Region is read through the NAT gateway. The source bucket and the log groups can also be in other accounts. For this setup, see [Configure cross-account access](#configure-cross-account-access).

The source bucket is the bucket that the connector reads, and `SourceBucketName` sets it. Set it to the Destination bucket. You can also set it to the SAP LogServ bucket in the SAP managed account, if SAP gives your account read access. Use this option only when you do not use the forwarder.

The CloudFormation stack creates the resources in the following table.

| Resource | Details |
|---|---|
| Network | New VPC with a private subnet for the instance, a public subnet for the NAT gateway only, an internet gateway and an S3 gateway endpoint. Optional VPC Flow Logs for rejected traffic |
| EC2 instance | Amazon Linux 2023, `m8i.large` by default, encrypted gp3 root volume, Instance Metadata Service Version 2 (IMDSv2) required. No SSH key pair and no inbound rules |
| Software | Python virtual environment in `/opt/logserv-cw-connector`, cron service, app user `sap-logserv-cw-conn` and a starter configuration file |
| Workspace S3 bucket | `<account-id>-logserv-cw-connector-workspace`. Holds the cursor, lock, run logs and app package. The stack keeps it when you delete the stack |
| IAM instance role | Reads the source bucket and prefix, reads the workspace prefix, writes the state prefixes and writes log groups under `/sap-logserv/` |

The workspace bucket holds only the state of the connector. It is a different bucket from the S3 data lake that the SAP AI Log Analyst writes to. The connector does not write to the S3 data lake.

The stack does not run the connector and does not create log groups. The connector creates the log groups on its first `live` run.

On each run, the connector does the following steps for each source in the configuration file:

1. In `live` mode, it takes the source lock in the workspace bucket. If another run holds the lock, it skips the source.
2. It lists the `YYYY/MM/DD/` folders under the source prefix for each date in the run window. It selects files by their S3 LastModified time.
3. With `--continue`, it skips files at or before the saved cursor. It adds the files that failed on an earlier run.
4. It processes the files from oldest to newest. For each file, it creates any missing log group, then routes, filters, batches and writes the records.
5. With `--continue`, it saves the cursor about every 60 seconds and at the end of the run. Then it releases the lock.

## Repository layout

The repository has the following files:

```text
README.md                                          this guide
AGENTS.md                                          guide for AI agents that work in a clone
SKILLS.md                                          domain knowledge and workflow for AI agents
images/                                            architecture figure: PNG, SVG, editable draw.io file and TSX scene
deployment/logserv-cw-connector-ec2.yaml           CloudFormation template (EC2 deployment)
logserv_cw_connector.py                            connector command-line entry point
connector/                                         connector modules (connector/handler.py for Lambda)
logserv_cw_connector_log_group_naming_rules.yaml   log group routing rules
logserv_config_sample.yaml                         annotated sample configuration
run_logserv_connector_INGEST_LATEST_LOGS.sh        wrapper script for scheduled runs
sample-crontab.txt                                 cron schedule (every 15 minutes)
requirements.txt                                   pinned Python dependencies
```

## Prerequisites

Before you deploy, make sure that you have the following:

1. **SAP LogServ files in Amazon S3.** Your RISE with SAP contract includes LogServ. The LogServ files are in an S3 bucket that your account can read. Normally this is the Destination bucket of the Log Forwarder. It can also be the LogServ bucket in the SAP managed account, if SAP gave your account read access. You know the bucket name, key prefix and Region.
2. **An AWS account** for the connector, and an IAM identity that can create VPC, EC2, IAM, Amazon S3 and CloudFormation resources.
3. **AWS CloudShell** in the Region where you want to deploy. Deployment steps 1 to 5 run in CloudShell. Steps 6 to 9 run on the instance.
4. **The repository source.** Step 1 of the deployment clones it from GitHub into CloudShell.
5. **For cross-account setups,** an administrator in each other account who can create IAM roles.
6. **An EC2 instance type** that your Availability Zone offers. Large source files need more memory, so choose the size for your largest files.

## Deployment

Deploy the connector in one account with the following steps. If the source bucket or the log groups are in another account, also do [Configure cross-account access](#configure-cross-account-access) before step 7. In the recommended pattern, the source bucket is in the Staging account. The cross-account steps include a stack update with `CrossAccountRoleArns`.

### Step 1: Get the repository into CloudShell

In CloudShell, clone the Guidance repository and link the connector folder to a fixed name:

```bash
cd ~
git clone https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services.git
ln -sfn ~/Guidance-for-SAP-Log-ingestion-to-AWS-Services/aws-sap-logserv-cloudwatch-ingestion ~/aws-sap-logserv-cloudwatch-ingestion
ls ~/aws-sap-logserv-cloudwatch-ingestion/logserv_cw_connector.py
```

The `ls` command must show the file. The following steps use the folder `~/aws-sap-logserv-cloudwatch-ingestion`.

### Step 2: Set variables and check the instance type

Set the variables for your stack and source bucket, then list the Availability Zones that offer the instance type:

```bash
cd ~
export STACK=logserv-cw-connector
export SRC_BUCKET=<your-logserv-bucket>
export SRC_PREFIX=logserv            # no leading or trailing slash
export INSTANCE_TYPE=m8i.large

aws ec2 describe-instance-type-offerings --location-type availability-zone \
  --filters Name=instance-type,Values=$INSTANCE_TYPE \
  --query "InstanceTypeOfferings[].Location" --output text | tr '\t' '\n' | sort
aws ec2 describe-availability-zones --query "AvailabilityZones[0].ZoneName" --output text
```

The second command shows the zone that the stack uses by default. If that zone is not in the list, add `AvailabilityZone=<listed-zone>` to the deploy command in step 3. CloudShell variables last only for the current session.

### Step 3: Deploy the stack

Run the following command. It takes several minutes:

```bash
aws cloudformation deploy \
  --template-file ~/aws-sap-logserv-cloudwatch-ingestion/deployment/logserv-cw-connector-ec2.yaml \
  --stack-name "$STACK" \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides SourceBucketName="$SRC_BUCKET" SourcePrefix="$SRC_PREFIX" InstanceType="$INSTANCE_TYPE"
```

If the deploy fails, list the stack events with the following command:

```bash
aws cloudformation describe-stack-events --stack-name "$STACK" --max-items 15 \
  --query "StackEvents[].[LogicalResourceId,ResourceStatus,ResourceStatusReason]" --output table
```

### Step 4: Get the workspace bucket name

Read the bucket name from the stack outputs:

```bash
export WS_BUCKET=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='WorkspaceBucketName'].OutputValue" --output text)
echo "$WS_BUCKET"
```

### Step 5: Package and upload the connector

The package must have `logserv_cw_connector.py` at its top level. Build the package from the repository root, and upload it to the `app/` prefix of the workspace bucket:

```bash
cd ~/aws-sap-logserv-cloudwatch-ingestion          # the folder that holds logserv_cw_connector.py
tar -czf ~/logserv-cw-connector.tar.gz \
  --exclude='./.git' --exclude='./tests' --exclude='__pycache__' --exclude='*.pyc' \
  --exclude='./logserv_config.yaml' ./
sha256sum ~/logserv-cw-connector.tar.gz
aws s3 cp ~/logserv-cw-connector.tar.gz "s3://${WS_BUCKET}/logserv-cw-connector/app/logserv-cw-connector.tar.gz"
```

Keep the SHA-256 value for step 6. The instance role has read access to the `app/` prefix and no write access. The stack output `AppPackageS3Uri` shows the same upload location.

### Step 6: Install the connector on the instance

Install the package with the following steps:

1. In the Amazon EC2 console, select the instance `logserv-cw-connector-ec2`. Choose **Connect**, **Session Manager**, **Connect**.
2. Run the installer. The stack output `InstallOrUpgradeAppCommand` has this command with your bucket name:

   ```bash
   sudo /usr/local/sbin/logserv-install-app <workspace-bucket-name> logserv-cw-connector/app/logserv-cw-connector.tar.gz <sha256-from-step-5>
   ```

3. Make sure that the output is `Installed s3://... into /opt/logserv-cw-connector`.

The installer stops with `SHA-256 mismatch: not installing` if the package is different from the one that you built. It never overwrites `logserv_config.yaml`.

### Step 7: Check the configuration

The stack wrote a starter configuration file at first boot. Show it with the following command:

```bash
sudo cat /opt/logserv-cw-connector/logserv_config.yaml
```

Make sure that the source bucket, workspace bucket and Region are correct. For a source bucket or log groups in another account or Region, finish [Configure cross-account access](#configure-cross-account-access) now.

### Step 8: Run the connector for the first time

Run a dry run first. It reads and parses the files of the last 2 hours, and it writes nothing to CloudWatch Logs:

```bash
S=$(date -u -d '-2 hour' +%Y-%m-%dT%H:%M); E=$(date -u +%Y-%m-%dT%H:%M)
sudo -u sap-logserv-cw-conn -H bash -c "cd /opt/logserv-cw-connector && .venv/bin/python logserv_cw_connector.py --config logserv_config.yaml --start-datetime $S --end-datetime $E --mode dry-run"
```

The output has a `Found N files` line and a table of `/sap-logserv/...` log groups. Then run a preview on the same window. It writes nothing and shows sample events:

```bash
sudo -u sap-logserv-cw-conn -H bash -c "cd /opt/logserv-cw-connector && .venv/bin/python logserv_cw_connector.py --config logserv_config.yaml --start-datetime $S --end-datetime $E --mode preview --max-files 5"
```

Then run the same command that cron runs. This first `live` run creates the log groups:

```bash
sudo -u sap-logserv-cw-conn env APP_DIR=/opt/logserv-cw-connector PYTHON=/opt/logserv-cw-connector/.venv/bin/python \
  /opt/logserv-cw-connector/run_logserv_connector_INGEST_LATEST_LOGS.sh
```

The summary ends with `Batches failed: 0` and `Total Run Time`. On this first run, `Records written` can be 0. The connector skips records that are older than a new log group. Records from files that arrive later are written.

### Step 9: Schedule the connector

The file `sample-crontab.txt` runs the wrapper script every 15 minutes (UTC). Install it for the app user with the following commands:

```bash
sudo cp /opt/logserv-cw-connector/sample-crontab.txt /tmp/logserv-crontab.txt
sudo sed -i -e 's/\r$//' -e '$a\' /tmp/logserv-crontab.txt
sudo crontab -u sap-logserv-cw-conn /tmp/logserv-crontab.txt
sudo crontab -u sap-logserv-cw-conn -l
```

The `sed` command removes Windows line endings and adds a final new line. The job line must not start with `sudo`, because cron already runs it as the app user.

### Multi-account and multi-Region RISE landscapes

A RISE with SAP landscape can have SAP LogServ buckets in more than one AWS Region. Deploy one connector in each of those Regions, next to the [SAP LogServ Log Forwarder](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-logserv-forwarder) of that Region.

Note the following points:

- The connector can read a source bucket in another Region and write log groups in another Region through roles. That traffic goes through the NAT gateway and adds data transfer charges.
- Each connector writes to `/sap-logserv/` in its own Region. The same SID, and the `multi-sid` and `no-sid` log groups, can exist in each Region.
- To let the [SAP AI Log Analyst](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst) read these log groups from another account, create a reader role in the Ingestion account. Allow `logs:StartQuery` on `arn:aws:logs:<region>:444455556666:log-group:/sap-logserv/*` and on the same ARN with `:*` at the end. Allow `logs:DescribeLogGroups` on `arn:aws:logs:<region>:444455556666:log-group:*`. Allow `logs:GetQueryResults` on `*`. Use the Region of the connector in these ARNs. Use `/sap-logserv/*` so that the `multi-sid` and `no-sid` log groups are included. The [SAP AI Log Analyst](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst) README has the full policy.
- `CwRetentionDays` sets how far back the analyst can read. Set it to the longest look-back that you need.

## Parameters

Only `SourceBucketName` is required. The template has the parameters in the following table.

| Parameter | Default | Description |
|---|---|---|
| `SourceBucketName` | none | Existing S3 bucket that holds the LogServ files. Normally the Destination bucket of the Log Forwarder |
| `SourcePrefix` | `logserv` | Key prefix of the files, with no leading or trailing slash |
| `SourceRegion` | stack Region | Region of the source bucket |
| `SourceDefaultHost` | blank | Log stream name for CSV records |
| `InstanceType` | `m8i.large` | Any EC2 instance type. For an AWS Graviton (Arm) type, also set `LatestAmiId` |
| `LatestAmiId` | Amazon Linux 2023 x86_64 | For Arm, use `/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64` |
| `AvailabilityZone` | first zone of the Region | Zone for both subnets. It must offer the instance type |
| `RootVolumeGiB` | `20` | Size of the encrypted gp3 root volume, from 8 to 200 |
| `PythonVersion` | `3.12` | `3.11`, `3.12` or `3.13` |
| `VpcCidr` | `10.20.0.0/16` | Address range of the new VPC |
| `PublicSubnetCidr` | `10.20.0.0/24` | Subnet for the NAT gateway only |
| `PrivateSubnetCidr` | `10.20.10.0/24` | Subnet for the instance |
| `EnableVpcFlowLogs` | `true` | VPC Flow Logs for rejected traffic |
| `FlowLogRetentionDays` | `30` | Retention of the flow log group |
| `ExistingWorkspaceBucketName` | blank | Blank creates the workspace bucket. A name reuses an existing bucket, and the stack does not manage it |
| `WorkspacePrefix` | `logserv-cw-connector` | Prefix for the cursor, lock, run logs and app package |
| `AccessLogBucketName` | blank | Existing bucket for S3 server access logs of the workspace bucket. Applies only when the stack creates the bucket |
| `CwRetentionDays` | `30` | Retention of the `/sap-logserv/` log groups. `0` means never expire |
| `CwRetentionMode` | `enforce` | `enforce` or `respect`. See [Configure](#configure) |
| `AppArtifactBucket`, `AppArtifactKey` | blank | Install a connector package from this location at deploy time |
| `CrossAccountRoleArns` | blank | Comma-separated IAM role ARNs in other accounts that the instance role can assume |

If you use the SAP LogServ Log Forwarder, set `SourcePrefix` to the forwarder `DestPrefix` value without the trailing slash. The forwarder adds `DestPrefix` to every key, including `logserv/`, `AWSLogs/` and `fwaas/` keys. The default `DestPrefix` is `logserv/`, so `SourcePrefix` is `logserv`. For the custom `DestPrefix` `sap-logs/`, set `SourcePrefix` to `sap-logs`.

For `AccessLogBucketName`, the bucket policy of the target bucket must allow `logging.s3.amazonaws.com` to write.

The stack has the outputs in the following table.

| Output | Use |
|---|---|
| `InstanceId`, `SsmStartSession` | Instance ID and the command to open a Session Manager session |
| `WorkspaceBucketName`, `RunLogsS3Path` | Workspace bucket and the location of the run logs |
| `AppPackageS3Uri`, `InstallOrUpgradeAppCommand` | Upload location of the package and the install command |
| `ManualLiveTestCommand` | The command that cron runs |
| `ReapplyConfigCommand` | Applies the instance configuration again. It overwrites `logserv_config.yaml` |
| `NatPublicIp` | Egress IP address of the private subnet |
| `VpcId`, `PrivateSubnetId` | IDs of the new VPC and the private subnet |
| `ConfigFileOnInstance`, `BootstrapLogOnInstance` | Paths of the configuration file and of the setup log on the instance |

The stack has no `InstanceRoleArn` output. To find the instance role, follow step 1 of [Configure cross-account access](#configure-cross-account-access).

To list the outputs, run the following command:

```bash
aws cloudformation describe-stacks --stack-name logserv-cw-connector --query "Stacks[0].Outputs" --output table
```

### Install the connector at deploy time

To install the package during the deploy, do the following steps:

1. Upload the package from deployment step 5 to a bucket in the same account.
2. Add `AppArtifactBucket=<bucket> AppArtifactKey=<key>` to the deploy command.
3. After the deploy, run `sudo grep "Installed s3://" /var/log/cfn-init-cmd.log` on the instance.

If this install fails, the deploy still succeeds. Correct the cause and run `logserv-install-app` manually. The deploy-time install does not check a SHA-256 value.

## Configure

The connector reads one YAML file, from a local path or an `s3://` URI. On EC2, the stack writes `/opt/logserv-cw-connector/logserv_config.yaml` once, at first boot. After that, the file is yours to edit, and changes apply from the next run. The file [`logserv_config_sample.yaml`](logserv_config_sample.yaml) documents every field.

The following example shows a configuration with one source:

```yaml
workspace:
  bucket: "444455556666-logserv-cw-connector-workspace"
  prefix: "logserv-cw-connector"
  region: "us-east-1"
  max_failed_keys: 100
  max_retries: 3

cloudwatch:
  region: "us-east-1"
  role_arn: ""
  retention_days: 30
  retention_mode: "enforce"

rules_file: "logserv_cw_connector_log_group_naming_rules.yaml"

source:
  bucket: "<logserv-bucket>"
  prefix: "logserv"
  region: "us-east-1"
  role_arn: ""
  default_host: ""
```

The fields have the meanings in the following table.

| Field | Required | Default | Description |
|---|---|---|---|
| `workspace.bucket` | yes | none | Bucket for the cursor, lock and run logs |
| `workspace.prefix` | no | `logserv-connector` | Key prefix in the workspace bucket. The EC2 stack sets `logserv-cw-connector` |
| `workspace.region` | yes | none | Region of the workspace bucket. Use the Region where the connector runs. The connector also uses it for AWS Security Token Service (AWS STS) calls |
| `workspace.max_failed_keys` | no | `100` | If more files fail in one run, the connector stops the source and does not advance the cursor |
| `workspace.max_retries` | no | `3` | Number of runs that retry a failed file before the connector skips it. A retry that fails with a temporary S3 error keeps the file for the next run. The connector drops a file only when S3 reports that it does not exist |
| `cloudwatch.region` | yes | none | Region of the log groups |
| `cloudwatch.role_arn` | no | blank | Role to assume to write log groups in another account |
| `cloudwatch.retention_days` | no | `30` | A valid CloudWatch Logs retention value. `0` means the connector does not set retention |
| `cloudwatch.retention_mode` | no | `enforce` | `enforce` sets retention on every log group that the run writes to. `respect` sets it only on log groups that the run creates |
| `rules_file` | yes | none | Routing rules file. A path relative to the configuration file, an absolute path or an `s3://` URI |
| `source.bucket` | yes | none | Bucket that holds the LogServ files |
| `source.prefix` | yes | none | Key prefix of the files, for example `logserv` or `logserv/hana/tracelogs` |
| `source.region` | yes | none | Region of the source bucket |
| `source.role_arn` | no | blank | Role to assume to read a bucket in another account |
| `source.default_host` | no | blank | Log stream name for CSV records. Blank uses `<bucket>_<first folder of the key>` |

To read several buckets or prefixes, replace `source:` with a `sources:` list. Each source has its own cursor and lock, and the connector processes the sources one after another. The following example has two sources:

```yaml
sources:
  - bucket: "<logserv-bucket>"
    prefix: "logserv"
    region: "us-east-1"
  - bucket: "<logserv-dr-bucket>"
    prefix: "logserv"
    region: "us-east-1"
    role_arn: "arn:aws:iam::777788889999:role/logserv-s3-reader"
```

The connector checks the whole file before it starts. It stops with a list of errors in the following cases:

- A required field is empty.
- `retention_days` or `retention_mode` has a value that is not valid.
- There is no source, the file has both `source:` and `sources:`, or two sources have the same bucket and prefix.
- The rules file does not exist or is not valid YAML.

To edit the file on the instance, run the following commands:

```bash
sudo cp /opt/logserv-cw-connector/logserv_config.yaml /opt/logserv-cw-connector/logserv_config.yaml.bak
sudo vi /opt/logserv-cw-connector/logserv_config.yaml
sudo chown sap-logserv-cw-conn:sap-logserv-cw-conn /opt/logserv-cw-connector/logserv_config.yaml
sudo chmod 640 /opt/logserv-cw-connector/logserv_config.yaml
```

Stack parameter updates do not change this file. The `ReapplyConfigCommand` output writes the file again from the template, so make a backup first.

### Configure cross-account access

Use this procedure when the source bucket or the log groups are in a different account from the connector. The procedure uses the account names in the following table.

| Account | Contains | Role |
|---|---|---|
| Staging account | The source bucket (normally the Destination bucket) | `logserv-s3-reader` |
| Ingestion account | The connector and its workspace bucket | The stack instance role |
| Log group account (optional) | The log groups | `logserv-cw-writer` |

The guidance pattern has no separate log group account, because the connector writes the log groups in the Ingestion account. Use a log group account only when you want the log groups in another account.

The connector uses the credentials in the following table.

| Connector traffic | Credentials |
|---|---|
| Read the source bucket | The role in `source.role_arn`. Blank uses the instance role |
| Write CloudWatch Logs | The role in `cloudwatch.role_arn`. Blank uses the instance role |
| Workspace bucket | Always the instance role, in the Ingestion account |

The connector calls AWS STS at the regional endpoint of `workspace.region`. It renews the credentials automatically during long runs.

Before you start, finish deployment steps 1 to 6 in the Ingestion account. Use the bucket and prefix of the Staging account for `SourceBucketName` and `SourcePrefix`. Do not run the connector yet.

#### Step 1: Get the instance role ARN in the Ingestion account

The stack has no `InstanceRoleArn` output. Read the role from the stack resource `InstanceRole`. In CloudShell in the Ingestion account, run the following commands. Send the role ARN to the administrators of the Staging account and the log group account:

```bash
export STACK=logserv-cw-connector
ROLE_NAME=$(aws cloudformation describe-stack-resource --stack-name "$STACK" \
  --logical-resource-id InstanceRole --query StackResourceDetail.PhysicalResourceId --output text)
aws iam get-role --role-name "$ROLE_NAME" --query Role.Arn --output text
```

#### Step 2: Create the reader role in the Staging account

In CloudShell in the Staging account, create the role with the following commands. The trust policy allows only the exact instance role ARN:

```bash
export INSTANCE_ROLE_ARN=<instance-role-arn-from-step-1>
export SRC_BUCKET=<logserv-bucket-name>
export SRC_PREFIX=logserv

cat > trust.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "AWS": "${INSTANCE_ROLE_ARN}" },
    "Action": "sts:AssumeRole"
  }]
}
EOF

cat > perms.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "List", "Effect": "Allow", "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::${SRC_BUCKET}" },
    { "Sid": "Read", "Effect": "Allow", "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::${SRC_BUCKET}/${SRC_PREFIX}/*" }
  ]
}
EOF

aws iam create-role --role-name logserv-s3-reader --assume-role-policy-document file://trust.json
aws iam put-role-policy --role-name logserv-s3-reader --policy-name logserv-s3-read --policy-document file://perms.json
aws iam get-role --role-name logserv-s3-reader --query Role.Arn --output text
```

Adapt the policy to the bucket with the following changes:

- For files at the bucket root, use `arn:aws:s3:::${SRC_BUCKET}/*` as the `Read` resource.
- For a bucket encrypted with AWS Key Management Service (AWS KMS) keys, add `kms:Decrypt` on the key ARN.
- If the bucket policy has `Deny` statements, make sure that they do not block this role.

As an alternative to the reader role, the bucket owner can add a bucket policy statement. The statement allows `s3:ListBucket` and `s3:GetObject` to the exact instance role ARN. Then leave `source.role_arn` blank.

#### Step 3: Create the writer role in the log group account (optional)

In CloudShell in the log group account, create the role with the following commands. Use the same `trust.json` as in step 2:

```bash
export C_ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
export REGION=us-east-1                  # the Region of the log groups

cat > perms.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "Write", "Effect": "Allow",
      "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:PutRetentionPolicy"],
      "Resource": ["arn:aws:logs:${REGION}:${C_ACCOUNT}:log-group:/sap-logserv/*",
                   "arn:aws:logs:${REGION}:${C_ACCOUNT}:log-group:/sap-logserv/*:log-stream:*"] },
    { "Sid": "Describe", "Effect": "Allow", "Action": "logs:DescribeLogGroups",
      "Resource": "arn:aws:logs:${REGION}:${C_ACCOUNT}:log-group:*" }
  ]
}
EOF

aws iam create-role --role-name logserv-cw-writer --assume-role-policy-document file://trust.json
aws iam put-role-policy --role-name logserv-cw-writer --policy-name logserv-cw-write --policy-document file://perms.json
aws iam get-role --role-name logserv-cw-writer --query Role.Arn --output text
```

#### Step 4: Allow the instance role to assume the roles

Do this step before the first run of the connector. In CloudShell in the Ingestion account, update the stack with the role ARNs. The new value replaces the old value, so list every role. The other parameters keep their values, and the instance is not replaced:

```bash
aws cloudformation deploy \
  --template-file ~/aws-sap-logserv-cloudwatch-ingestion/deployment/logserv-cw-connector-ec2.yaml \
  --stack-name "$STACK" \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides CrossAccountRoleArns="<reader-role-arn>,<writer-role-arn>"
```

#### Step 5: Add the roles to the configuration

On the instance, edit the configuration file as shown in [Configure](#configure). Set `role_arn` in the `source:` block, and in the `cloudwatch:` block if you use a log group account. The following example shows both blocks:

```yaml
cloudwatch:
  region: "us-east-1"
  role_arn: "arn:aws:iam::<log-group-account-id>:role/logserv-cw-writer"
  retention_days: 30
  retention_mode: "enforce"

source:
  bucket: "<logserv-bucket>"
  prefix: "logserv"
  region: "us-east-1"
  role_arn: "arn:aws:iam::777788889999:role/logserv-s3-reader"
```

Keep `workspace.region` set to the Region of the instance.

#### Step 6: Test the roles

On the instance, check that each role can be assumed, then run a dry run:

```bash
aws sts assume-role --role-arn "<reader-role-arn>" \
  --role-session-name logserv-test --query Credentials.Expiration --output text
S=$(date -u -d '-2 hour' +%Y-%m-%dT%H:%M); E=$(date -u +%Y-%m-%dT%H:%M)
sudo -u sap-logserv-cw-conn -H bash -c "cd /opt/logserv-cw-connector && .venv/bin/python logserv_cw_connector.py --config logserv_config.yaml --start-datetime $S --end-datetime $E --mode dry-run" \
  2>&1 | grep -Ei "role assumption|Found|error"
```

The output has `Creating s3 client with role assumption` and a `Found N files` line. With a writer role, it also has `Creating logs client with role assumption`. Then continue with deployment step 8.

The following notes apply to other Regions:

- The source bucket and the log groups can be in any Region. Set `source.region` and `cloudwatch.region` to match.
- A source bucket in another Region is read through the NAT gateway, which adds data transfer charges.
- The instance role writes log groups only in the stack Region. For log groups in another Region of the Ingestion account, create a writer role in the Ingestion account.

## Verify

Connect with Session Manager and run the checks in the following table.

| Check | Command | Expected result |
|---|---|---|
| Setup finished | `sudo tail -20 /var/log/cfn-init.log` | No `Error` lines |
| Cron service | `systemctl is-active crond` | `active` |
| Python | `/opt/logserv-cw-connector/.venv/bin/python --version` | `Python 3.12.x` |
| Files | `sudo ls -l /opt/logserv-cw-connector` | Owned by `sap-logserv-cw-conn` |
| Instance role | `aws sts get-caller-identity` | `assumed-role/logserv-cw-connector-InstanceRole-...` |
| Source access | `aws s3 ls s3://<source-bucket>/<prefix>/` | A folder listing |
| Scheduled runs | `sudo ls -lt /opt/logserv-cw-connector/log \| head -3` | A new file every 15 minutes |
| Run logs | `aws s3 ls "s3://<workspace-bucket>/logserv-cw-connector/run-logs/" --recursive \| tail -5` | Files for each run |
| Log groups | `aws logs describe-log-groups --log-group-name-prefix /sap-logserv/ --query "logGroups[].[logGroupName,retentionInDays]" --output table` | Your log groups and their retention |

The summary at the end of each run has the lines in the following table.

| Summary line | What to check |
|---|---|
| `Batches failed` | Must be 0. A failed batch makes the file fail, and the next run retries it |
| `Records written` | Events that Logs Insights can query |
| `Records malformed` | Records with invalid JSON, a line that is not a JSON object, missing fields, an invalid `_time` or a `_raw` that is not text |
| `Unmapped groups` | Source folders that are not in the routing rules |
| `SID fallbacks` | Records with no SAP system ID in the `source` path. The connector writes them to `/sap-logserv/no-sid/...` |

To search the logs, open the CloudWatch console. Choose **Logs**, **Logs Insights**, and select the `/sap-logserv/` log groups. The event message is the original log line. The following query shows the latest events from one host:

```sql
fields @timestamp, @logStream, @message
| filter @logStream = "hanadb01.example.internal"
| sort @timestamp desc
| limit 100
```

The following query counts the events for each log group and host:

```sql
stats count(*) as events by @log, @logStream
| sort events desc
```

## Operate

This section describes how to run the connector and how to administer it.

### Run modes and options

The configuration file holds all connection settings. The command line controls only how a run behaves. All times are UTC. The command has the following form:

```bash
python logserv_cw_connector.py --config CONFIG [options]
```

The command has the options in the following table.

| Option | Default | Description |
|---|---|---|
| `--config PATH` | required | Path or `s3://bucket/key` URI of the configuration file |
| `--start-datetime` | none | Start of the window in `YYYY-MM-DDTHH:MM`, inclusive. A value with an offset, such as `+02:00`, is converted to UTC. Required unless you use `--process-file` |
| `--end-datetime` | none | End of the window in `YYYY-MM-DDTHH:MM`, exclusive. The offset rule is the same. Required unless you use `--process-file` |
| `--mode` | `dry-run` | `dry-run`, `preview` or `live` |
| `--continue` | off | Resume from the cursor and save it. Use it for all regular runs |
| `--reset-cursor [BUCKET/PREFIX]` | off | Delete the cursor of all sources, or of one source, before the run. This applies in every mode |
| `--max-files N` | no limit | Process at most N files. The cursor is not saved |
| `--max-records N` | no limit | Process at most N records. The cursor is not saved |
| `--max-runtime-seconds N` | `0` (no limit) | Stop cleanly before N seconds. Environment variable `MAX_RUNTIME_SECONDS` |
| `--runtime-safety-fraction F` | `0.90` | Stop at this fraction of the time limit. Environment variable `RUNTIME_SAFETY_FRACTION` |
| `--process-file s3://BUCKET/KEY` | none | Process one object, with no cursor, lock or time limit |
| `--max-file-bytes N` | `0` (no limit) | With `--process-file`, fail if the object is larger. Environment variable `MAX_FILE_BYTES` |
| `--log-level` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. `ERROR` makes interactive runs faster. Progress lines and the summary always print |

The modes have the behavior in the following table.

| Mode | Writes CloudWatch Logs | Saves the cursor | Use |
|---|---|---|---|
| `dry-run` | No | No | Check the configuration, record counts and target log groups |
| `preview` | No | No | Show sample events and batch estimates |
| `live` | Yes. Creates log groups and streams and writes events | With `--continue`, and without `--max-files` or `--max-records` | Regular runs |

All modes read every file in the window, so a wide window takes time. For a quick check, use a 2-hour window or add `--max-files`. All window runs save a run log to the workspace bucket.

The connector and the wrapper script return the exit codes in the following table. The wrapper uses `set -o pipefail`, so it returns the exit code of the connector.

| Code | Meaning |
|---|---|
| `0` | Completed, or skipped because another run holds the lock |
| `3` | Stopped at the time limit. Progress is saved, and the next `--continue` run resumes |
| `5` | Another run updated the cursor or took over the lock. No action is necessary |
| `1` | Failed. Examples are a configuration error, missing permissions, or more than `max_failed_keys` failed files |

### Scheduled runs

The wrapper script `run_logserv_connector_INGEST_LATEST_LOGS.sh` does the following:

- It runs the connector with `--start-datetime <yesterday 00:00 UTC> --end-datetime <now> --continue --mode live --log-level ERROR`.
- It uses `flock` on `/opt/logserv-cw-connector/logserv-connector.lock` to stop a second run on the same host.
- It saves the output of each run to `/opt/logserv-cw-connector/log/` and deletes local logs older than 14 days.

The window is only the range to look in. With `--continue`, the connector writes only files after the saved cursor. The connector lists only the date folders from the window start to the window end. It does not read a file with a key date before the window start, even when the file arrives inside the window. To read such a file, start a manual run with an earlier start. The default cron line is the following:

```text
*/15 * * * * env APP_DIR=/opt/logserv-cw-connector PYTHON=/opt/logserv-cw-connector/.venv/bin/python /opt/logserv-cw-connector/run_logserv_connector_INGEST_LATEST_LOGS.sh
```

To use another schedule, change the first five fields of the job line. The following table shows examples.

| Schedule | First five fields |
|---|---|
| Every 15 minutes (default) | `*/15 * * * *` |
| Every 30 minutes | `*/30 * * * *` |
| Every hour | `0 * * * *` |
| Every 15 minutes, 06:00 to 18:59 UTC | `*/15 6-18 * * *` |

Use the following commands to manage the schedule:

- To change the schedule, run `sudo crontab -e -u sap-logserv-cw-conn`.
- To pause the schedule, put `#` at the start of the job line in the same editor.
- To remove the schedule, run `sudo crontab -r -u sap-logserv-cw-conn`.

To stop each run before the next run starts, add `--max-runtime-seconds 840` to the connector command in your source copy of the wrapper script. Then package and install the connector again. The installer replaces the wrapper on the instance, so do not edit the installed copy.

### Cursor and failed files

Each source has a cursor file in the workspace bucket. It records the LastModified time of the last finished file and a list of failed files. The workspace prefix has the folders in the following table.

| Folder | Contents |
|---|---|
| `cursors/` | One cursor file for each source: `cursor-<source-id>.json` |
| `locks/` | One lock file for each source while a run is active: `<source-id>.lock` |
| `run-logs/` | Run logs: `<YYYY-MM-DD>/<YYYYMMDD_HHMMSS>_<mode>_partNNNN.log` |
| `app/` | The connector package |

The connector handles failed files with the following rules:

- When a file fails, the run logs `Failed to process <key>: <reason>` and continues with the next file. A file also fails if one of its batches cannot be written.
- The next `--continue` run retries each failed file by name, up to `max_retries` runs. After that, the connector skips the file and logs a warning.
- Failed files do not hold the cursor back.
- If more than `max_failed_keys` files fail in one run, the connector stops the source, does not save the cursor, and exits with code `1`.
- When a file is retried, the batches that were already written are sent again, so these events can appear twice.
- If the retry check fails with a temporary S3 error, the connector keeps the file in the failed list for the next run. It removes the file only when S3 reports that the object does not exist.
- A line with valid JSON that is not a JSON object counts as a malformed record. A `_raw` value that is not text counts as malformed too. Neither makes the file fail.

After a crash, the next `--continue` run resumes from the last checkpoint. Up to about 60 seconds of work is processed again, so some events can appear twice.

With a time limit, the connector stops at `N × 0.90` seconds by default. Before it stops, it finishes the files with the same LastModified second as the last file. Then it saves the cursor, releases the lock and exits with code `3`.

To process a window again, delete the cursor of the source and run the window. Events that are already in CloudWatch Logs are written again. Use the following command:

```bash
.venv/bin/python logserv_cw_connector.py --config logserv_config.yaml \
  --start-datetime <YYYY-MM-DDTHH:MM> --end-datetime <YYYY-MM-DDTHH:MM> \
  --reset-cursor <bucket>/<prefix> --continue --mode live
```

### Overlapping runs

Two runs on the same source write events twice. The connector stops this with the protections in the following table.

| Protection | Scope | Behavior |
|---|---|---|
| S3 lock | All hosts that use the same workspace bucket | In `live` mode, the connector creates the lock with an S3 conditional write. If another run holds the lock, the connector logs `Source locked by another run` and skips the source |
| Local lock | One instance | The wrapper uses `flock`. If a run is still active, the new run prints `Another instance is running. Exiting.` |
| Cursor protection | All hosts | Cursor updates use S3 conditional writes. If another run changed the cursor, this run stops with exit code `5` |

A run refreshes its lock about every 60 seconds, after each file. Another run takes over a lock that is not refreshed for 20 minutes. If this run then loses the lock, it logs `Lock lost` and exits with code `5`. A single file that takes more than 20 minutes can cause this overlap. If the lock file is corrupt, the connector logs a warning, treats the lock as stale and replaces it. The `dry-run` and `preview` modes and single-file mode do not take the lock.

### Single-file mode

To process exactly one S3 object, use `--process-file`:

```bash
.venv/bin/python logserv_cw_connector.py --config logserv_config.yaml \
  --process-file s3://<logserv-bucket>/logserv/hana/tracelogs/2026/09/14/<file>.json --mode live
```

The connector uses the Region, role and `default_host` of the source with the same bucket name. If the bucket is not in the configuration, it uses `workspace.region` and its own credentials. You cannot combine `--process-file` with the window, cursor, time limit or file and record limits. Single-file mode does not save a run log to the workspace bucket.

### Log group routing

The connector reads files under the source prefix in date folders, with the following layout:

```text
<prefix>/<log-dir>/<log-subdir>/YYYY/MM/DD/<file>
```

The connector reads the file formats in the following table.

| Format | Timestamp | Log stream |
|---|---|---|
| LogServ NDJSON (`.json`), one JSON record on each line | The `_time` field of the record, in Unix seconds | The `host` field |
| CSV (`.csv`) with a header row | The S3 LastModified time of the object | `default_host`, or `<bucket>_<first folder of the key>` |
| AWS service logs (`.log`, uncompressed) under an `AWSLogs/` folder | From the log line | The resource ID in the file name |

The connector reads files with a `.gz` ending as gzip files. It picks the parser from the name without `.gz`, so `.json.gz`, `.csv.gz` and `.log.gz` work. The forwarder writes `.json.gz` files when its `Decompress` parameter is `false`. You can leave `Decompress` at either value.

Each NDJSON record needs the fields `_time`, `_raw`, `host`, `source`, `clz_dir`, `clz_subdir` and `clzfilename`. For CSV files and VPC Flow Logs, each event is a list of `field=value` pairs separated by ` | `.

The log group name has the form `/sap-logserv/<sid>/<layer>/<log-name>`. Its parts have the values in the following table.

| Part | Value |
|---|---|
| `<sid>` | The SAP system ID from `/usr/sap/<SID>/` in the `source` path, in lowercase. Logs for several systems use `multi-sid`. If no system ID is found, `no-sid` |
| `<layer>` | `hana`, `basis`, `java`, `app`, `os`, `ha`, `sybase-ase`, `bobj`, `aws` or `other` |
| `<log-name>` | Set by the routing rules file for each `<log-dir>/<log-subdir>` |

The routing rules file [`logserv_cw_connector_log_group_naming_rules.yaml`](logserv_cw_connector_log_group_naming_rules.yaml) maps each source folder to a layer and a log name. The following table shows examples.

| Source folder | Log group |
|---|---|
| `hana/tracelogs` | `/sap-logserv/<sid>/hana/<log-name>`, from the file name. Examples are `indexserver-trace` and `nameserver-trace` |
| `hana/hanaaudit` | `/sap-logserv/<sid>/hana/audit-log` |
| `abap/gateway` | `/sap-logserv/<sid>/basis/gateway-log` |
| `abap/workprocess` | `/sap-logserv/<sid>/basis/work-process-trace` |
| `java/security` | `/sap-logserv/<sid>/java/security-audit` |
| `webdispatcher/accesslog` | `/sap-logserv/<sid>/app/web-dispatcher-accesslog` |
| `scc/audit` | `/sap-logserv/multi-sid/app/scc-audit` |
| `linux/sudolog` | `/sap-logserv/<sid>/os/sudolog` |
| `linux/pacemaker` | `/sap-logserv/<sid>/ha/pacemaker` |
| `windows/WinEventLogSecurity` | `/sap-logserv/<sid>/os/windows-security` |
| `AWSLogs/vpcflowlogs` | `/sap-logserv/multi-sid/aws/vpc-flow-log` |

The connector writes the events of folders that are not in the rules to `/sap-logserv/<sid>/other/unknown`. The rules file has no rule for the `fwaas` folder that the forwarder can write. The connector writes records from that folder to `other/unknown`. The connector counts a record as malformed if it lacks a required field. The run summary lists them under `Unmapped groups`. To change the routing, edit the rules file. Comments at the top of the file explain the format. If you rename a log group, the connector creates the new group and does not move the events that it already wrote.

### Record filtering

The connector checks each record in the order of the following table. The run summary shows a count for each check.

| Check | Skipped when | Summary line |
|---|---|---|
| Malformed | Invalid JSON, a line that is not a JSON object, missing fields, an invalid `_time` or a `_raw` that is not text | `Records malformed` |
| Expired | The timestamp is more than 14 days old | `Records expired` |
| Future | The timestamp is more than 2 hours in the future | `Records future` |
| Oversized | The message is larger than 1 MB | `Records oversized` |
| Older than an existing log group | The record is older than a log group that existed at the start of the run | `Records skipped: N (older than an existing log group)` |
| Older than a new log group | The record is older than a log group that the run created | `Records skipped: N (older than a log group created this run)` |

The connector sends events in batches of up to 10,000 events or 1 MB, split by log stream and UTC day. If CloudWatch Logs throttles a batch, the connector tries it up to 5 times. All S3 and CloudWatch Logs clients use the standard retry mode with up to 5 attempts, and connect and read timeouts of 60 seconds. Events that CloudWatch Logs rejects as too old or too new appear as `Server rejections`.

### Upgrade the connector

To upgrade the connector, do the following steps:

1. Package and upload the new version to the same key, as in deployment step 5.
2. Between two scheduled runs, run the installer, as in deployment step 6.
3. Run a dry run, as in deployment step 8.

The installer does not change `logserv_config.yaml`, `log/` or `.venv/`. Files that the new version deletes stay on disk. For a clean installation, replace the instance.

### Replace the instance

Stack updates do not configure a running instance again. To get a new instance, do the following steps:

1. Copy `logserv_config.yaml` off the instance.
2. Delete the stack.
3. Deploy again with `ExistingWorkspaceBucketName=<account-id>-logserv-cw-connector-workspace` and the same `WorkspacePrefix`.
4. Restore the configuration file, install the connector and install the crontab.
5. If you use cross-account roles, pass `CrossAccountRoleArns` again. Update the trust policies in the Staging account and the log group account with the new instance role ARN.

The connector resumes from its cursor in the workspace bucket.

### Other compute

The template deploys Amazon EC2 only. The same code runs on AWS Lambda or in a container, and you build and secure these deployments. For both, put the configuration and the rules file in Amazon S3. The S3 lock also protects runs from different hosts or services that share a workspace bucket.

For containers, run the same command line as cron, for example on a schedule with Amazon Elastic Container Service (Amazon ECS). Pass `--max-runtime-seconds` so that the task stops before the next task starts.

For AWS Lambda, use the handler `connector.handler.lambda_handler`. Include the connector files, the rules file and the packages in `requirements.txt`. The function reads the environment variables in the following table.

| Variable | Required | Description |
|---|---|---|
| `CONFIG_S3_URI` or `CONFIG_PATH` | yes | S3 URI or local path of the configuration file |
| `MAX_RUNTIME_SECONDS` | no | Time limit. `0` or no value uses the remaining time of the function |
| `RUNTIME_SAFETY_FRACTION` | no | Default `0.90` |
| `MAX_FILE_BYTES` | no | Size limit for single-file events |
| `START_DATETIME`, `END_DATETIME` | no | Window when the event has no window |

The function accepts the following events:

- `{}` processes the last 24 hours as a `live` run with `--continue`. To set the window, send `{"start": "YYYY-MM-DDTHH:MM", "end": "YYYY-MM-DDTHH:MM"}`. Schedule it with Amazon EventBridge.
- `{"s3_uri": "s3://<bucket>/<key>"}` or `{"bucket": "<bucket>", "key": "<key>"}` processes one file. If processing fails, the invocation fails.

A window run returns a `status` of `completed`, `interrupted`, `already_running`, `conflict` or `failed`. The function writes its logs to its own log group, and the function saves no run log to the workspace bucket.

## Troubleshoot

The following table lists common problems and their fixes.

| Symptom | Cause | Fix |
|---|---|---|
| The stack fails on `ConnectorInstance` with `Failed to receive 1 resource signal(s)` | The instance setup failed | Deploy again with `--disable-rollback`. Read `/var/log/cfn-init.log` and `/var/log/cfn-init-cmd.log` on the instance |
| The deploy fails because of the instance type | The Availability Zone does not offer the type | Pass `AvailabilityZone=<zone>`, or choose another `InstanceType` |
| The change set fails with `AWS::EarlyValidation::ResourceExistenceCheck` | The workspace bucket exists from a deleted stack | Reuse it with `ExistingWorkspaceBucketName`, or delete it |
| `logserv-install-app` returns `AccessDenied` | The package is not under `<WorkspacePrefix>/` in the workspace bucket | Upload the package to `s3://<workspace-bucket>/logserv-cw-connector/app/` |
| `SHA-256 mismatch: not installing` | The package in Amazon S3 is not the one that you built | Build and upload the package again, and pass its new `sha256sum` value |
| `AccessDenied` on the source bucket | The objects are outside `SourcePrefix`, the bucket uses AWS KMS keys, or the bucket is in another account | Check the prefix, allow `kms:Decrypt`, or [configure cross-account access](#configure-cross-account-access) |
| `AccessDenied` on `logs:*` | The log group is outside `/sap-logserv/`, or `cloudwatch.region` is not the stack Region | Correct the Region, or use a writer role |
| `AccessDenied` on `sts:AssumeRole` | The role is not in `CrossAccountRoleArns`, or the trust policy has another ARN | Compare the stack parameter and the trust policy with the output of `aws sts get-caller-identity` |
| `FATAL: DescribeLogGroups failed` | The connector cannot read the creation times of the log groups | Check `logs:DescribeLogGroups`, `cloudwatch.region` and the trust policy of the writer role |
| `Source path changed ... Cursor is invalid` | The source bucket or prefix changed | Run once with `--reset-cursor <bucket>/<prefix>` |
| `Run had N failures (exceeds max_failed_keys=100)` | Too many files failed in one run | Find the `Failed to process` lines in the run log, and correct the cause |
| `Failed to process <key>: N CloudWatch batch(es) failed` | Some events from the file were not written | The next run retries the file. Find the `put_log_events failed` lines for the cause |
| `Cursor CAS conflict` or `Lock lost`, with exit code `5` | Another run changed the cursor or took over the lock | No action is necessary. If it happens repeatedly, look for other hosts that use the same workspace bucket |
| `Another instance is running. Exiting.` and nothing runs | The local lock file belongs to another user | Run `sudo rm -f /opt/logserv-cw-connector/logserv-connector.lock` |
| Every run ends with an error about the lock file | The lock object in the workspace bucket has invalid content | Check that no run is active. Delete the object `<WorkspacePrefix>/locks/<source-id>.lock` in the workspace bucket. The next run takes a new lock |
| Exit code `3` and `Budget stop` | The run reached its time limit | No action is necessary. The next run continues |
| The first live run has a high count of records older than a new log group | Logs Insights cannot query events older than their log group | No action is necessary. Later runs write the records from new files |
| Many `Records expired` | The window starts more than 14 days ago | Use a window in the last 14 days |
| Many `Records future` | The source timestamps are more than 2 hours in the future | Check the clock of the source system |
| `Throttled, retrying` warnings | CloudWatch Logs API quotas | Run more frequently with smaller windows, or request a quota increase |
| No new file in `log/` at the scheduled time | The crontab is missing or the job line starts with `sudo` | Run `sudo crontab -u sap-logserv-cw-conn -l`, and install the crontab again |
| The instance stops responding, and Session Manager shows `ConnectionLost` | The connector ran out of memory on a large file | Use an instance type with more memory, for example `m8i.xlarge` |
| A script fails with `$'\r': command not found` | The files have Windows line endings | Correct the line endings in the source, then package and install again |

## Key design decisions

The connector uses the design decisions in the following table.

| Decision | Reason |
|---|---|
| Polling on a schedule | LogServ delivers files in date folders. A 15-minute schedule with a cursor processes each file once, and it needs no event setup in the SAP managed account |
| State in Amazon S3 | The cursor, lock and run logs live in the workspace bucket. You can replace the instance and lose no progress |
| S3 conditional writes | The lock and cursor use conditional writes, so two runs cannot process the same source at the same time |
| Skip records older than the log group | Logs Insights cannot query these events. The connector counts them and moves the cursor past them |
| Configuration on the instance | The stack writes the starter file once. Your changes survive stack updates and connector upgrades |
| One instance in one Availability Zone | The connector is a batch job. If the instance stops, the next run continues from the cursor |
| Session Manager only | The instance has no public IP address, no SSH key pair and no inbound rules |

## Security

This sample has the security controls in the following table.

| Control | Description |
|---|---|
| No inbound access | The instance is in a private subnet with no public IP address and no security group ingress. Administration is through Session Manager only |
| IMDSv2 | The launch template requires IMDSv2 with a hop limit of 1 |
| Scoped instance role | List on `<source-bucket>`. Read on `<source-bucket>/<SourcePrefix>/*`. Read on `<workspace-bucket>/<WorkspacePrefix>/*`. Write only on `cursors/`, `locks/` and `run-logs/`. Log writes only on `/sap-logserv/*` in the stack account and Region |
| Assume only listed roles | `sts:AssumeRole` is allowed only on the role ARNs in `CrossAccountRoleArns` |
| Workspace bucket | Amazon S3 managed keys (SSE-S3) with a bucket key, versioning, all four public access block settings and bucket owner enforced |
| TLS only | The bucket policy denies requests without TLS and with TLS earlier than 1.2 |
| Lifecycle | Noncurrent versions expire after 30 days. Run logs expire after 90 days |
| Package integrity | `logserv-install-app` checks the SHA-256 value of the package. Python dependencies are pinned in `requirements.txt` and in the template |
| Encryption | Encrypted Amazon Elastic Block Store (Amazon EBS) root volume. All AWS API calls use HTTPS |
| No secrets | Credentials come only from the instance profile and from AWS STS |
| Input handling | The connector parses YAML with `yaml.safe_load`. It validates records for required fields, timestamp range and size |

The connector needs the IAM permissions in the following policy. If you run it on other compute, give its role the same permissions:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "SourceList", "Effect": "Allow", "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::<logserv-bucket>" },
    { "Sid": "SourceRead", "Effect": "Allow", "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::<logserv-bucket>/<prefix>/*" },
    { "Sid": "WorkspaceList", "Effect": "Allow", "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::<workspace-bucket>" },
    { "Sid": "WorkspaceRead", "Effect": "Allow", "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::<workspace-bucket>/<workspace-prefix>/*" },
    { "Sid": "WorkspaceStateWrite", "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:DeleteObject"],
      "Resource": ["arn:aws:s3:::<workspace-bucket>/<workspace-prefix>/cursors/*",
                   "arn:aws:s3:::<workspace-bucket>/<workspace-prefix>/locks/*",
                   "arn:aws:s3:::<workspace-bucket>/<workspace-prefix>/run-logs/*"] },
    { "Sid": "LogsWrite", "Effect": "Allow",
      "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:PutRetentionPolicy"],
      "Resource": ["arn:aws:logs:us-east-1:444455556666:log-group:/sap-logserv/*",
                   "arn:aws:logs:us-east-1:444455556666:log-group:/sap-logserv/*:log-stream:*"] },
    { "Sid": "LogsDescribe", "Effect": "Allow", "Action": "logs:DescribeLogGroups",
      "Resource": "arn:aws:logs:us-east-1:444455556666:log-group:*" }
  ]
}
```

For a configuration or rules file in Amazon S3, also allow `s3:GetObject` on those objects. For a source bucket with AWS KMS keys, allow `kms:Decrypt` on the key.

Before production use, add the controls in the following list that apply to your environment:

1. **Dependencies.** Add hash checks with `pip install --require-hashes`, or install from a private repository such as AWS CodeArtifact.
2. **Workspace bucket logging.** Set `AccessLogBucketName`, or turn on AWS CloudTrail data events for the bucket.
3. **Encryption keys.** Use an AWS KMS customer managed key for the workspace bucket and the `/sap-logserv/` log groups if your policy requires it.
4. **Retention.** Set a retention that meets your security log policy. The default `enforce` mode can lower the retention of existing log groups.
5. **Egress.** The security group allows TCP 443 to any address. Add an S3 endpoint policy, interface endpoints for CloudWatch Logs, AWS STS and Systems Manager, and AWS Network Firewall.
6. **Patching.** Use AWS Systems Manager Patch Manager for the instance.
7. **Data protection.** SAP security logs contain user IDs and IP addresses. Limit read access to the `/sap-logserv/` log groups, and consider a CloudWatch Logs data protection policy.

For security issue notifications, see [CONTRIBUTING](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/blob/main/CONTRIBUTING.md#security-issue-notifications).

## Secure administration and operations

Use the following practices to administer the connector:

1. **Restrict Session Manager.** Allow `ssm:StartSession` and `ssm:SendCommand` only to named administrators, with a tag condition on the instance.
2. **Log sessions.** Send Session Manager session logs to an encrypted S3 bucket or log group.
3. **Protect the package.** Allow `s3:PutObject` on the `app/` prefix only to the administrators who publish packages. Always pass the SHA-256 value to `logserv-install-app`.
4. **Trust exact role ARNs.** In the Staging account and the log group account, trust only the exact instance role ARN. List only the reader and writer roles in `CrossAccountRoleArns`.
5. **Review the configuration.** Back up `logserv_config.yaml` before each change, and keep a copy off the instance.

## Monitoring and alerting

The stack creates no alarms. Use the following signals to monitor the connector:

- **Exit code.** The wrapper returns the exit code of the connector. A monitoring agent or your own cron wrapper can report codes other than `0`, `3` and `5`.
- **Run summary.** Check `Batches failed` and `Records written` in the run logs in the workspace bucket.
- **Skipped files.** Look for warnings about files that the connector skips after `max_retries`.
- **Incoming events.** CloudWatch Logs publishes the `IncomingLogEvents` metric for each log group.

The following example creates an alarm when a busy log group receives no events for one hour. Replace the log group and the Amazon Simple Notification Service (Amazon SNS) topic:

```bash
aws cloudwatch put-metric-alarm \
  --region us-east-1 \
  --alarm-name sap-logserv-no-events-prd \
  --namespace AWS/Logs --metric-name IncomingLogEvents \
  --dimensions Name=LogGroupName,Value=/sap-logserv/prd/os/messages \
  --statistic Sum --period 3600 --evaluation-periods 1 --threshold 1 \
  --comparison-operator LessThanThreshold --treat-missing-data breaching \
  --alarm-actions arn:aws:sns:us-east-1:444455556666:example-alerts
```

## Cost estimate

You pay for the AWS resources that the stack creates and for the logs that the connector writes. The main cost drivers are the following:

- The NAT gateway, for each hour and for each GB of data.
- The EC2 instance and its EBS volume, for each hour.
- The public IPv4 address of the NAT gateway.
- CloudWatch Logs ingestion and storage of the `/sap-logserv/` log groups, which grow with your log volume.
- VPC Flow Logs ingestion, if `EnableVpcFlowLogs` is `true`.
- S3 requests and storage in the workspace bucket.

Same-Region S3 traffic uses the S3 gateway endpoint and does not pass through the NAT gateway. To estimate your monthly cost, enter your instance type and daily log volume in the [AWS Pricing Calculator](https://calculator.aws/).

To reduce cost, use the following options:

- Delete the stack when you no longer need it.
- Set `retention_days` to your requirement.
- Set `EnableVpcFlowLogs=false` if you do not need flow logs.

## Clean up

To remove the connector, do the following steps:

1. Delete the stack. This removes the network, the instance and the IAM role:

   ```bash
   aws cloudformation delete-stack --stack-name logserv-cw-connector
   aws cloudformation wait stack-delete-complete --stack-name logserv-cw-connector
   ```

2. The stack keeps the workspace bucket. If you do not plan to deploy again, delete it:

   ```bash
   ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
   aws s3 rm "s3://${ACCOUNT}-logserv-cw-connector-workspace" --recursive
   aws s3 rb "s3://${ACCOUNT}-logserv-cw-connector-workspace"
   ```

   The bucket has versioning. If `rb` fails because of object versions, empty the bucket in the Amazon S3 console.

3. The connector created the log groups, so the stack does not delete them. List them, review the list, and delete each log group that you want to remove:

   ```bash
   aws logs describe-log-groups --log-group-name-prefix /sap-logserv/ --query "logGroups[].logGroupName" --output text | tr '\t' '\n'
   aws logs delete-log-group --log-group-name <name>
   ```

4. In the Staging account and the log group account, delete the cross-account roles with `aws iam delete-role-policy` and then `aws iam delete-role`.

## Documentation

The repository has the following reference files:

- [Routing rules](logserv_cw_connector_log_group_naming_rules.yaml): the full map from source folders to log group names.
- [Sample configuration](logserv_config_sample.yaml): every configuration field, with comments.
- [CloudFormation template](deployment/logserv-cw-connector-ec2.yaml): the EC2 deployment, with parameter descriptions.

## Notices

Customers are responsible for making their own independent assessment of the information in this Guidance. This Guidance: (a) is for informational purposes only, (b) represents AWS current product offerings and practices, which are subject to change without notice, and (c) does not create any commitments or assurances from AWS and its affiliates, suppliers or licensors. AWS products or services are provided "as is" without warranties, representations, or conditions of any kind, whether express or implied. AWS responsibilities and liabilities to its customers are controlled by AWS agreements, and this Guidance is not part of, nor does it modify, any agreement between AWS and its customers.

This connector is sample code for demonstration and reference. It is not intended for production use without your own review, testing and security assessment.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/blob/main/LICENSE) file.

## Revision history

The following table lists the changes to this README:

| Date | Change |
|---|---|
| 2026-12-20 | Restructured to the common section order and the documentation style rules. |
| 2026-12-21 | Aligned names and account examples with the guidance. Added the repository clone step, the preview run and the `CrossAccountRoleArns` update. Documented current behavior for time zone offsets, late files, compressed files, `fwaas` and failed-file retries. |
| 2026-12-22 | Corrected the forwarder `DestPrefix` and `SourcePrefix` rule to match the forwarder code. |
