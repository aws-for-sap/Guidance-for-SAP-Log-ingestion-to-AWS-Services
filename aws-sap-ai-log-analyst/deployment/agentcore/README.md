<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst on Amazon Bedrock AgentCore Runtime

This folder holds the files for deployment option B. The [main README](../../README.md#option-b-amazon-bedrock-agentcore-runtime) has the deployment steps. This README is the reference for the AWS Identity and Access Management (IAM) policies, the build files, the invoke payload and the recovery steps.

In this option, the analyst runs as a container on Amazon Bedrock AgentCore Runtime. It queries your Amazon CloudWatch log groups with CloudWatch Logs Insights and analyzes them with Amazon Bedrock. It writes a report, an HTML dashboard and a run log to Amazon Simple Storage Service (Amazon S3). Only the runtime calls Amazon Bedrock.

## How it works

Figure 1: SAP AI Log Analyst architecture for deployment option B (Amazon Bedrock AgentCore Runtime)

![Architecture diagram of the SAP AI Log Analyst on Amazon Bedrock AgentCore Runtime, started by a client or a schedule](architecture-agentcore.png)

The figure shows one run. A client, a cron host or Amazon EventBridge Scheduler invokes the runtime. The runtime reads its configuration from the Amazon S3 data lake bucket and writes the report, the dashboard and the run log to it. Operators upload the configuration to the bucket. It assumes a reader role to query Amazon CloudWatch Logs in the Ingestion account of each of two other Regions. It invokes Amazon Bedrock and, optionally, publishes the report to an Amazon Simple Notification Service (Amazon SNS) topic. A client downloads the outputs from the bucket unless it runs with `--no-tail`. The figure does not draw this download. The figure does not draw the deploy path or the IAM roles.

A run follows these steps:

1. A caller, such as the client `client/run_ai_log_analyst.py`, calls `InvokeAgentRuntime` with a JSON payload. The caller holds invoke-only permission (R2).
2. The entrypoint wrapper `stage/agentcore_entrypoint.py` checks the payload and returns `{"status":"started"}` in seconds.
3. The wrapper runs the unchanged program `app/ai-log-analyst-v5-8-5.py` as a child process, in a working folder under `/tmp`. While it runs, `/ping` reports `HealthyBusy`.
4. The program runs as the runtime execution role (R1). It reads its config from Amazon S3 and queries the log groups. For log groups in an Ingestion account, it uses a reader role.
5. The program calls Amazon Bedrock, then writes the report, the dashboard and the run log to Amazon S3.
6. The caller polls the same session for the log tail, then downloads the outputs from Amazon S3.

The container answers `GET /ping` and `POST /invocations` on port 8080. A run takes about 10 to 50 minutes. A synchronous invoke times out after 15 minutes, and an asynchronous task can run for up to 8 hours. Each run is stateless.

## Files

The folder holds these files:

| Path | Purpose |
|---|---|
| `architecture-agentcore.png`, `.drawio`, `.svg`, `.tsx` | The figure in the section How it works, its editable source, its vector copy and the scene that draws it |
| `configure_launch.py` | Starter toolkit launcher. It builds the ARM64 image and creates or updates the runtime |
| `stage/agentcore_entrypoint.py` | Entrypoint wrapper that implements the AgentCore contract and runs the program |
| `stage/requirements.txt` | Pinned container dependencies: boto3, PyYAML, requests, drain3 and bedrock-agentcore |
| `stage/app/` | Not in the repository. You copy the program and the three prompt files here before the build |
| `sample-config/` | Sample workload and customer defaults YAML, which you edit and upload to Amazon S3 |
| `client/` | `run_ai_log_analyst.py`, the client that starts a run, shows the log and downloads the outputs |

The file `sample-config/ai-log-analyst-customer-defaults.yaml` has the same name as the file `ai-log-analyst-customer-defaults.yaml` in the repository root. The two files differ. The root file is the full defaults file for option A and option C. The sample file is the shorter defaults file that this option uploads to Amazon S3.

Keep `configure_launch.py` outside `stage/`. The toolkit uses `stage/` as the build context, so a file inside it goes into the image. `stage/app/` must hold exactly one program file and the three prompt files of the same release.

The wrapper finds the program at `app/ai-log-analyst-v5-8-5.py`, next to itself. It copies the three prompt files into the working folder of each run. Leave `prompt_template_location` unset in the config.

## Configuration

The two YAML files live in Amazon S3 under `s3://<BUCKET>/ai-log-analyst/config/`. This workload file shows the settings that this option needs:

```yaml
customer_defaults_location: "s3://<BUCKET>/ai-log-analyst/config/"
output_locations: "s3://<BUCKET>/ai-log-analyst/output/"
log_locations:
  - "/tmp/ai-log-analyst/log"
  - "s3://<BUCKET>/ai-log-analyst/log/"
default_assume_role_arn_on_all_cw_log_groups: "arn:aws:iam::444455556666:role/ai-log-analyst-cw-reader"
cloudwatch_log_groups_to_process:
  - cloudwatch_log_group: "/sap/prd/os/messages"
number_of_days_to_look_back: 1
```

These rules apply:

- `customer_defaults_location` is required for configs in Amazon S3.
- Keep the local `/tmp` path in `log_locations`, so that the run log is complete. The program builds the log locally and uploads it.
- The S3 locations must be under `ai-log-analyst/` in a bucket that R1 can write.
- The sample `sample-config/my-workload.yaml` names the reader role `ai-log-analyst-cw-reader`, the role that the README creates. Replace `<INGESTION_ACCT>` with the Ingestion account ID, or remove the line when all log groups are in the AIOps account.
- Direct email is not available, because the container has no mail transfer agent. Use Amazon SNS instead.

## IAM roles

The option uses five roles. The examples use the AIOps account ID `111122223333` and the Ingestion account ID `444455556666`. Replace them with your IDs. Replace `<REGION>` with the AIOps Region, for example `us-east-1`. An administrator creates R1 and R4 before the deploy, because R3 cannot create roles.

### Runtime execution role (R1)

This role is the identity of the container, and the only role that calls Amazon Bedrock. Save this permissions policy as `r1-policy.json`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "BedrockInvoke", "Effect": "Allow",
      "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      "Resource": [
        "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-sonnet-4-6*",
        "arn:aws:bedrock:us-east-2::foundation-model/anthropic.claude-sonnet-4-6*",
        "arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-sonnet-4-6*",
        "arn:aws:bedrock:*:111122223333:inference-profile/us.anthropic.claude-sonnet-4-6*"
      ] },
    { "Sid": "BedrockGuardrail", "Effect": "Allow",
      "Action": ["bedrock:ApplyGuardrail"],
      "Resource": "arn:aws:bedrock:<REGION>:111122223333:guardrail/*" },
    { "Sid": "StsCallerIdentity", "Effect": "Allow",
      "Action": "sts:GetCallerIdentity", "Resource": "*" },
    { "Sid": "AssumeCrossAccountReaders", "Effect": "Allow",
      "Action": ["sts:AssumeRole"],
      "Resource": "arn:aws:iam::444455556666:role/ai-log-analyst-cw-reader" },
    { "Sid": "LocalLogsDescribe", "Effect": "Allow",
      "Action": ["logs:DescribeLogGroups"],
      "Resource": "arn:aws:logs:<REGION>:111122223333:log-group:*" },
    { "Sid": "LocalLogsInsightsStartQuery", "Effect": "Allow",
      "Action": ["logs:StartQuery"],
      "Resource": [
        "arn:aws:logs:<REGION>:111122223333:log-group:<LOG_PATTERN>",
        "arn:aws:logs:<REGION>:111122223333:log-group:<LOG_PATTERN>:*"
      ] },
    { "Sid": "LogsInsightsGetResults", "Effect": "Allow",
      "Action": ["logs:GetQueryResults", "logs:StopQuery"],
      "Resource": "*" },
    { "Sid": "BedrockFirstUseModelSubscribe", "Effect": "Allow",
      "Action": ["aws-marketplace:Subscribe", "aws-marketplace:ViewSubscriptions"],
      "Resource": "*" },
    { "Sid": "S3ConfigAndOutput", "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
      "Resource": [
        "arn:aws:s3:::<BUCKET>",
        "arn:aws:s3:::<BUCKET>/ai-log-analyst/*"
      ] },
    { "Sid": "DenyConfigWrites", "Effect": "Deny",
      "Action": ["s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::<BUCKET>/ai-log-analyst/config/*" },
    { "Sid": "SnsPublishNotifications", "Effect": "Allow",
      "Action": ["sns:Publish"],
      "Resource": "arn:aws:sns:<REGION>:111122223333:<TOPIC_NAME>" }
  ]
}
```

These notes apply to R1:

- `DenyConfigWrites` stops R1 from writing or deleting configs in `config/`. Whoever can change a config controls the gateway URL, the reader role, the recipients and the prompts. Operators upload configs with their own credentials, as in the deploy steps. Keep `output_locations` and `log_locations` outside `config/`, because the storage check writes a test object there. If you remove the statement, R1 can rewrite its own configs.
- `s3:DeleteObject` is required. The program writes and deletes a test object during its storage check.
- The Region list follows the model. The default `us.` profile routes to `us-east-1`, `us-east-2` and `us-west-2`. For another profile or model, change the ARNs and the model access.
- Remove `BedrockGuardrail` when you use no guardrail, and `SnsPublishNotifications` when Amazon SNS is off.
- Remove `BedrockFirstUseModelSubscribe` after the first successful run.
- For server-side encryption with AWS Key Management Service (AWS KMS) keys, add `kms:GenerateDataKey` and `kms:Decrypt` on the key ARN. Allow the role in the key policy.
- `<LOG_PATTERN>` limits the log groups in the AIOps account, for example `/sap/*`. `GetQueryResults` stays `*`, because it takes a query ID.

Save this trust policy as `r1-trust.json`:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "AgentCoreRuntimeAssume", "Effect": "Allow",
    "Principal": { "Service": "bedrock-agentcore.amazonaws.com" },
    "Action": "sts:AssumeRole",
    "Condition": {
      "StringEquals": { "aws:SourceAccount": "111122223333" },
      "ArnLike": { "aws:SourceArn": "arn:aws:bedrock-agentcore:<REGION>:111122223333:*" }
    }
  }]
}
```

Create the role with these commands:

```bash
aws iam create-role --role-name AmazonBedrockAgentCore-aila-exec \
  --assume-role-policy-document file://r1-trust.json
aws iam put-role-policy --role-name AmazonBedrockAgentCore-aila-exec \
  --policy-name AILogAnalystRuntime --policy-document file://r1-policy.json
```

`configure_launch.py` passes this role with `execution_role=` and `auto_create_execution_role=False`. Policy changes apply on the next run, with no redeploy.

### CodeBuild role (R4)

AWS CodeBuild builds the ARM64 image with this role. Save this trust policy as `r4-trust.json`:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "Service": "codebuild.amazonaws.com" },
    "Action": "sts:AssumeRole",
    "Condition": { "StringEquals": { "aws:SourceAccount": "111122223333" } }
  }]
}
```

Save this permissions policy as `r4-policy.json`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "EcrAuth", "Effect": "Allow", "Action": ["ecr:GetAuthorizationToken"], "Resource": "*" },
    { "Sid": "EcrPush", "Effect": "Allow",
      "Action": ["ecr:BatchCheckLayerAvailability","ecr:BatchGetImage","ecr:GetDownloadUrlForLayer","ecr:PutImage","ecr:InitiateLayerUpload","ecr:UploadLayerPart","ecr:CompleteLayerUpload"],
      "Resource": "arn:aws:ecr:<REGION>:111122223333:repository/bedrock-agentcore-ai_log_analyst" },
    { "Sid": "BuildLogs", "Effect": "Allow",
      "Action": ["logs:CreateLogGroup","logs:CreateLogStream","logs:PutLogEvents"],
      "Resource": "arn:aws:logs:<REGION>:111122223333:log-group:/aws/codebuild/bedrock-agentcore-*" },
    { "Sid": "BuildSource", "Effect": "Allow",
      "Action": ["s3:GetObject","s3:PutObject","s3:ListBucket"],
      "Resource": ["arn:aws:s3:::bedrock-agentcore-codebuild-sources-111122223333-<REGION>","arn:aws:s3:::bedrock-agentcore-codebuild-sources-111122223333-<REGION>/*"],
      "Condition": { "StringEquals": { "s3:ResourceAccount": "111122223333" } } }
  ]
}
```

Create the role with these commands:

```bash
aws iam create-role --role-name AmazonBedrockAgentCore-aila-codebuild \
  --assume-role-policy-document file://r4-trust.json
aws iam put-role-policy --role-name AmazonBedrockAgentCore-aila-codebuild \
  --policy-name AILogAnalystCodeBuild --policy-document file://r4-policy.json
```

### Caller role (R2)

Attach this policy to the identity that starts runs:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "InvokeRuntime", "Effect": "Allow",
      "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
      "Resource": "arn:aws:bedrock-agentcore:<REGION>:111122223333:runtime/<RUNTIME_ID>" },
    { "Sid": "ClientReadOutputsAndConfig", "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:ListBucket"],
      "Resource": [
        "arn:aws:s3:::<BUCKET>",
        "arn:aws:s3:::<BUCKET>/ai-log-analyst/*"
      ] }
  ]
}
```

The second statement lets the client read the workload YAML and download the outputs. A scheduled caller that uses `--no-tail` and downloads nothing needs only the first statement.

### Deploy role (R3)

Attach this policy to the identity that runs `configure_launch.py`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "ReadPreCreatedRoles", "Effect": "Allow", "Action": ["iam:GetRole"],
      "Resource": ["arn:aws:iam::111122223333:role/AmazonBedrockAgentCore-aila-exec","arn:aws:iam::111122223333:role/AmazonBedrockAgentCore-aila-codebuild"] },
    { "Sid": "PassRuntimeRoleToAgentCore", "Effect": "Allow", "Action": ["iam:PassRole"],
      "Resource": "arn:aws:iam::111122223333:role/AmazonBedrockAgentCore-aila-exec",
      "Condition": { "StringEquals": { "iam:PassedToService": "bedrock-agentcore.amazonaws.com" } } },
    { "Sid": "PassBuildRoleToCodeBuild", "Effect": "Allow", "Action": ["iam:PassRole"],
      "Resource": "arn:aws:iam::111122223333:role/AmazonBedrockAgentCore-aila-codebuild",
      "Condition": { "StringEquals": { "iam:PassedToService": "codebuild.amazonaws.com" } } },
    { "Sid": "CodeBuildProjectAccess", "Effect": "Allow",
      "Action": ["codebuild:StartBuild","codebuild:BatchGetBuilds","codebuild:ListBuildsForProject","codebuild:CreateProject","codebuild:UpdateProject","codebuild:BatchGetProjects"],
      "Resource": ["arn:aws:codebuild:<REGION>:111122223333:project/bedrock-agentcore-*","arn:aws:codebuild:<REGION>:111122223333:build/bedrock-agentcore-*"] },
    { "Sid": "CodeBuildListAccess", "Effect": "Allow", "Action": ["codebuild:ListProjects"], "Resource": "*" },
    { "Sid": "CloudWatchLogsAccess", "Effect": "Allow",
      "Action": ["logs:GetLogEvents","logs:DescribeLogGroups","logs:DescribeLogStreams"],
      "Resource": ["arn:aws:logs:<REGION>:111122223333:log-group:/aws/bedrock-agentcore/*","arn:aws:logs:<REGION>:111122223333:log-group:/aws/codebuild/*"] },
    { "Sid": "BuildSourceBucket", "Effect": "Allow",
      "Action": ["s3:GetObject","s3:PutObject","s3:ListBucket","s3:CreateBucket","s3:PutLifecycleConfiguration"],
      "Resource": ["arn:aws:s3:::bedrock-agentcore-codebuild-sources-111122223333-<REGION>","arn:aws:s3:::bedrock-agentcore-codebuild-sources-111122223333-<REGION>/*"] },
    { "Sid": "ECRRepositoryAccess", "Effect": "Allow",
      "Action": ["ecr:CreateRepository","ecr:DescribeRepositories","ecr:GetRepositoryPolicy","ecr:InitiateLayerUpload","ecr:CompleteLayerUpload","ecr:PutImage","ecr:UploadLayerPart","ecr:BatchCheckLayerAvailability","ecr:GetDownloadUrlForLayer","ecr:BatchGetImage","ecr:ListImages","ecr:TagResource"],
      "Resource": "arn:aws:ecr:<REGION>:111122223333:repository/bedrock-agentcore-ai_log_analyst" },
    { "Sid": "ECRAuthorizationAccess", "Effect": "Allow", "Action": ["ecr:GetAuthorizationToken"], "Resource": "*" },
    { "Sid": "AgentCoreCreateRuntimeThisRegion", "Effect": "Allow",
      "Action": ["bedrock-agentcore:CreateAgentRuntime"],
      "Resource": "*",
      "Condition": { "StringEquals": { "aws:RequestedRegion": "<REGION>" } } },
    { "Sid": "AgentCoreListRuntimes", "Effect": "Allow",
      "Action": ["bedrock-agentcore:ListAgentRuntimes","bedrock-agentcore:ListAgentRuntimeEndpoints"],
      "Resource": "*",
      "Condition": { "StringEquals": { "aws:RequestedRegion": "<REGION>" } } },
    { "Sid": "AgentCoreThisRuntimeOnly", "Effect": "Allow",
      "Action": ["bedrock-agentcore:UpdateAgentRuntime","bedrock-agentcore:GetAgentRuntime","bedrock-agentcore:DeleteAgentRuntime","bedrock-agentcore:CreateAgentRuntimeEndpoint","bedrock-agentcore:UpdateAgentRuntimeEndpoint","bedrock-agentcore:GetAgentRuntimeEndpoint","bedrock-agentcore:DeleteAgentRuntimeEndpoint"],
      "Resource": [
        "arn:aws:bedrock-agentcore:<REGION>:111122223333:runtime/ai_log_analyst-*",
        "arn:aws:bedrock-agentcore:<REGION>:111122223333:runtime/ai_log_analyst-*/runtime-endpoint/*"
      ] },
    { "Sid": "AgentCoreThisWorkloadIdentityOnly", "Effect": "Allow",
      "Action": ["bedrock-agentcore:CreateWorkloadIdentity","bedrock-agentcore:GetWorkloadIdentity","bedrock-agentcore:UpdateWorkloadIdentity","bedrock-agentcore:DeleteWorkloadIdentity","bedrock-agentcore:ListWorkloadIdentities"],
      "Resource": [
        "arn:aws:bedrock-agentcore:*:111122223333:workload-identity-directory/default",
        "arn:aws:bedrock-agentcore:*:111122223333:workload-identity-directory/default/workload-identity/ai_log_analyst*"
      ] }
  ]
}
```

These notes apply to R3:

- R3 has no IAM write actions. It can pass only R1 to AgentCore and R4 to AWS CodeBuild.
- `CreateAgentRuntime`, `ListAgentRuntimes` and `ListAgentRuntimeEndpoints` support no resource type, so they keep `*`. The `aws:RequestedRegion` condition limits them to the deploy Region.
- `ecr:GetAuthorizationToken` and `codebuild:ListProjects` also support no resource type.
- `launch()` calls `CreateAgentRuntime`, `CreateAgentRuntimeEndpoint` and `CreateWorkloadIdentity`. A missing action fails the deploy after the build.
- If you change `agent_name` in `configure_launch.py`, change the `ai_log_analyst` patterns too.
- Detach R3 from the deploy identity when you do not plan another deploy.

### Reader role in each Ingestion account

For log groups in another account, create a read-only role in that account, trusted by R1. Use this permissions policy:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "LogsDescribe", "Effect": "Allow", "Action": "logs:DescribeLogGroups",
      "Resource": "arn:aws:logs:<LOG_REGION>:444455556666:log-group:*" },
    { "Sid": "LogsInsightsStartQuery", "Effect": "Allow", "Action": "logs:StartQuery",
      "Resource": [
        "arn:aws:logs:<LOG_REGION>:444455556666:log-group:<LOG_PATTERN>",
        "arn:aws:logs:<LOG_REGION>:444455556666:log-group:<LOG_PATTERN>:*"
      ] },
    { "Sid": "LogsInsightsGetResults", "Effect": "Allow", "Action": "logs:GetQueryResults", "Resource": "*" },
    { "Sid": "LogsInsightsStopQuery", "Effect": "Allow", "Action": "logs:StopQuery", "Resource": "*" }
  ]
}
```

Use this trust policy:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "AWS": "arn:aws:iam::111122223333:role/AmazonBedrockAgentCore-aila-exec" },
    "Action": "sts:AssumeRole"
  }]
}
```

Create the role with these commands:

```bash
aws iam create-role --role-name ai-log-analyst-cw-reader --assume-role-policy-document file://trust.json
aws iam put-role-policy --role-name ai-log-analyst-cw-reader --policy-name cw-logs-insights-read \
  --policy-document file://perms.json
```

Remote queries count against the CloudWatch Logs quotas of the Ingestion account. In the same organization, you can add an `aws:PrincipalOrgID` condition to the trust policy.

## Build and launch

`configure_launch.py` sets `agent_name="ai_log_analyst"`, the Region, `disable_otel=True` and `DISABLE_ADOT_OBSERVABILITY=true`. After the launch, it sets `metadataConfiguration.requireMMDSV2 = true` on the runtime with `UpdateAgentRuntime`. It sends back every other setting that the runtime already has, so the update changes nothing else. It does this because since 30 June 2026 AgentCore Runtime rejects invocations of runtimes without MMDSv2. It prints `requireMMDSV2`, the network mode and the platform version, then the runtime ARN and writes it to `stage/.bedrock_agentcore.yaml`. Run it from inside `stage/`:

```bash
cd stage
python3.12 ../configure_launch.py
```

Observability is off by default. Traces need CloudWatch Transaction Search, an account-wide setting with indexing cost. Without `DISABLE_ADOT_OBSERVABILITY`, the run log fills with `Failed to export span batch code: 400`. To use traces, set `disable_otel=False`, turn on Transaction Search and add the observability permissions to R3.

### Build without the toolkit

If the toolkit is not allowed, build the ARM64 image yourself. You need Docker buildx with QEMU, or an ARM build host. Save this Dockerfile in `stage/`:

```dockerfile
FROM --platform=linux/arm64 python:3.12-slim
WORKDIR /opt/ai-log-analyst
COPY requirements.txt /opt/ai-log-analyst/
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ /opt/ai-log-analyst/app/
COPY agentcore_entrypoint.py /opt/ai-log-analyst/
RUN useradd --system --no-create-home ailog
USER ailog
EXPOSE 8080
CMD ["python", "agentcore_entrypoint.py"]
```

Build and push the image with these commands:

```bash
aws ecr create-repository --repository-name ai-log-analyst --region <REGION>
aws ecr get-login-password --region <REGION> | docker login --username AWS --password-stdin 111122223333.dkr.ecr.<REGION>.amazonaws.com
docker buildx build --platform linux/arm64 -t 111122223333.dkr.ecr.<REGION>.amazonaws.com/ai-log-analyst:v5.8.5 --push .
```

Then create the runtime with `CreateAgentRuntime`, with the image URI, R1 and `metadataConfiguration={"requireMMDSV2": true}`. To ship an update, push a new tag and call `UpdateAgentRuntime`. For a reproducible build, pin the base image by digest.

## Invoke payload

The wrapper accepts this JSON payload:

```json
{
  "config": "s3://<BUCKET>/ai-log-analyst/config/my-workload.yaml",
  "starttime": "2026-10-03T20:00:00",
  "endtime": "2026-10-03T23:59:59",
  "s3region": "us-east-1",
  "emit_manifest": false
}
```

These rules apply:

- `config` is required and must be an `s3://` URI that ends in `.yaml` or `.yml`. The wrapper rejects local paths.
- The config must start with `AILA_ALLOWED_CONFIG_PREFIX`, which `configure_launch.py` sets. The prefix must be an `s3://` URI that ends with `/`. While it is unset, the wrapper rejects every run. A runtime launched before this change stops accepting runs until you set the variable and run `configure_launch.py` again.
- `starttime` and `endtime` are optional, in UTC, and must be used together. Without them, the program uses look-back mode.
- `s3region` must be a Region name.
- With `emit_manifest: true`, the wrapper writes a result manifest to `s3://<BUCKET>/ai-log-analyst/runs/<session_id>.json`. `AILA_MANIFEST_BUCKET` and `AILA_MANIFEST_PREFIX` change the location.

To read the log tail, invoke the same runtime session with `{"action":"tail","session_id":"<id>","cursor":<n>}`. The response holds `lines`, `next_cursor`, `status`, `done`, `exit_code` and `dropped`. The tail buffer keeps 5,000 lines, set by `AILA_TAIL_BUFFER_MAX_LINES`. `{"action":"status","session_id":"<id>"}` returns the run status.

### Invoke with the AWS Command Line Interface (AWS CLI)

The client does the polling for you. To start a run with the AWS CLI, pass the payload as a file:

```bash
echo '{"config":"s3://<BUCKET>/ai-log-analyst/config/my-workload.yaml"}' > payload.json
aws bedrock-agentcore invoke-agent-runtime \
  --agent-runtime-arn <RUNTIME_ARN> \
  --runtime-session-id "ala-$(uuidgen)" \
  --qualifier DEFAULT \
  --payload fileb://payload.json \
  --region <REGION> \
  response.json
```

`--payload` is binary, so inline JSON fails with `Invalid base64`. The response from the wrapper goes to `response.json`.

### Schedule with EventBridge Scheduler

Amazon EventBridge Scheduler can start runs with no host. Use the universal target `arn:aws:scheduler:::aws-sdk:bedrock-agentcore:invokeAgentRuntime` with a cron expression. The scheduler execution role needs `bedrock-agentcore:InvokeAgentRuntime` on this runtime only. The input is the same payload as for the AWS CLI.

By default, Scheduler retries a failed delivery for up to 24 hours and has no dead-letter queue. A retry can start a second run of the same window. Set a low maximum retry count, add a dead-letter queue and alarm on it. A schedule sends the same `runtimeSessionId` each time unless you change it, so its runs share one session.

The invoke returns at once, so collect the outcome from these sources:

- Amazon SNS, when `topic_arn` is set, sends the text report at the end of the run.
- The report, the dashboard and the run log appear in Amazon S3. The run log ends with `Total runtime`.
- The container output goes to CloudWatch Logs in the AIOps account, for operators only.

## Redeploy and recover

To ship an update, stage the changed files into `stage/` and run the launcher again. The runtime keeps the same ARN. Config changes and R1 policy changes need no redeploy.

For a new identity or Region, delete the runtime and the repository, remove `stage/.bedrock_agentcore.yaml`, then launch again. This creates a new ARN, so update the callers.

If `launch()` fails with `ResourceNotFoundException` on `UpdateAgentRuntime`, the runtime was deleted but the local state still names it. In `stage/.bedrock_agentcore.yaml`, set `agent_id` and `agent_arn` to `null`, then launch again. The toolkit creates a runtime with a new ARN.

To delete the runtime, use the runtime ID, which is the last part of the ARN:

```bash
aws bedrock-agentcore-control delete-agent-runtime --agent-runtime-id <RUNTIME_ID> --region <REGION>
aws ecr delete-repository --repository-name bedrock-agentcore-ai_log_analyst --force --region <REGION>
```

Use the control-plane service `bedrock-agentcore-control`. If you built without the toolkit, delete the repository `ai-log-analyst` instead.

## Troubleshoot

Each row names the message or symptom, then the cause and the fix:

| Symptom | Cause and fix |
|---|---|
| `configure()` rejects `environment_variables` | Pass runtime variables on `launch(env_vars={...})`, as in `configure_launch.py` |
| `This runtime is not MMDSv2-enabled` on invoke | Run `configure_launch.py` again, or call `UpdateAgentRuntime` with `metadataConfiguration={"requireMMDSV2": true}` |
| `Unknown parameter in input: "metadataConfiguration"` from the launcher | The deploy virtual environment has an older boto3. Run `pip install --upgrade boto3 botocore` in it |
| `ResourceNotFoundException` on `UpdateAgentRuntime` | The local state is stale. See [Redeploy and recover](#redeploy-and-recover) |
| `ModuleNotFoundError: bedrock_agentcore_starter_toolkit` | The virtual environment uses Python 3.9, or the toolkit is not installed in it. Create it again with `python3.12` |
| `AccessDenied` on `CreateAgentRuntimeEndpoint` or `CreateWorkloadIdentity` | R3 is missing those actions |
| `platform mismatch ... linux/arm64` | Expected on an x86 host. The toolkit builds the ARM64 image in AWS CodeBuild |
| `AccessDenied ... s3:DeleteObject` at start-up | The R1 S3 statement is missing `s3:DeleteObject` |
| `AccessDenied` on `InvokeModel` during the run | Model access or an SCP blocks a Region that the profile uses, or the model ID is wrong for the Region |
| `Failed to assume role ... AccessDenied` | The reader role trust policy does not allow R1, or R1 lacks `sts:AssumeRole` on it |
| A cross-account query returns nothing | The `StartQuery` resource or the Region of the reader role is wrong, or `DescribeLogGroups` is missing |
| `Failed to export span batch code: 400` | Observability is not fully off. Set both settings and launch again. The run is not affected |
| `0 log lines found`, exit code `0` | The window was empty or a log group name is wrong. A "No log lines were found" report is still written |
| SNS `AuthorizationError` | `topic_arn` is set and R1 has no `sns:Publish` |
| `Throttled on block` or `Max retries hit for block` | Logs Insights throttling. Lower `cw_parallel_queries` or spread the schedules |
| `Throttling occurred` or `Max retries ... calling Amazon Bedrock` | Tokens-per-minute quota. Lower `bedrock_parallel_calls`, spread the schedules, or request an increase |
