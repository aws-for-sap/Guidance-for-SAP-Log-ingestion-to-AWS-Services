<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst MCP server

> **Important:** This sample code is a non-production reference implementation. It is for demonstration and evaluation. It is not intended for production use without your own review, testing and security assessment. Before you use it with production workloads, review the AWS Identity and Access Management (IAM) policies and the network controls. Also review the client access, and the MCP clients and models that receive the data. See [Notices](#notices).

## Table of contents

The README has the following sections:

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Repository layout](#repository-layout)
4. [Prerequisites](#prerequisites)
5. [Deployment](#deployment)
    - [Choose a deployment option](#choose-a-deployment-option)
    - [Deploy on your workstation](#deploy-on-your-workstation)
    - [Deploy on Amazon EC2](#deploy-on-amazon-ec2)
    - [Deploy in a container or on AgentCore Runtime](#deploy-in-a-container-or-on-agentcore-runtime)
    - [Read a data lake in another account](#read-a-data-lake-in-another-account)
    - [Multi-Region data lakes](#multi-region-data-lakes)
6. [Parameters](#parameters)
7. [Configure the server](#configure-the-server)
8. [Connect an MCP client](#connect-an-mcp-client)
9. [Verify the deployment](#verify-the-deployment)
10. [Use the server](#use-the-server)
11. [Operate](#operate)
12. [Troubleshoot](#troubleshoot)
13. [Key design decisions](#key-design-decisions)
14. [Security](#security)
    - [Data lake bucket settings](#data-lake-bucket-settings)
15. [Secure administration and operations](#secure-administration-and-operations)
16. [Monitoring and alerting](#monitoring-and-alerting)
17. [Cost estimate](#cost-estimate)
18. [Clean up](#clean-up)
19. [Documentation](#documentation)
20. [Owner and security issue reporting](#owner-and-security-issue-reporting)
21. [Notices](#notices)
22. [License](#license)
23. [Revision history](#revision-history)

## Overview

The SAP AI Log Analyst MCP server lets an AI assistant answer questions about log issues. The SAP AI Log Analyst analyzes your logs and records the issues it finds. The server gives the assistant read-only access to those issues.

This folder is a component of the Guidance for SAP Log ingestion to AWS Services repository (the Guidance repository). The SAP AI Log Analyst is the component in the `aws-sap-ai-log-analyst` folder of the Guidance repository. It analyzes Amazon CloudWatch Logs with a model in Amazon Bedrock. It writes an analysis report and compressed logs for each run to an Amazon Simple Storage Service (Amazon S3) data lake. This server gives a Model Context Protocol (MCP) client read-only access to that data lake. Supported clients include Kiro, Amazon Q Developer, AWS Quick, Claude Desktop and any other MCP client.

You can ask the assistant for work such as the following:

- "List the security issues that PRD and QAS had in the last two weeks."
- "Walk me through the restart on PRD on November 4."
- "Show the new errors on PRD after the patch at 02:00 UTC on November 4."

The server answers from every relevant run. It was built for SAP landscapes, and it works with any data lake that SAP AI Log Analyst v5.8.5 writes (record schema `1.0`). The server version is 1.0.0.

The server has the following features:

- **Reports first.** `get_issues` merges the issues from every report in a window, across runs and up to 10 systems, in one call. It ranks them, lists the issues that several systems share, and names the log groups that were not analyzed.
- **Detailed log searches.** Search, a time-ordered timeline, a before and after comparison and patterns across days all read the compressed logs.
- **Any data lake contents.** Runs of any length and frequency work. Overlapping runs work. Runs that are added, replaced or deleted at any time work.
- **Each event counted once.** Where runs cover the same log group and time, events are not counted twice.
- **Coverage gaps reported.** Every answer says what it covers and why the rest is missing. A gap means no data. It does not mean "no issues".
- **Bounded cost per call.** Each call reads a fixed amount of data, newest first, and says when an answer is partial.
- **Short names.** `PRD` works for `SAP-PRD-Production` when it matches exactly one workload.

The server has the following limits:

- **Read only, with no new analysis.** The server never writes to Amazon S3. It does not query CloudWatch Logs and does not call Amazon Bedrock. It reads only what SAP AI Log Analyst wrote.
- **AI-written source.** A large language model (LLM) wrote the reports. Counts from reports are numbers of reports that mention an issue, and not log events.
- **UTC only.** All days and times are in Coordinated Universal Time (UTC).
- **Default window.** With no time range in the question, the assistant uses the last 7 days of data. It says so and offers to look further back.
- **No authentication of its own.** Each deployment option limits who can reach the server.

The data that the server returns was written by SAP AI Log Analyst with third-party models through Amazon Bedrock. The answers that your assistant builds from it are AI-generated. Read the notice at the top of `server.py`, and verify findings before you act on production systems.

## Architecture

The following figure shows two ways to deploy the SAP AI Log Analyst MCP server. The server runs on Amazon Elastic Compute Cloud (Amazon EC2) or on Amazon Bedrock AgentCore Runtime. Both options read the S3 data lake in the AIOps account.

Figure 1: SAP AI Log Analyst MCP server deployment options

![Architecture diagram of the SAP AI Log Analyst MCP server on Amazon EC2 or AgentCore Runtime reading an S3 data lake](architecture.png)

The MCP client or AIOps agent is on the left. The AIOps Region holds the AIOps account. In the AIOps account, the SAP AI Log Analyst writes its results to the S3 data lake. The MCP server reads the S3 data lake with list and get calls only.

In option A, the MCP server runs on Amazon EC2. The instance runs in a private subnet of the MCP server Amazon Virtual Private Cloud (Amazon VPC), in one Availability Zone. The instance has no inbound rules. A NAT gateway in the public subnet gives the instance outbound HTTPS access. The client opens an AWS Systems Manager Session Manager port forwarding session to port `3077` on the loopback interface of the instance. The instance reads the S3 data lake through an S3 gateway endpoint.

In option B, Amazon Bedrock AgentCore Runtime hosts the MCP server. The client calls the runtime over HTTPS. AgentCore Runtime checks each request with inbound authorization. This is IAM with AWS Signature Version 4 (SigV4) or a JSON Web Token (JWT). The runtime reads the S3 data lake with its execution role.

The MCP client is Kiro, Amazon Q Developer, AWS Quick or Claude Desktop, or an AIOps agent. AWS Quick runs in the browser and reaches the MCP server only on AgentCore Runtime. The SAP AI Log Analyst is the component in the `aws-sap-ai-log-analyst` folder of the Guidance repository. In the figure, it runs on Amazon EC2. The editable source of the diagram is [`architecture.drawio`](architecture.drawio). The figure does not show the interface endpoints, the IAM roles, a data lake in another account, or the workstation and container options.

The data flows in the following steps:

1. The logs of the SAP systems reach Amazon CloudWatch Logs in the Ingestion account. The CloudWatch Ingestion connector or the SAP AI Log Analyst toolkit sends them.
2. SAP AI Log Analyst reads the log groups and analyzes them with a model in Amazon Bedrock. It writes reports and compressed logs to the data lake.
3. The MCP client sends a tool call, for example `get_issues` for two systems and a 7-day window.
4. The server resolves the workload names and finds every run whose log time range overlaps the window.
5. The server reads the reports or compressed logs from Amazon S3, newest first, within a fixed read budget. Every read checks the object ETag.
6. The server merges and counts the results, adds a coverage block, and returns JSON.
7. The model of the client writes the answer for the user.

The server runs in one of four places. The following table shows how clients reach it in each place:

| Where | How clients reach it | Who can call it |
|---|---|---|
| Your workstation | stdio (the client starts it) or HTTP on `127.0.0.1` | Programs on that machine |
| A container | HTTP, with the port published to `127.0.0.1` only | Programs on that host |
| Amazon EC2 | Session Manager port forwarding to `127.0.0.1` on the instance | IAM principals with `ssm:StartSession` on the instance |
| AgentCore Runtime | HTTPS with IAM (SigV4) or OAuth (JWT) inbound authorization | Callers that pass the authorizer |

The IAM identity of the server is the only access path to the data lake. Log lines and report text cross from the data lake into the model of the client. Treat them as untrusted input. For more information, see [Security](#security).

## Repository layout

The repository has the following files and folders:

```text
server.py                         # MCP server: tools, descriptions, transports, startup
core/                             # shared modules that server.py and tools/ import
  config.py  s3_client.py         # settings and all S3 access (list and read only)
  cache.py  call_log.py  errors.py  partition.py
  ledger.py  logblocks.py         # counting rule for overlapping runs; data lake format parser
  annotators.py                   # optional content notes (SAP HANA)
tools/                            # one module per tool, plus shared catalog, window and selection logic
scripts/build_index.py            # optional: prebuild the local message index
requirements.txt                  # pinned Python dependencies
.env.example                      # settings template
LICENSE                           # MIT-0 license text
.gitignore  .gitattributes        # Git ignore and line-ending rules
AGENTS.md                         # rules for an AI agent that works in this repository
SKILLS.md                         # skill file for an AI agent: what the server is and how to deploy it
architecture.png                  # architecture diagram
architecture.drawio               # editable source of the diagram (draw.io)
architecture.svg                  # SVG copy of the diagram
architecture.tsx                  # scene that draws the diagram (aws-archify)
ai-log-analyst-mcp-technical-reference.md         # tool parameters, internals and design rules
ai-log-analyst-data-lake-structure-reference.md   # data lake format specification
data-lake-contract.md                             # data lake rules that the code relies on
deployment/
  ai-log-analyst-mcp-ec2.yaml             # AWS CloudFormation template for Amazon EC2
  ai-log-analyst-mcp-reader-policy.json   # read-only IAM policy for the data lake
  container/README.md                     # container requirements
  agentcore/README.md                     # AgentCore Runtime deployment
clients/
  aws-quick-agent-instructions.md         # instructions for an AWS Quick chat agent
```

## Prerequisites

Before you deploy, you need the following:

- **An SAP AI Log Analyst data lake.** SAP AI Log Analyst v5.8.5 runs with `data_lake_output_analysis_text: "Y"`. For detailed log searches, it also needs `data_lake_output_compressed_logs: "Y"`. You need the bucket, prefix and Region from its `data_lake_location` setting.
- **Python 3.10 or later** on the workstation or in the container image.
- **The AWS Command Line Interface (AWS CLI) version 2.**
- **Permission to create one IAM role** in the AIOps account, or someone who can create it for you.
- **For Amazon EC2:** AWS CloudShell or a shell with the AWS CLI in the AIOps account and Region. You need permission to create an Amazon VPC, an EC2 instance, IAM roles, VPC endpoints and a CloudWatch Logs log group. You also need an S3 bucket for the server package, and the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) on each workstation.
- **For AgentCore Runtime:** the AgentCore CLI or an ARM64 container build, and a Region where AgentCore Runtime is available.
- **An MCP client** that your organization approves for the log data.
- **Data lake bucket settings.** Set them as described in [Data lake bucket settings](#data-lake-bucket-settings). Only the SAP AI Log Analyst role writes to the prefix, versioning is on, and TLS is required.

## Deployment

Choose one of the deployment options in the following subsections, then follow its steps. A data lake in another AWS account works with every option.

### Choose a deployment option

Use the following table to choose an option. The times are estimates and were not measured end to end.

| Option | Use it when | Time | Steps |
|---|---|---|---|
| Workstation | One person uses it on one machine | About 20 minutes | [Deploy on your workstation](#deploy-on-your-workstation) |
| Amazon EC2 | A team shares one server, with access controlled by IAM | About 40 minutes | [Deploy on Amazon EC2](#deploy-on-amazon-ec2) |
| Container | You run your own container platform | Depends on your build | [Container guide](deployment/container/README.md) |
| AgentCore Runtime | You want managed hosting, or AWS Quick in the browser | About 60 minutes | [AgentCore Runtime guide](deployment/agentcore/README.md) |

A data lake in another AWS account works with every option. For the steps, see [Read a data lake in another account](#read-a-data-lake-in-another-account).

### Deploy on your workstation

Follow these steps to run the server on your own machine. You create the following items:

| Item | Details |
|---|---|
| IAM role | `ai-log-analyst-mcp-reader`, read-only on the data lake prefix |
| AWS profile | `ai-log-analyst-mcp-reader` in `~/.aws/config`, which assumes the role |
| Server | This repository in a folder of your choice, with a Python virtual environment |
| Settings | `.env` in the server folder, with the bucket, prefix and Region |
| Local cache | `index_cache/` in the server folder, which holds samples of log lines |

#### Step 1: Get the files

Copy this repository to a folder, for example `~/ai-log-analyst-mcp`. Then run the following commands to create the virtual environment:

```bash
cd ~/ai-log-analyst-mcp
python3 -m venv .venv
.venv/bin/pip install --only-binary=:all: -r requirements.txt
```

#### Step 2: Create the read-only role

Run the following commands from the server folder, with credentials for the AIOps account. Set your values first:

```bash
BUCKET=amzn-s3-demo-bucket          # data lake bucket
PREFIX=ai-log-analyst/              # data lake prefix, ending with /
ME=$(aws sts get-caller-identity --query Arn --output text)
echo "$ME"
```

If `$ME` is an assumed-role session, set it to the role ARN instead, for example `ME=arn:aws:iam::111122223333:role/<role>`.

Run the following commands to create the role. Its trust policy allows the identity in `$ME` to assume it. If `$ME` is a role that other people also use, every user of that role can assume the reader role. Examples are a shared role or an IAM Identity Center permission set. To limit the reader role to you, add a condition on your session, for example `"Condition": { "StringLike": { "aws:userid": "<role-id>:<your-session-name>" } }`. This condition isolates users only when the identity system sets the session name, as IAM Identity Center does. With `sts:AssumeRole`, the caller chooses the session name, so any user of a shared role can match the condition. If your identity system does not set the session name, give each user a separate role. You can also require `sts:SourceIdentity` in the trust policy when your identity provider sets it.

```bash
cat > /tmp/trust.json <<EOF
{ "Version": "2012-10-17",
  "Statement": [ { "Effect": "Allow", "Principal": { "AWS": "$ME" }, "Action": "sts:AssumeRole" } ] }
EOF
aws iam create-role --role-name ai-log-analyst-mcp-reader --assume-role-policy-document file:///tmp/trust.json \
  --description "SAP AI Log Analyst MCP server: read-only data lake access"
```

The policy file uses the sample bucket `amzn-s3-demo-bucket` and the prefix `ai-log-analyst/`. Run the following commands to replace them with your values and attach the policy:

```bash
sed -e "s#amzn-s3-demo-bucket#${BUCKET}#g" -e "s#ai-log-analyst/#${PREFIX}#g" \
  deployment/ai-log-analyst-mcp-reader-policy.json > /tmp/reader-policy.json
cat /tmp/reader-policy.json
aws iam put-role-policy --role-name ai-log-analyst-mcp-reader --policy-name ai-log-analyst-mcp-read-only \
  --policy-document file:///tmp/reader-policy.json
```

For a data lake at the bucket root, edit the policy as described in [IAM permissions](#iam-permissions). For a bucket that uses server-side encryption with AWS Key Management Service (AWS KMS) keys (SSE-KMS), add `kms:Decrypt` on the key.

Limit `kms:Decrypt` to S3 requests for the data lake bucket, as the EC2 template does:

```json
{
  "Sid": "DecryptDataLake",
  "Effect": "Allow",
  "Action": "kms:Decrypt",
  "Resource": "arn:aws:kms:us-east-1:111122223333:key/<key-id>",
  "Condition": {
    "StringEquals": { "kms:ViaService": "s3.us-east-1.amazonaws.com" },
    "StringLike": { "kms:EncryptionContext:aws:s3:arn": [
      "arn:aws:s3:::amzn-s3-demo-bucket", "arn:aws:s3:::amzn-s3-demo-bucket/*" ] }
  }
}
```

#### Step 3: Add the AWS profile

Add the following profile to `~/.aws/config` on your workstation. Use the profile that you normally work with as the source.

```ini
[profile ai-log-analyst-mcp-reader]
role_arn = arn:aws:iam::111122223333:role/ai-log-analyst-mcp-reader
source_profile = default
region = us-east-1
```

With AWS IAM Identity Center, use your single sign-on profile as `source_profile`. You can also give the role to a permission set and use that profile directly.

Run the following commands to check the profile:

```bash
aws sts get-caller-identity --profile ai-log-analyst-mcp-reader
aws s3 ls "s3://${BUCKET}/${PREFIX}manifests/" --profile ai-log-analyst-mcp-reader
```

The second command lists one `workload=<name>/` folder for each workload.

#### Step 4: Set the data lake location

Run the following command to create the settings file:

```bash
cp .env.example .env
```

Edit `.env` and set the following values:

```bash
DATALAKE_BUCKET=amzn-s3-demo-bucket
DATALAKE_PREFIX=ai-log-analyst/
DATALAKE_REGION=us-east-1
```

Run the following command to check that the server can list the data lake. Expect `(True, '')`.

```bash
AWS_PROFILE=ai-log-analyst-mcp-reader .venv/bin/python -c \
  "from core import config, s3_client; config.load_config(); print(s3_client.check_bucket_access())"
```

#### Step 5: Connect your client

Add the stdio settings from [Connect an MCP client](#connect-an-mcp-client) to the MCP settings file of your client. Use absolute paths.

For a client that connects to a URL, start the server yourself in its own terminal window with the following commands:

```bash
cd ~/ai-log-analyst-mcp
AWS_PROFILE=ai-log-analyst-mcp-reader .venv/bin/python server.py --transport streamable-http --port 3077
```

Wait for `Uvicorn running on http://127.0.0.1:3077`. Then add `http://127.0.0.1:3077/mcp` to the client, and leave the window open. Use the HTTP transport only on a single-user machine. For the reason, see [Security](#security).

#### Step 6: Ask the first questions

Continue with [Verify the deployment](#verify-the-deployment).

### Deploy on Amazon EC2

Follow these steps to deploy the server on an EC2 instance with the AWS CloudFormation template. The instance has no inbound ports. Users connect through Session Manager port forwarding.

The stack creates the following resources:

| Resource | Details |
|---|---|
| Amazon VPC | A new VPC with a public subnet (NAT gateway only) and a private subnet (instance and endpoints) |
| Endpoints | An S3 gateway endpoint, and optional interface endpoints for SSM, SSM Messages, EC2 Messages and AWS Security Token Service (AWS STS) |
| EC2 instance | Amazon Linux 2023, `t3.large` by default, Instance Metadata Service Version 2 (IMDSv2) only, encrypted root volume, no public IP, no key pair, no SSH (EC2 Instance Connect removed, sshd off) |
| Security groups | The instance has no inbound rules and outbound TCP 443 only. The endpoints accept TCP 443 from the instance only |
| Instance role | Read-only on the data lake prefix, plus Session Manager (AWS managed policy `AmazonSSMManagedInstanceCore`). Parameter Store reads are explicitly denied |
| Service | `ai-log-analyst-mcp` (systemd, hardened), listening on `127.0.0.1:3077` |
| VPC flow logs | Rejected traffic to CloudWatch Logs, optional |

#### Step 1: Build the server package in CloudShell

Clone the Guidance repository in CloudShell and link the MCP server folder to a fixed name. Then check that the files are there:

```bash
git clone https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services.git ~/guidance
ln -sfn ~/guidance/aws-sap-ai-log-analyst-mcp-server ~/ai-log-analyst-mcp
cd ~/ai-log-analyst-mcp
ls server.py requirements.txt deployment/ai-log-analyst-mcp-ec2.yaml
```

Run the following command to build the package. It holds the code only. The stack writes the settings on the instance.

```bash
tar -czf ~/ai-log-analyst-mcp.tar.gz --exclude=.venv --exclude=.env --exclude='index_cache*' \
  --exclude=__pycache__ --exclude=.git .
```

#### Step 2: Set variables and upload the package

Run the following commands to set your values:

```bash
export AWS_REGION=us-east-1                       # Region of the stack
STACK=ai-log-analyst-mcp
LAKE_BUCKET=amzn-s3-demo-bucket                   # data lake bucket
LAKE_PREFIX=ai-log-analyst/                       # data lake prefix, ending with / (blank for the bucket root)
LAKE_REGION=us-east-1                             # Region of the data lake bucket
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
ART_BUCKET=${ACCOUNT}-ai-log-analyst-mcp-artifacts
ART_KEY=packages/ai-log-analyst-mcp.tar.gz
```

Run the following commands to create the package bucket if it does not exist, upload the package and compute its checksum. New buckets block public access by default.

```bash
aws s3api head-bucket --bucket "$ART_BUCKET" --expected-bucket-owner "$ACCOUNT" 2>/dev/null \
  || aws s3 mb "s3://${ART_BUCKET}" --region "$AWS_REGION"
aws s3api put-object --bucket "$ART_BUCKET" --key "$ART_KEY" --body ~/ai-log-analyst-mcp.tar.gz \
  --expected-bucket-owner "$ACCOUNT" --query ETag --output text
ART_SHA=$(sha256sum ~/ai-log-analyst-mcp.tar.gz | cut -d' ' -f1)
```

The bucket name is predictable, so the check and the upload verify that the bucket belongs to the AIOps account. The upload uses `aws s3api put-object`, because `aws s3 cp` does not accept `--expected-bucket-owner`. The instance role reads the package only from a bucket in the account that runs the stack.

The stack uses the first Availability Zone of the Region by default. Run the following commands to check that this zone offers `t3.large` and the interface endpoints:

```bash
aws ec2 describe-availability-zones --query 'AvailabilityZones[0].ZoneName' --output text
aws ec2 describe-instance-type-offerings --location-type availability-zone \
  --filters Name=instance-type,Values=t3.large --query 'InstanceTypeOfferings[].Location' --output text
for s in ssm ssmmessages ec2messages sts; do
  echo "$s: $(aws ec2 describe-vpc-endpoint-services --service-names com.amazonaws.${AWS_REGION}.$s \
    --query 'ServiceDetails[0].AvailabilityZones' --output text)"
done
```

If a list does not contain the first zone, choose a zone that is in every list. Add `AvailabilityZone=<zone>` to the parameters in step 3.

#### Step 3: Deploy the stack

Run the following command to deploy the stack:

```bash
aws cloudformation deploy \
  --stack-name "$STACK" \
  --template-file deployment/ai-log-analyst-mcp-ec2.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    DataLakeBucket="$LAKE_BUCKET" DataLakePrefix="$LAKE_PREFIX" DataLakeRegion="$LAKE_REGION" \
    AppArtifactBucket="$ART_BUCKET" AppArtifactKey="$ART_KEY" AppArtifactSha256="$ART_SHA"
```

The deployment takes about 10 minutes. The stack waits up to 25 minutes for the instance to report that its setup finished. For an SSE-KMS data lake, add `DataLakeKmsKeyArn=<key-arn>`. The stack refuses to deploy when `AppArtifactKey` is set without `AppArtifactSha256`. Every parameter is in [Parameters](#parameters).

To review the changes before you deploy, add `--no-execute-changeset` to the command. Then run the `describe-change-set` command that it prints. For a new stack, every row says `Add`. A `Modify` or `Remove` row means that a stack with that name already exists.

Run the following command to show the stack outputs:

```bash
aws cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].Outputs' --output table
```

#### Step 4: Check the instance

Run the following commands to open a shell on the instance. The stack output `SsmStartSession` has the same command.

```bash
INSTANCE=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='InstanceId'].OutputValue" --output text)
aws ssm start-session --target "$INSTANCE"
```

Run the following commands on the instance:

```bash
sudo systemctl status ai-log-analyst-mcp --no-pager
sudo journalctl -u ai-log-analyst-mcp -n 20 --no-pager      # expect: Uvicorn running on http://127.0.0.1:3077
sudo ss -ltnp | grep 3077                                   # expect: 127.0.0.1:3077 only
sudo -u ai-log-analyst-mcp bash -c 'set -a; . /opt/ai-log-analyst-mcp/ai-log-analyst-mcp.env; set +a;
  cd /opt/ai-log-analyst-mcp/app && /opt/ai-log-analyst-mcp/.venv/bin/python -c \
  "from core import config, s3_client; config.load_config(); print(s3_client.check_bucket_access())"'
```

Expect `(True, '')` from the last command. Type `exit` to leave the session.

A failed server install does not fail the stack. If the service is missing or `inactive`, run the following command on the instance to install the package:

```bash
sudo /usr/local/sbin/ai-log-analyst-mcp-install-app <artifact-bucket> packages/ai-log-analyst-mcp.tar.gz <sha256>
```

#### Step 5: Connect from your workstation

Run the following command on your workstation, with credentials for the AIOps account. It is the stack output `PortForwardCommand`.

```bash
aws ssm start-session --target <instance-id> --region us-east-1 \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["3077"],"localPortNumber":["3077"]}'
```

Expect `Waiting for connections...`, and leave the command running. Point your client at `http://127.0.0.1:3077/mcp`. If local port 3077 is in use, choose another `localPortNumber` and use that port in the client.

Your identity needs `ssm:StartSession` on the instance and on the `AWS-StartPortForwardingSession` document. For a policy that allows only port forwarding, see [Secure administration and operations](#secure-administration-and-operations).

#### Step 6: Ask the first questions

Continue with [Verify the deployment](#verify-the-deployment).

### Deploy in a container or on AgentCore Runtime

The following component guides sit next to their deployment files:

- **Container.** The repository does not ship an image or a build file. Build one to your own standards with a non-root user. Set `MCP_CONTAINER_MODE=1` inside the container only, and publish the port to `127.0.0.1` only. For the image requirements, the environment and Docker Compose settings, see the [container guide](deployment/container/README.md).
- **AgentCore Runtime.** Create an execution role with the read-only policy. Set the runtime environment variables. Deploy with the AgentCore CLI or an ARM64 image. Clients connect through `mcp-proxy-for-aws` (IAM) or with a bearer token (JWT). For AWS Quick in the browser, put AgentCore Gateway with Amazon Cognito in front of the runtime. For the steps, see the [AgentCore Runtime guide](deployment/agentcore/README.md).

### Read a data lake in another account

Use these steps when the S3 data lake is in a different AWS account from the MCP server. In the recommended pattern, the MCP server and the S3 data lake are both in the AIOps account, and you do not need this section. In this section, the MCP server account is the account that runs the MCP server. The following table names the two accounts:

| Account | Holds |
|---|---|
| MCP server account (`888899990000`) | The MCP server: your workstation credentials, the EC2 stack or the AgentCore runtime |
| AIOps account (`111122223333`) | The S3 bucket that the SAP AI Log Analyst writes the data lake to |

The MCP server only reads the data lake in the AIOps account. You need the ARN of the server identity in the MCP server account:

- **Amazon EC2:** the stack output `InstanceRoleArn`. Deploy the stack first, without `DataLakeReaderRoleArn`.
- **AgentCore Runtime:** the ARN of the runtime execution role.
- **Workstation:** the role that you work as.

Choose one of the following options:

| | Option 1: reader role (recommended) | Option 2: bucket policy |
|---|---|---|
| How | The server assumes a read-only role in the AIOps account | The bucket policy allows the server identity to read |
| Works for | Workstation, Amazon EC2 | Workstation, Amazon EC2, AgentCore Runtime |
| Needs in the MCP server account | `sts:AssumeRole` on the reader role | The read-only policy on the server role |
| Watch for | Nothing extra | Objects that another account wrote need **Bucket owner enforced** object ownership. SSE-KMS keys need a key policy grant |

#### Option 1: Reader role in the AIOps account

Run the following commands in CloudShell in the AIOps account to create the reader role:

```bash
BUCKET=amzn-s3-demo-bucket
PREFIX=ai-log-analyst/
SERVER_ROLE_ARN=arn:aws:iam::888899990000:role/<server-role>   # EC2: InstanceRoleArn. Workstation: your role
cat > /tmp/trust.json <<EOF
{ "Version": "2012-10-17",
  "Statement": [ { "Effect": "Allow", "Principal": { "AWS": "$SERVER_ROLE_ARN" }, "Action": "sts:AssumeRole" } ] }
EOF
aws iam create-role --role-name ai-log-analyst-mcp-datalake-reader --assume-role-policy-document file:///tmp/trust.json \
  --description "SAP AI Log Analyst MCP server: read-only data lake access from another account"
```

Upload `deployment/ai-log-analyst-mcp-reader-policy.json` to CloudShell. Then run the following commands to attach it with your bucket and prefix:

```bash
sed -e "s#amzn-s3-demo-bucket#${BUCKET}#g" -e "s#ai-log-analyst/#${PREFIX}#g" \
  ~/ai-log-analyst-mcp-reader-policy.json > /tmp/reader-policy.json
aws iam put-role-policy --role-name ai-log-analyst-mcp-datalake-reader --policy-name ai-log-analyst-mcp-read-only \
  --policy-document file:///tmp/reader-policy.json
aws iam get-role --role-name ai-log-analyst-mcp-datalake-reader --query Role.Arn --output text
```

Keep the trust policy limited to the one server role. Never trust the whole MCP server account (`arn:aws:iam::<account>:root`). If you must, add an `aws:PrincipalArn` condition for the server role. Keep the maximum session duration at one hour (the default), and turn on S3 data events in the AIOps account.

For SSE-KMS, add `kms:Decrypt` on the key to the role policy. Use the scoped statement from [Deploy on your workstation](#step-2-create-the-read-only-role). The key policy must allow the account to use IAM policies for the key. The default key policy allows it.

On Amazon EC2, run the following command in the MCP server account to update the stack with the reader role. The instance role then gets `sts:AssumeRole` on it.

```bash
aws cloudformation deploy --stack-name ai-log-analyst-mcp --template-file deployment/ai-log-analyst-mcp-ec2.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides \
  DataLakeReaderRoleArn=arn:aws:iam::111122223333:role/ai-log-analyst-mcp-datalake-reader \
  DataLakeBucket=<bucket> DataLakePrefix=<prefix> DataLakeRegion=<region> \
  AppArtifactBucket=<artifact-bucket> AppArtifactKey=<artifact-key> AppArtifactSha256=<sha256>
```

A stack update does not rewrite the files on a running instance. For a new stack, pass `DataLakeReaderRoleArn` on the first deploy. For an existing instance, open a session and run the following commands to set the profile:

```bash
sudo tee /opt/ai-log-analyst-mcp/aws-config >/dev/null <<'EOF'
[profile datalake-reader]
role_arn = arn:aws:iam::111122223333:role/ai-log-analyst-mcp-datalake-reader
credential_source = Ec2InstanceMetadata
region = us-east-1
EOF
sudo sed -i 's|^# AWS_PROFILE: not set.*|AWS_CONFIG_FILE=/opt/ai-log-analyst-mcp/aws-config\nAWS_PROFILE=datalake-reader|' \
  /opt/ai-log-analyst-mcp/ai-log-analyst-mcp.env
sudo chown root:ai-log-analyst-mcp /opt/ai-log-analyst-mcp/aws-config && sudo chmod 0640 /opt/ai-log-analyst-mcp/aws-config
sudo systemctl restart ai-log-analyst-mcp
```

On a workstation, make the profile assume the reader role directly, as in the following example:

```ini
[profile ai-log-analyst-mcp-reader]
role_arn = arn:aws:iam::111122223333:role/ai-log-analyst-mcp-datalake-reader
source_profile = default
region = us-east-1
```

#### Option 2: Bucket policy in the AIOps account

The `put-bucket-policy` command replaces the whole policy. Run the following command to read the existing policy first:

```bash
aws s3api get-bucket-policy --bucket <bucket> --query Policy --output text
```

Merge the following statements into the existing policy:

```json
{
  "Sid": "AiLogAnalystMcpList",
  "Effect": "Allow",
  "Principal": { "AWS": "arn:aws:iam::888899990000:role/<server-role>" },
  "Action": "s3:ListBucket",
  "Resource": "arn:aws:s3:::<bucket>",
  "Condition": { "StringLike": { "s3:prefix": ["<prefix>*"] } }
},
{
  "Sid": "AiLogAnalystMcpRead",
  "Effect": "Allow",
  "Principal": { "AWS": "arn:aws:iam::888899990000:role/<server-role>" },
  "Action": "s3:GetObject",
  "Resource": "arn:aws:s3:::<bucket>/<prefix>*"
}
```

Check the following points for this option:

- **Name a specific role.** Do not use `arn:aws:iam::888899990000:root`, so that only the server can read.
- **Explicit Deny statements win.** A Deny in the existing policy overrides these Allow statements. An example is a Deny limited to an organization or a VPC endpoint.
- **SSE-KMS.** Add a statement to the key policy that allows the server role `kms:Decrypt`. You cannot use the AWS managed key `aws/s3` from another account.
- **Object ownership.** If another account wrote objects and the bucket still uses ACLs, set Object Ownership to **Bucket owner enforced**.
- **Both sides.** The server role in the MCP server account also needs the read-only policy for the bucket. The EC2 stack adds it from `DataLakeBucket`, `DataLakePrefix` and `DataLakeRegion`. On AgentCore Runtime and a workstation, attach the policy to the role yourself.

#### Test the cross-account access

Run the following command from the server folder. On Amazon EC2, use the check command from step 4 of [Deploy on Amazon EC2](#deploy-on-amazon-ec2).

```bash
.venv/bin/python -c "from core import config, s3_client; config.load_config(); print(s3_client.check_bucket_access())"
```

Expect `(True, '')`. Then ask your client to list the workloads in the data lake.

To remove access, delete the reader role or the two bucket policy statements in the AIOps account. For temporary access, add an `aws:CurrentTime` condition with `DateLessThan` to the trust policy or the bucket policy statements.

### Multi-Region data lakes

A RISE with SAP landscape can have log groups in more than one AWS Region. The server reads one data lake: one bucket, one prefix and one Region.

To answer questions about several Regions from one server, use the following settings:

- Let the SAP AI Log Analyst workloads of every Region write to the same data lake bucket and prefix.
- Put the Region in each `data_lake_workload_name`, for example `PRD-EU-<SID>`. The same SID can exist in more than one Region, and `get_issues` merges reports by workload name.

If your data residency rules need a data lake in each Region, deploy one server for each data lake. Connect your MCP client to each server.

## Parameters

The CloudFormation template `deployment/ai-log-analyst-mcp-ec2.yaml` has the following parameters.

The network parameters are the following:

| Parameter | Default | Description |
|---|---|---|
| `AvailabilityZone` | first zone of the Region | Zone for both subnets. It must offer the instance type and the interface endpoints |
| `VpcCidr` | `10.31.0.0/16` | VPC address range |
| `PublicSubnetCidr` | `10.31.0.0/24` | Public subnet, which holds only the NAT gateway |
| `PrivateSubnetCidr` | `10.31.10.0/24` | Private subnet, which holds the instance and the interface endpoints |
| `CreateInterfaceEndpoints` | `true` | Interface endpoints for SSM, SSM Messages, EC2 Messages and AWS STS. `false` sends that traffic through the NAT gateway |
| `EnableVpcFlowLogs` | `true` | Flow logs of rejected traffic to CloudWatch Logs |
| `FlowLogRetentionDays` | `30` | Retention of the flow log group |

The EC2 instance parameters are the following:

| Parameter | Default | Description |
|---|---|---|
| `InstanceType` | `t3.large` | At least 4 GB of memory. For a Graviton type, for example `t4g.large`, also change `LatestAmiId` |
| `LatestAmiId` | `/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64` | Public SSM parameter for the latest Amazon Linux 2023 Amazon Machine Image (AMI) |
| `RootVolumeGiB` | `20` | Encrypted gp3 root volume, from 8 to 200 GiB |
| `PythonVersion` | `3.12` | `3.11`, `3.12` or `3.13`, installed next to the system Python |

The data lake parameters are the following:

| Parameter | Default | Description |
|---|---|---|
| `DataLakeBucket` | required | The bucket of the SAP AI Log Analyst `data_lake_location` |
| `DataLakePrefix` | `ai-log-analyst/` | The path of `data_lake_location` without the bucket, ending with `/`. Blank for the bucket root |
| `DataLakeRegion` | stack Region | Region of the bucket |
| `DataLakeKmsKeyArn` | blank | Grants `kms:Decrypt` on this key for an SSE-KMS bucket |
| `DataLakeReaderRoleArn` | blank | A reader role in another account that the server assumes (option 1) |

The server and package parameters are the following:

| Parameter | Default | Description |
|---|---|---|
| `ServerPort` | `3077` | Port on the instance loopback interface, from 1024 to 65535 |
| `IndexWarmDays` | `30` | Days of recent runs indexed in the background (`INDEX_WARM_DAYS`), from 0 to 366 |
| `AppArtifactBucket`, `AppArtifactKey` | blank | The server package in Amazon S3. Blank creates the instance without the server code |
| `AppArtifactSha256` | blank | SHA-256 of the package. Required when `AppArtifactKey` is set. The install refuses a package that does not match |

The default `t3.large` has 2 vCPUs and 8 GB of memory. That leaves room for the 512 MB object cache and indexing. Types with 4 GB work for small data lakes.

## Configure the server

Settings are environment variables. At startup the server also reads `.env` from its own folder (the folder that holds `server.py`), not from the working folder. A `.env` file cannot set `MCP_TRANSPORT`, `MCP_HOST`, `MCP_CONTAINER_MODE`, `MCP_ALLOWED_HOSTS`, `AWS_PROFILE`, `AWS_CONFIG_FILE`, `AWS_SHARED_CREDENTIALS_FILE`, `AWS_CA_BUNDLE`, `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` or any `AWS_ENDPOINT_URL*` setting. The server compares these names without regard to case. Set them in the environment or on the command line. A variable that is already set in the environment, or in the `env` block of the client, wins over `.env`.

The data lake and credential settings are the following:

| Variable | Default | Description |
|---|---|---|
| `DATALAKE_BUCKET` | required | Bucket that holds the data lake |
| `DATALAKE_PREFIX` | empty | Data lake prefix, ending with `/`. Empty means the bucket root |
| `DATALAKE_REGION` | from the AWS configuration | Region of the bucket |
| `AWS_PROFILE` | default credential chain | Profile on a workstation. Set it in the environment or the client's `env` block, not in `.env`. On Amazon EC2 and AgentCore Runtime, the server uses the instance or execution role |

The reading and caching settings are the following:

| Variable | Default | Description |
|---|---|---|
| `LOG_READ_BUDGET_MB` | `160` | Compressed logs read for each tool call. Beyond this, the newest data is read first and the answer is partial |
| `ANALYSIS_READ_BUDGET_MB` | `96` | Reports read for each tool call |
| `MAX_OBJECT_MB` | `256` | Larger single files are reported as gaps and not read |
| `CONTENT_CACHE_MB` | `512` | In-memory cache of files read. Lower it on small hosts |
| `CATALOG_TTL_S` | `60` | Seconds between listings of the runs of a workload |
| `MCP_MAX_CONCURRENT_CALLS` | `4` | Tool calls that run at the same time. More calls wait |
| `INDEX_DIR` | `./index_cache` | Local run catalog and message index. Use one folder for each data lake |
| `INDEX_WARM_DAYS` | `30` | Days of recent runs indexed in the background at startup and every 15 minutes. `0` turns it off |

The behavior and transport settings are the following:

| Variable | Default | Description |
|---|---|---|
| `ANNOTATORS` | `sap_hana` | Content notes, as a comma-separated list. `none` turns them off |
| `MCP_CALL_LOG` | off | Path of an optional tool-call log in JSON lines |
| `MCP_TRANSPORT` | `stdio` | Default for `--transport` |
| `MCP_HOST` | `127.0.0.1` | Default for `--host` |
| `MCP_PORT` | `3000` | Default for `--port`. The examples in this README use `3077` |
| `MCP_CONTAINER_MODE` | not set | Set to `1` only in the environment of a container. It allows a non-loopback bind inside the container |
| `MCP_ALLOWED_HOSTS` | not set | Container mode only. Extra `Host` header names, as `name:*` or `name:port`, comma-separated. `*` turns the check off, for AgentCore Runtime only |

The server takes the following command-line options:

```bash
python server.py [--transport stdio|streamable-http] [--host 127.0.0.1] [--port PORT]
```

Use `stdio` when the client starts the server. Use `streamable-http` for a server that clients connect to by URL. The host must be `127.0.0.1`, `localhost` or `::1`, except in a container with `MCP_CONTAINER_MODE=1`. The HTTP transport is stateless, so clients keep working across server restarts. The server writes logs to stderr, because stdout carries the MCP protocol with stdio.

The server exits with the following codes:

| Code | Meaning |
|---|---|
| `0` | Stopped normally |
| `1` | Stopped at startup: a configuration error or a refused `--host` |
| `2` | Invalid command-line arguments |

Every call has the following limits:

- Windows can be up to 400 days long.
- Search patterns are case-insensitive regular expressions of up to 500 characters. The server refuses a pattern that repeats a group with another open-ended repeat, such as `(a+)+`.
- `get_analysis` and `get_compressed_logs` return up to 1,000,000 characters for each call. Page with `offset`.
- `get_analyses` returns 15,000 characters for each report by default, up to 100,000, and up to 2,000,000 in total.

The server writes the following local files:

| File or folder | Holds | Rebuilt |
|---|---|---|
| `INDEX_DIR/catalog-v1/` | The scope of every run, one file for each workload | When a run is added, replaced or deleted |
| `INDEX_DIR/v6/` | A small summary of the warnings and errors of each run, with a few sample lines | When the compressed logs of a run change |
| `MCP_CALL_LOG` (optional) | One JSON line for each tool call: tool, arguments, caller, duration and response size | Appended |

The folder is not keyed by bucket. If you point the server at another bucket, set a new `INDEX_DIR`.

On Amazon EC2, the stack writes the following files at first boot:

| Path | Holds |
|---|---|
| `/opt/ai-log-analyst-mcp/ai-log-analyst-mcp.env` | Server settings. Yours to edit after first boot |
| `/opt/ai-log-analyst-mcp/aws-config` | AWS profile for a cross-account reader role |
| `/opt/ai-log-analyst-mcp/app/` | Server code, replaced by every install |
| `/opt/ai-log-analyst-mcp/index_cache/` | Local catalog and message index, the only folder that the service can write |

Stack updates do not change these files. If you update the stack with another bucket, prefix or port, also edit `ai-log-analyst-mcp.env` and restart the service. For another data lake, also delete or move `index_cache/`.

## Connect an MCP client

The following table shows how each client connects:

| Client | How it connects |
|---|---|
| Kiro, Amazon Q Developer, Claude Desktop | Starts the server over stdio from its MCP settings file |
| Any client that takes a URL | `http://127.0.0.1:<port>/mcp`, with the server running over HTTP |
| Server on Amazon EC2 | The same URL, through a Session Manager port forwarding session |
| AgentCore Runtime with IAM | `mcp-proxy-for-aws`, which signs each request with your AWS credentials |
| AWS Quick in the browser | AgentCore Gateway with OAuth, as described in the [AgentCore Runtime guide](deployment/agentcore/README.md) |

Desktop clients that start the server use the following JSON block. Replace `/path/to/mcp-server` with your server folder.

```json
{
  "mcpServers": {
    "ai-log-analyst": {
      "command": "/path/to/mcp-server/.venv/bin/python",
      "args": ["/path/to/mcp-server/server.py", "--transport", "stdio"],
      "env": {
        "AWS_PROFILE": "ai-log-analyst-mcp-reader",
        "DATALAKE_BUCKET": "amzn-s3-demo-bucket",
        "DATALAKE_PREFIX": "ai-log-analyst/",
        "DATALAKE_REGION": "us-east-1",
        "INDEX_DIR": "/path/to/mcp-server/index_cache"
      }
    }
  }
}
```

Use absolute paths, because the client starts the server from its own working folder. On Windows, use `C:\\path\\to\\mcp-server\\.venv\\Scripts\\python.exe` and `C:\\path\\to\\mcp-server\\server.py`.

Each client keeps its settings file in the following place. Client file locations change between versions, so check the client documentation if a path does not match.

| Client | Settings file |
|---|---|
| Kiro | `.kiro/settings/mcp.json` in the workspace, or `~/.kiro/settings/mcp.json` for every workspace |
| Amazon Q Developer | `~/.aws/amazonq/mcp.json`, or `.amazonq/mcp.json` in the workspace |
| Claude Desktop | macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`. Windows: `%APPDATA%\Claude\claude_desktop_config.json` |

Clients that take a URL in the same file use the following block:

```json
{ "mcpServers": { "ai-log-analyst": { "url": "http://127.0.0.1:3077/mcp" } } }
```

An AWS Quick client on the same machine adds `http://127.0.0.1:3077/mcp` as an MCP integration. AWS Quick in the browser connects from the AWS Cloud. It cannot reach a server on your workstation or on a private EC2 instance, so use AgentCore Runtime with OAuth.

For an AWS Quick chat agent, paste [the agent instructions](clients/aws-quick-agent-instructions.md) into the instructions of the agent. After a server update, start a new chat or reconnect the server, so that the client reads the current tool descriptions.

## Verify the deployment

Ask the client the following questions:

1. "List the workloads in the data lake." Expect each workload with its run count, its log time range and a default 7-day window.
2. "List the issues that `<system>` had in the last 7 days." Expect a ranked list of issues. The answer also names the window used and any log groups that were not analyzed.

The server log shows one line for each tool call. With stdio, the client shows the log in its MCP log view. On Amazon EC2, use `sudo journalctl -u ai-log-analyst-mcp`. The first start indexes the last 30 days in the background. Some answers say `partial` for the first few minutes.

## Use the server

The server sends instructions to the assistant with every connection. The assistant chooses the tools. The following table shows the tool that the assistant uses for each kind of question:

| Question | Tool |
|---|---|
| Systems and dates in the data lake | `list_workloads` |
| Issues or security issues of several systems | `get_issues` |
| What the reports said | `get_analyses` |
| When something happened, how many times and on which hosts | `search` with `source="logs"` |
| A walkthrough of a restart or failover | `get_timeline` |
| New errors after a patch or restart | `compare_periods` |
| An error at the same time every day, or a trend | `error_profile` |
| Log coverage of several systems | `compare_workloads` |
| One run in detail | `find_runs`, then `get_manifest`, `get_analysis` or `get_compressed_logs` |

The server also offers a `health://status` resource. It returns the status, the server version, the time of the check and whether Amazon S3 is reachable. Every tool parameter and output field is in the [technical reference](ai-log-analyst-mcp-technical-reference.md).

The assistant follows these rules:

- **Reports first.** For issue questions across more than one system or more than about 2 days, the assistant answers from the reports. Then it offers a detailed log search on the items that you pick.
- **Logs for narrow questions.** For one system, hours to a few days, or a specific event, it uses `search`, `get_timeline` and `compare_periods`.
- **Coverage before conclusions.** It checks coverage before it says that something did not happen or that a system is healthy.
- **Final severity in reports.** Severity labels in compressed logs are an early classification.

Use the following tips for good questions:

- **Name the systems and dates.** Short names work, and dates are UTC. `2026-11-04` means the whole UTC day. `2026-11-04T02:00:00Z` is an exact time, and an end time is exclusive.
- **Name the item for a detailed log search.** Use the identifiers from the first answer. Example: "Show me the log lines for the failed SYSTEM logins on QAS on November 2."
- **Use shorter windows for log questions.** A day or less gives complete timelines and exact counts.

The answers use the following terms:

| The answer says | It means |
|---|---|
| Based on the SAP AI Log Analyst reports | The answer came from the reports. Ask for a detailed log search to check a finding |
| Not analyzed, or no data for a log group | The reports had little or no log data for that area. The area is unknown, and not clean |
| Partial | The window held more data than one call reads. Ask again with a shorter window |
| Seen on several systems | The same issue appears in the reports of two or more systems |
| Verify authorization | The reports describe it as likely routine. Check that it was authorized |
| Counts from reports | Numbers of reports that mention the issue, and not log events |

Every window tool returns a `coverage` block with the following gap reasons:

| Reason | Meaning |
|---|---|
| `no_run` | No run covers this log group for this time |
| `zero_lines` | Runs covered the log group but found no log lines |
| `inaccessible` | SAP AI Log Analyst did not get access to the log group in another account |
| `no_data_run` | The run found no log lines at all |
| `not_in_compressed_logs` | Log lines were found, but the group has no compressed output |
| `not_written` | The run did not write this file |
| `object_missing` | The manifest lists the file, but it was deleted |
| `too_large` | The file is larger than `MAX_OBJECT_MB` |
| `budget` | Not read in this call, because the window holds more data than one call reads |
| `changed`, `missing` | The file was replaced or deleted during the read. Ask again |
| `index_pending` | The local message index is still being built. Ask again shortly |

## Operate

The following table lists the common tasks:

| Task | How |
|---|---|
| Credentials expire | Refresh them as you normally do, for example `aws sso login`. The server picks them up without a restart |
| Service status | `sudo systemctl status ai-log-analyst-mcp --no-pager` |
| Follow the log | `sudo journalctl -u ai-log-analyst-mcp -f` |
| Restart after a settings change | `sudo systemctl restart ai-log-analyst-mcp` |
| Stop or start | `sudo systemctl stop ai-log-analyst-mcp` or `sudo systemctl start ai-log-analyst-mcp` |
| Prebuild the index | `.venv/bin/python scripts/build_index.py --days 30` |
| Cache size | About 17 to 33 MB of index and 2.5 MB of catalog for each workload, for 30 days of hourly runs. You can delete `INDEX_DIR`, and the server rebuilds it |

The service restarts by itself when it stops with an error. systemd limits it to 75% of the instance memory and 256 tasks.

To upgrade the server on Amazon EC2, follow these steps:

1. Build the new package in CloudShell as in step 1 of [Deploy on Amazon EC2](#deploy-on-amazon-ec2), then upload it and compute its checksum:

   ```bash
   aws s3api put-object --bucket <artifact-bucket> --key packages/ai-log-analyst-mcp.tar.gz \
     --body ~/ai-log-analyst-mcp.tar.gz --query ETag --output text \
     --expected-bucket-owner "$(aws sts get-caller-identity --query Account --output text)"
   sha256sum ~/ai-log-analyst-mcp.tar.gz
   ```

2. Run the installer on the instance. It replaces `app/`, keeps the old copy as `app.old`, restarts the service and prints the installed version.

   ```bash
   sudo /usr/local/sbin/ai-log-analyst-mcp-install-app <artifact-bucket> packages/ai-log-analyst-mcp.tar.gz <sha256>
   ```

3. On each workstation, reconnect the server in the client and start a new chat.

To roll back, run the following command on the instance:

```bash
sudo bash -c 'cd /opt/ai-log-analyst-mcp && rm -rf app.bad && mv app app.bad && mv app.old app && systemctl restart ai-log-analyst-mcp'
```

The cache stays valid across upgrades. A version that changes the cache format uses a new folder in `index_cache/` and rebuilds it.

## Troubleshoot

The following table lists common problems, their causes and fixes:

| Symptom | Cause and fix |
|---|---|
| `Configuration error: DATALAKE_BUCKET environment variable is required` | `.env` is missing or not in the server folder. Create it, or set the variables in the `env` block of the client |
| `DATALAKE_PREFIX must end with '/'` | Add the `/`, or leave the prefix empty for the bucket root |
| `Refusing to bind to ...` | `--host` is not a loopback address. Keep the default and use a tunnel, or use the container deployment |
| `AccessDenied` when you assume the role | The trust policy names another principal. Check `ME` in step 2 of the workstation deployment |
| `AccessDenied` on `ListObjectsV2` | The `s3:prefix` condition does not cover `<prefix>*`, or an explicit Deny in the bucket policy applies |
| `AccessDenied` on `GetObject` | The object resource does not cover the prefix, or the bucket uses SSE-KMS without `kms:Decrypt` |
| `ExpiredToken` | The credentials expired. Refresh them. No restart is needed |
| `workload_not_found` | The name is wrong, or a short name matches several workloads. The error lists the valid names |
| No workloads listed | Wrong bucket, prefix or Region, or SAP AI Log Analyst has not written data lake records yet |
| Answers say `partial` | The window holds more data than one call reads, or the index is still building. Narrow the window, or ask again in a minute |
| Answers are out of date after a run | Runs are listed at most every `CATALOG_TTL_S` seconds. Ask again after a minute |
| `address already in use` | Another process uses the port. Stop it, or choose another `--port` |
| The client shows no tools, or no new tool | Check the paths and the MCP log of the client. Start a new chat, or reconnect the server |
| `Session terminated` or 404 on `/mcp` | The client uses the wrong URL or an old server. The endpoint is `http://127.0.0.1:<port>/mcp` |
| Slow first answers | The catalog and index are being built. Prebuild them with `scripts/build_index.py --days 30` |
| Stack fails on `ServerInstance` | Read `/var/log/cfn-init.log` and `/var/log/cfn-init-cmd.log`. Check the NAT gateway route to CloudFormation and the Amazon Linux 2023 repositories, and the `PythonVersion` value |
| Installer: `server.py not found in the package` | Build the archive from the folder that holds `server.py` |
| Installer: `no SHA-256 given` or `package SHA-256 mismatch` | Pass the right `sha256sum` of the package, or upload the package again |
| Installer: `requirements.txt has lines other than pinned packages` | Only `name==version` lines and comments are allowed |
| Service `inactive` with `ConditionPathExists` | The code is not installed. Run the installer |
| Service restarts in a loop | `journalctl -u ai-log-analyst-mcp` shows the error, for example a `Configuration error` in the settings file |
| `TargetNotConnected` | SSM Agent cannot reach Systems Manager yet. Wait a few minutes, then check the interface endpoints or the NAT route |
| `AccessDeniedException` on `StartSession` | The IAM policy of the user does not allow the instance or the port forwarding document |
| `SessionManagerPlugin is not found` | Install the Session Manager plugin on your workstation |
| The client cannot connect while port forwarding runs | The service is down, or the client uses another port than `localPortNumber` |
| `ExpiredToken` on Amazon EC2 with a reader role | Check that `credential_source = Ec2InstanceMetadata` is in `aws-config` |

For AgentCore Runtime problems, see the [AgentCore Runtime guide](deployment/agentcore/README.md).

## Key design decisions

The design rests on the following decisions:

- **Runs found by their own time range.** SAP AI Log Analyst files a run under the date its log range ends. The server lists every run of a workload and picks the runs that overlap the window.
- **Each event counted once.** Lines with their own timestamp are counted exactly. Template counts take the larger count for each stretch of time. Counts marked `count_approximate` were spread over the time range of a run.
- **Fixed read budget.** A bounded read keeps the cost and memory of each call predictable. The answer says exactly what was not read.
- **ETag checks.** Every read checks the ETag that the object was listed with, so a replaced file is never stale.
- **Local message index.** A small summary of the warnings and errors of each run answers questions across many days. The server does not read every log file again.
- **Stateless HTTP.** The server keeps no session for each client, which suits Session Manager tunnels and AgentCore Runtime.
- **Content notes only.** The optional `sap_hana` annotator explains SAP HANA dump-file sections. Notes never change counts or ranking.

## Security

The following table lists the security controls in the code and the template:

| Control | Description |
|---|---|
| Read-only tools | 12 tools that only list and read S3 objects. No write, shell, URL or file-path tools |
| Least-privilege IAM | `s3:ListBucket` with an `s3:prefix` condition and `s3:GetObject` on the prefix only. No write actions |
| Scoped AWS KMS access | On Amazon EC2, `kms:Decrypt` applies only to S3 requests in the data lake Region for the data lake bucket |
| Loopback only | stdio by default. HTTP listens on `127.0.0.1`. The server refuses other hosts unless `MCP_CONTAINER_MODE=1` |
| DNS rebinding protection | The MCP SDK checks the `Host` and `Origin` headers. Container mode adds only the names in `MCP_ALLOWED_HOSTS` |
| No inbound path on Amazon EC2 | No inbound security group rules, no public IP and no key pair. Session Manager only, and IMDSv2 required |
| Hardened service on Amazon EC2 | A `nologin` service user, root-owned code and virtual environment, `NoNewPrivileges`, `ProtectSystem=strict`, no capabilities, a system call filter, and memory and task limits |
| Package integrity on Amazon EC2 | The installer checks the SHA-256, refuses symbolic links and unpinned requirements, and installs wheels only |
| Untrusted content handling | The server removes hidden and bidirectional control characters, starts each result with a `content_notice` field, and tells the assistant never to follow instructions in log text |
| Generic errors | Tool errors return the S3 error code only. Details are in the server log |
| Bounded cost per call | Fixed read budgets, 4 concurrent calls, and regular expression length, nested-repeat and 2 second match limits |
| Private local files | The cache and the call log are readable by the server user only. The Amazon Elastic Block Store (Amazon EBS) root volume on Amazon EC2 is encrypted |

### Local HTTP transport

The HTTP transport has no token and no other authentication. Every program on the machine can reach `127.0.0.1`, including the users of an open Session Manager tunnel. Follow these rules:

- **On a workstation, use stdio.** Use the HTTP transport only on a single-user machine.
- **For remote access, use Session Manager port forwarding only.** Never bind the server to another interface or publish the port on all interfaces. Never open the port in a security group or put it behind a load balancer.
- **In a container, publish the port to `127.0.0.1` only.** `MCP_ALLOWED_HOSTS=*` is safe only behind ingress that authenticates every request, such as AgentCore Runtime.

### Per-deployment role scoping

Everyone who can call the server can read the whole data lake prefix through it. The IAM role of the server sets the most that any caller can read. Follow these rules:

- **One role for each deployment.** Give each workstation, stack or runtime its own role, scoped to one bucket and one prefix. Do not share a role across deployments or data lakes.
- **Read only.** Grant only `s3:ListBucket` with the `s3:prefix` condition, `s3:GetObject` on the prefix and, for SSE-KMS, `kms:Decrypt` on the key. Never grant `s3:PutObject`, `s3:DeleteObject` or other write actions.
- **No administrator profiles.** Do not run the server with an administrator profile.
- **One server for each data lake.** Use a separate `.env`, `INDEX_DIR` and port for each data lake.

### IAM permissions

The server needs the following permissions:

| Needed for | Actions | Resource |
|---|---|---|
| Always | `s3:ListBucket` | The bucket, with an `s3:prefix` condition for the data lake prefix |
| Always | `s3:GetObject` | `arn:aws:s3:::<bucket>/<prefix>*` |
| SSE-KMS data lake | `kms:Decrypt` | The key |
| Data lake in another account | `sts:AssumeRole` on a reader role, or a bucket policy that allows the server role | The role or the bucket |

The file `deployment/ai-log-analyst-mcp-reader-policy.json` holds the following policy:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListDataLake",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::amzn-s3-demo-bucket",
      "Condition": { "StringLike": { "s3:prefix": ["ai-log-analyst/*"] } }
    },
    {
      "Sid": "ReadDataLake",
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::amzn-s3-demo-bucket/ai-log-analyst/*"
    }
  ]
}
```

For a data lake at the bucket root, use `"s3:prefix": ["manifests/*", "analysis/*", "compressed-logs/*"]`, and three `GetObject` resources for the same paths. The EC2 template does this when `DataLakePrefix` is blank.

### Data lake bucket settings

The server trusts the manifests and reports in the data lake. Protect the bucket that SAP AI Log Analyst writes to:

- **Only the SAP AI Log Analyst role writes to the prefix.** No other principal needs `s3:PutObject`, `s3:DeleteObject` or `s3:DeleteObjectVersion` on the prefix. This includes the role of this server.
- **Turn on bucket versioning.** Then you can recover a replaced or deleted report. Only an administrator needs `s3:PutBucketVersioning` and `s3:PutLifecycleConfiguration` on the bucket, because a principal with either action can suspend versioning or expire old versions.
- **Turn on Amazon S3 data events in AWS CloudTrail** for writes to the prefix. Then you can see who changed an object.
- **Deny requests that do not use TLS.** This server always uses HTTPS. The policy protects the other clients of the bucket.

The following bucket policy has three statements. The first denies requests without TLS. The second denies writes and version deletes on the prefix by any principal other than the SAP AI Log Analyst role. The third denies changes to versioning and lifecycle rules by any principal other than an administrator role. Replace the bucket, prefix and roles. Keep a break-glass role in each `ArnNotEquals` list, because the statements also deny administrators.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DenyInsecureTransport",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:*",
      "Resource": ["arn:aws:s3:::amzn-s3-demo-bucket", "arn:aws:s3:::amzn-s3-demo-bucket/*"],
      "Condition": { "Bool": { "aws:SecureTransport": "false" } }
    },
    {
      "Sid": "OnlyAnalystRoleWritesDataLake",
      "Effect": "Deny",
      "Principal": "*",
      "Action": ["s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion"],
      "Resource": "arn:aws:s3:::amzn-s3-demo-bucket/ai-log-analyst/*",
      "Condition": { "ArnNotEquals": { "aws:PrincipalArn": [
        "arn:aws:iam::111122223333:role/<ai-log-analyst-role>",
        "arn:aws:iam::111122223333:role/<break-glass-role>" ] } }
    },
    {
      "Sid": "OnlyAdminChangesVersioningAndLifecycle",
      "Effect": "Deny",
      "Principal": "*",
      "Action": ["s3:PutBucketVersioning", "s3:PutLifecycleConfiguration"],
      "Resource": "arn:aws:s3:::amzn-s3-demo-bucket",
      "Condition": { "ArnNotEquals": { "aws:PrincipalArn": [
        "arn:aws:iam::111122223333:role/<bucket-admin-role>",
        "arn:aws:iam::111122223333:role/<break-glass-role>" ] } }
    }
  ]
}
```

### Your responsibilities

You own the following controls:

- **Who can call the server.** Grant `ssm:StartSession` for port forwarding, or `bedrock-agentcore:InvokeAgentRuntime`, as you grant read access to the data lake. For JWT on AgentCore Runtime, set `allowedClients`, and set `allowedScopes` when your identity provider issues scopes. Set `allowedAudience` only if your identity provider puts `aud` in access tokens. An Amazon Cognito access token carries `aud` only when the application requested a resource binding.
- **The MCP client and model.** Log lines and report text reach your MCP client and its model provider. SAP logs can hold user IDs, host names and IP addresses. Use a client and model that your organization approves for that data. Use the server for system troubleshooting. Do not use it to monitor or evaluate individual users.
- **Prompt injection.** Log lines can contain text that an attacker chose, and a model wrote the reports. Treat answers as advice. Do not connect this server to a client with tools that change systems or send data, unless a person approves each action. The tool annotations (`readOnlyHint`, `openWorldHint`) are hints for the client, not security controls.
- **Local files.** The index and the call log hold samples of log lines and question details. Keep them on encrypted storage and out of source control.
- **AI-generated content.** Verify findings before you act on production systems.

The following residual risks remain. The EC2 security group allows outbound TCP 443 to any address, for AWS APIs, the Amazon Linux repositories and PyPI. The S3 gateway endpoint uses the default policy, because a restrictive policy breaks the Amazon Linux package repositories. The VPC flow log records rejected traffic only, so traffic that leaves through the TCP 443 egress is not recorded. The tool-call log does not record the IAM or OAuth identity of the caller.

## Secure administration and operations

Grant users only what port forwarding needs. The following policy allows port forwarding sessions to one instance, and no shell sessions:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PortForwardToMcpServer",
      "Effect": "Allow",
      "Action": "ssm:StartSession",
      "Resource": [
        "arn:aws:ec2:us-east-1:111122223333:instance/<instance-id>",
        "arn:aws:ssm:us-east-1::document/AWS-StartPortForwardingSession"
      ],
      "Condition": { "BoolIfExists": { "ssm:SessionDocumentAccessCheck": "true" } }
    },
    {
      "Sid": "ManageOwnSessions",
      "Effect": "Allow",
      "Action": ["ssm:TerminateSession", "ssm:ResumeSession"],
      "Resource": "arn:aws:ssm:*:*:session/${aws:userid}-*"
    }
  ]
}
```

The stack removes EC2 Instance Connect and turns off sshd on the instance, so a port-forwarding session to port 22 reaches nothing. If you use your own AMI, do the same. Or limit port forwarding to the server port with a custom Session Manager document.

Use the following practices for administration:

- **Administrators use `SsmStartSession`.** Only administrators need shell sessions on the instance. Grant shell sessions and `ssm:SendCommand` to administrators only. Limit them to this instance by tag with an `ssm:resourceTag/<key>` condition.
- **Session logging.** In the Session Manager preferences, turn on session logging to an encrypted CloudWatch Logs log group or S3 bucket. Set an AWS KMS key for session data.
- **Session timeout.** Sessions end after the Session Manager idle timeout, 20 minutes by default. Start the command again, or raise the timeout in the Session Manager preferences.
- **Several users.** Each user opens their own port forwarding session. Large windows from several users at once use more memory.
- **Patching.** The instance is configured once, at first boot. Keep the operating system and SSM Agent up to date. In an administrator session, run `sudo dnf check-release-update` to find the newest release version. Then run `sudo dnf upgrade --releasever=<release-version> -y` and restart the instance. Or use Systems Manager Patch Manager. Use SSM Agent 3.3.4851.0 or later. Check the version with `rpm -q amazon-ssm-agent`.
- **Package updates.** Always pass the SHA-256 to the installer. `ALLOW_UNVERIFIED_PACKAGE=1` installs an unverified package. Do not use it outside a test.
- **Access reviews.** Review the users with port forwarding policies, and the cross-account role or bucket policy statements, on a regular basis.

## Monitoring and alerting

The server and the stack give you the following signals:

| Signal | Where |
|---|---|
| One log line for each tool call, with tool, arguments, response size, duration and caller | stderr, the journal on Amazon EC2, or the CloudWatch Logs of the runtime |
| Startup line `SAP AI Log Analyst MCP server 1.0.0 ...` | The same log |
| Optional call log in JSON lines | `MCP_CALL_LOG`. On Amazon EC2, use a path in `/opt/ai-log-analyst-mcp/index_cache/` |
| Health check | The `health://status` resource |
| Rejected network traffic | The VPC flow log group `/vpc/<stack>/flow-logs` |
| Data lake reads | Amazon S3 data events in AWS CloudTrail, if you turn them on for the bucket |
| Session starts | CloudTrail, and Session Manager session logging if you turn it on |

The `caller` field holds `stdio`, or for HTTP the peer address and the session, trace and user-agent headers. The server never logs credentials or tokens. To find the IAM or OAuth identity, match the session ID or time with CloudTrail or the AgentCore Runtime logs.

The template does not create alarms and does not send the journal to CloudWatch Logs. To keep an audit trail and alert on service failures, send the journal of the `ai-log-analyst-mcp` unit to CloudWatch Logs. Create the log group with a retention period and an AWS KMS key (`aws logs create-log-group --log-group-name <name> --kms-key-id <key-arn>`, then `aws logs put-retention-policy`). The Amazon CloudWatch agent reads the systemd journal with the `journald` section of its configuration, where `units` limits the entries to this service. The instance role needs permission to write to that log group. Each log line holds the caller field. Match it with CloudTrail to find the IAM identity.

## Cost estimate

The following table is an estimate for `us-east-1` at On-Demand prices, in US dollars. Confirm the prices for your Region with the AWS Pricing Calculator.

| Option | Main cost items | Estimate |
|---|---|---|
| Workstation | S3 requests only | Less than USD 1 a month for typical use |
| Amazon EC2 | `t3.large` instance (about USD 60), NAT gateway (about USD 33 plus data), 4 interface endpoints (about USD 29 in one Availability Zone), 20 GB gp3 (about USD 2), flow logs and S3 requests | About USD 125 to 140 a month |
| AgentCore Runtime | Compute and memory for each use, and S3 requests | Depends on the number of sessions |

Set `CreateInterfaceEndpoints=false` to save the endpoint cost. Session Manager and AWS STS traffic then goes through the NAT gateway. A data lake in another Region adds NAT data processing and inter-Region transfer. Delete the stack or the runtime when you no longer need it.

## Clean up

Run the following commands to remove the workstation deployment:

```bash
aws iam delete-role-policy --role-name ai-log-analyst-mcp-reader --policy-name ai-log-analyst-mcp-read-only
aws iam delete-role --role-name ai-log-analyst-mcp-reader
```

Then remove the profile, the client settings and the server folder. The `index_cache/` folder holds samples of log lines.

Run the following commands to remove the EC2 deployment:

```bash
aws cloudformation delete-stack --stack-name "$STACK"
aws cloudformation wait stack-delete-complete --stack-name "$STACK"
aws s3 rb "s3://${ART_BUCKET}" --force      # optional: the package bucket is not part of the stack
```

Deleting the stack deletes the instance, its volume with the cache, the VPC, the endpoints, the roles and the flow log group. Also remove the port forwarding policies of the users, and any cross-account role or bucket policy statements in the AIOps account.

For AgentCore Runtime, delete the runtime and the Amazon Elastic Container Registry (Amazon ECR) repository. Also delete the Gateway and Amazon Cognito resources if you created them, and the data lake policy of the execution role.

## Documentation

The following documents hold reference material:

- [Technical reference](ai-log-analyst-mcp-technical-reference.md): every tool parameter and output field, internals and design rules, for developers.
- [Data lake structure reference](ai-log-analyst-data-lake-structure-reference.md): the format of the data lake that SAP AI Log Analyst writes.
- [Data lake contract](data-lake-contract.md): the format rules that the server relies on, with contract IDs and known limits.
- [Container guide](deployment/container/README.md): image requirements and container settings.
- [AgentCore Runtime guide](deployment/agentcore/README.md): deployment, client connection and troubleshooting on AgentCore Runtime.
- [AWS Quick agent instructions](clients/aws-quick-agent-instructions.md): text to paste into an AWS Quick chat agent.

## Owner and security issue reporting

This sample is maintained by AWS for SAP specialist Solutions Architects. Report bugs and questions as GitHub issues in this repository.

If you discover a potential security issue in this project, notify AWS Security through the [vulnerability reporting page](https://aws.amazon.com/security/vulnerability-reporting/). Do not create a public GitHub issue.

## Notices

Customers are responsible for making their own independent assessment of the information in this Guidance. This Guidance: (a) is for informational purposes only, (b) represents AWS current product offerings and practices, which are subject to change without notice, and (c) does not create any commitments or assurances from AWS and its affiliates, suppliers or licensors. AWS products or services are provided "as is" without warranties, representations, or conditions of any kind, whether express or implied. AWS responsibilities and liabilities to its customers are controlled by AWS agreements, and this Guidance is not part of, nor does it modify, any agreement between AWS and its customers.

This server is sample code for demonstration and reference. It is not intended for production use without your own review, testing and security assessment.

The analysis reports that this server returns were written by third-party models through Amazon Bedrock. The answers that your MCP client builds from them are AI-generated. You are responsible for your use of these outputs. Perform your own independent assessment of the models and verify findings before you act on production systems.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/blob/main/LICENSE) file.

## Revision history

The following table lists the changes to this README:

| Date | Change |
|---|---|
| 2026-12-20 | Restructured to the common section order and the documentation style rules. |
| 2026-12-21 | Separated the AIOps account and the MCP server account in the cross-account section. Removed a file row from the layout. Described how the SAP AI Log Analyst relates to this folder. Replaced the package upload with a clone. |
