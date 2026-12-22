<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst MCP server v1.0.0 on Amazon Bedrock AgentCore Runtime

Host the server on AgentCore Runtime with the MCP protocol. AgentCore runs the server in an isolated microVM for each session. AgentCore checks every request with inbound authorization before the request reaches the server. Use AWS Identity and Access Management (IAM) with SigV4 for Kiro, Amazon Q Developer and other clients that have AWS credentials. Use OAuth with JSON Web Tokens (JWT) for users of your identity provider, including AWS Quick through AgentCore Gateway. The server reads the data lake with the execution role of the runtime.

- **Time:** about 60 minutes (estimate; not yet tested end to end)
- **AWS documentation:** [Deploy MCP servers in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp.html) has the current CLI commands for both deployment options. This guide covers what is specific to this server.

## Architecture

The AgentCore Runtime path is option B in the repository diagram, [architecture.png](../../architecture.png). A request flows in the following steps:

1. The MCP client sends a request over HTTPS. Kiro and Amazon Q Developer sign it with SigV4 through `mcp-proxy-for-aws`. AWS Quick sends a bearer token through AgentCore Gateway.
2. AgentCore Runtime checks the request with its inbound authorization, IAM or JWT.
3. AgentCore Runtime passes the request to a microVM for the session. The container runs `server.py` on `0.0.0.0:8000/mcp` with `MCP_CONTAINER_MODE=1`.
4. The server reads `manifests/`, `analysis/` and `compressed-logs/` in the Amazon S3 data lake with the execution role, read only.

**Who can call the server:** only callers that pass the runtime's inbound authorization. One runtime uses one method: IAM, or a JWT authorizer. Create a second runtime for the other method.

| Inbound authorization | Callers | They need |
|---|---|---|
| IAM (SigV4), the default | People and programs with AWS credentials: Kiro, Amazon Q Developer, Claude Desktop through `mcp-proxy-for-aws` | `bedrock-agentcore:InvokeAgentRuntime` on the runtime |
| JWT (CUSTOM_JWT) | Users of your OAuth identity provider (for example Amazon Cognito); AWS Quick through AgentCore Gateway | A token from the identity provider that passes the authorizer (discovery URL, allowed clients, and allowed scopes; allowed audiences only for identity providers that put `aud` in access tokens) |

## Before you start

You need the following:

- A data lake of the SAP AI Log Analyst in the AIOps account. For another account, use option 2 (bucket policy) of [Read a data lake in another account](../../README.md#read-a-data-lake-in-another-account).
- Permission to create AgentCore runtimes, IAM roles and, for the container option, an Amazon ECR repository.
- The AgentCore CLI (direct code deployment), or a way to build ARM64 container images (container option).
- A Region where AgentCore Runtime is available.

## Step 1: Create the execution role

AgentCore Runtime assumes this role to run the server. Create the role yourself as described in [Execution role for running an agent in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-permissions.html). Do not let the AgentCore CLI create the role, because its defaults give permissions that this server does not need. Then add the read-only data lake policy:

```bash
sed -e "s#amzn-s3-demo-bucket#<bucket>#g" -e "s#ai-log-analyst/#<prefix>#g" \
  deployment/ai-log-analyst-mcp-reader-policy.json > /tmp/reader-policy.json
aws iam put-role-policy --role-name <execution-role-name> --policy-name ai-log-analyst-mcp-read-only \
  --policy-document file:///tmp/reader-policy.json
```
- **SSE-KMS:** add `kms:Decrypt` on the key.
- **Data lake in another account:** allow this role in the bucket policy there (option 2 of [Read a data lake in another account](../../README.md#read-a-data-lake-in-another-account)).
- Do not give the role any S3 write permissions for the data lake.

### Minimal execution role

The server makes no model call. The execution role therefore needs no Amazon Bedrock, AWS X-Ray or workload identity permissions. The following policies are based on the AWS execution role example. Replace the Region, the account and the names.

The following trust policy lets AgentCore Runtime assume the role:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AssumeRolePolicy",
      "Effect": "Allow",
      "Principal": { "Service": "bedrock-agentcore.amazonaws.com" },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": { "aws:SourceAccount": "111122223333" },
        "ArnLike": { "aws:SourceArn": "arn:aws:bedrock-agentcore:us-east-1:111122223333:*" }
      }
    }
  ]
}
```

The following permissions policy holds only the actions that the runtime needs to pull its image and write its logs. For direct code deployment (option A), remove the two ECR statements. Attach the read-only data lake policy from the previous commands as a second policy.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ECRImageAccess",
      "Effect": "Allow",
      "Action": ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
      "Resource": ["arn:aws:ecr:us-east-1:111122223333:repository/ai-log-analyst-mcp"]
    },
    {
      "Sid": "ECRTokenAccess",
      "Effect": "Allow",
      "Action": ["ecr:GetAuthorizationToken"],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": ["logs:DescribeLogStreams", "logs:CreateLogGroup"],
      "Resource": ["arn:aws:logs:us-east-1:111122223333:log-group:/aws/bedrock-agentcore/runtimes/*"]
    },
    {
      "Effect": "Allow",
      "Action": ["logs:PutResourcePolicy"],
      "Resource": ["arn:aws:logs:us-east-1:111122223333:log-group:/aws/bedrock-agentcore/runtimes/ai_log_analyst_mcp-*"]
    },
    {
      "Effect": "Allow",
      "Action": ["logs:DescribeLogGroups"],
      "Resource": ["arn:aws:logs:us-east-1:111122223333:log-group:*"]
    },
    {
      "Effect": "Allow",
      "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": ["arn:aws:logs:us-east-1:111122223333:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*"]
    }
  ]
}
```

## Step 2: Server settings for AgentCore

Set these as the runtime's environment variables (the `environmentVariables` of the runtime, or the AgentCore CLI's environment settings):

| Variable | Value | Why |
|---|---|---|
| `MCP_TRANSPORT` | `streamable-http` | AgentCore requires stateless streamable HTTP. The server is always stateless over HTTP |
| `MCP_HOST` | `0.0.0.0` | AgentCore requires `0.0.0.0` |
| `MCP_PORT` | `8000` | AgentCore's default port for MCP; the path is `/mcp` |
| `MCP_CONTAINER_MODE` | `1` | Allows the non-loopback bind |
| `MCP_ALLOWED_HOSTS` | `*` | Turns off the Host-header check, which would reject AgentCore's internal requests. Safe here only because AgentCore authenticates every request first |
| `DATALAKE_BUCKET`, `DATALAKE_PREFIX`, `DATALAKE_REGION` | your data lake | |
| `INDEX_DIR` | `/tmp/index_cache` | A writable folder. It lasts only as long as the session's microVM |
| `INDEX_WARM_DAYS` | `0` | Do not index in the background: each session starts a fresh microVM. Pattern questions build what they need within the call (and say `partial` until done) |
| `CONTENT_CACHE_MB` | `256` | Lower if you give the runtime less memory |

Do not set `AWS_PROFILE` or any credentials: the server uses the execution role.

## Step 3: Deploy

Choose one option. Both are described step by step in the AWS documentation that this guide links to at the start.

**Option A: direct code deployment (AgentCore CLI).** The CLI packages your code and its dependencies, uploads them to S3, and AgentCore runs them.
- Create a project and add a runtime with `--protocol MCP`. For IAM inbound authorization, leave out the authorizer options. For JWT, use `--authorizer-type CUSTOM_JWT` and your identity provider's discovery URL and allowed clients.
- Copy this repository's code into the runtime's code folder. Do not copy `.env`, `.venv`, `index_cache*` or `.git/`. Make the entrypoint start `server.py`, which reads its transport, host and port from the environment in step 2.
- Use `requirements.txt` for the dependencies. `mcp` is pinned to 1.30.0 (MCP Python SDK v1, FastMCP); AgentCore supports it with stateless HTTP.
- Build and deploy with the CLI, then note the runtime Amazon Resource Name (ARN).

**Option B: container image.** Build an ARM64 image that meets the requirements in `../container/README.md` with port `8000`, push it to Amazon ECR, then create the runtime:
```bash
aws bedrock-agentcore-control create-agent-runtime \
  --agent-runtime-name ai_log_analyst_mcp \
  --agent-runtime-artifact '{"containerConfiguration":{"containerUri":"<account>.dkr.ecr.<region>.amazonaws.com/ai-log-analyst-mcp:1.0.0"}}' \
  --role-arn <execution-role-arn> \
  --network-configuration '{"networkMode":"PUBLIC"}' \
  --protocol-configuration '{"serverProtocol":"MCP"}' \
  --environment-variables '{"MCP_TRANSPORT":"streamable-http","MCP_HOST":"0.0.0.0","MCP_PORT":"8000","MCP_CONTAINER_MODE":"1","MCP_ALLOWED_HOSTS":"*","DATALAKE_BUCKET":"<bucket>","DATALAKE_PREFIX":"<prefix>","DATALAKE_REGION":"<region>","INDEX_DIR":"/tmp/index_cache","INDEX_WARM_DAYS":"0","CONTENT_CACHE_MB":"256"}' \
  --region <region>
```
- Leaving out `--authorizer-configuration` gives IAM (SigV4) inbound authorization. For JWT, add `--authorizer-configuration '{"customJWTAuthorizer":{"discoveryUrl":"...","allowedClients":["..."],"allowedScopes":["..."]}}'`. Set `allowedAudience` only if your identity provider puts `aud` in access tokens. An Amazon Cognito access token carries `aud` only when the application requested a resource binding.
- Wait until `aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id <id> --query status` is `READY`. On `CREATE_FAILED`, read `failureReason`.
- **Network mode:** use Amazon Virtual Private Cloud (Amazon VPC) mode with an S3 gateway endpoint for production. The traffic of the runtime then stays in your VPC. The example uses `PUBLIC`, which gives the runtime outbound internet access. Use it only for a test. Every request still passes the inbound authorization of the runtime.

## Step 4: Connect clients

**IAM (SigV4).** Use `mcp-proxy-for-aws`, which signs each request with the caller's AWS credentials. The client settings are in the "Connect an MCP client" section of the [repository README](../../README.md#connect-an-mcp-client). The endpoint is:
```text
https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<url-encoded-runtime-arn>/invocations?qualifier=DEFAULT
```
URL-encode the ARN: `:` becomes `%3A` and `/` becomes `%2F`. Grant callers only this:
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "bedrock-agentcore:InvokeAgentRuntime",
      "Resource": [
        "arn:aws:bedrock-agentcore:<region>:<account>:runtime/<runtime-id>",
        "arn:aws:bedrock-agentcore:<region>:<account>:runtime/<runtime-id>/runtime-endpoint/*"
      ]
    }
  ]
}
```

**JWT.** Clients send `Authorization: Bearer <token>` from your identity provider to the same endpoint. A request without a token gets `401` with a `WWW-Authenticate` header. The header points to the OAuth metadata of the runtime. OAuth-capable MCP clients use it to discover the identity provider.

**AWS Quick in the browser.** AWS documents this pattern in [Connect an AgentCore Runtime hosted MCP server to Amazon Quick](https://aws.amazon.com/blogs/machine-learning/connect-an-agentcore-runtime-hosted-mcp-server-to-amazon-quick/). AgentCore Gateway sits in front of the runtime. Amazon Cognito handles inbound authorization from AWS Quick, and OAuth runs from the Gateway to the runtime. Then register the Gateway as an MCP integration in AWS Quick, create a chat agent, and paste `../../clients/aws-quick-agent-instructions.md` into its instructions.

## Step 5: Test

Ask the client to list the workloads in the data lake. The answer shows each workload with its run count, its log time range and a default 7-day window. Amazon CloudWatch Logs for the runtime show one line for each tool call, and the startup line `SAP AI Log Analyst MCP server 1.0.0 ...`.

## How the server behaves on AgentCore

The server behaves as follows on AgentCore:

- **Each session gets its own microVM.** AgentCore sends requests with the same session ID to the same microVM. A chat then keeps its warm caches. A new session starts cold. The first call lists the runs of the workloads (a few seconds for each workload). Pattern questions build the index they need within the call.
- **The cache is temporary.** `/tmp/index_cache` disappears with the microVM. Nothing is written to S3.
- **No `/ping` route.** AWS recommends a `/ping` health check endpoint for runtimes. This server does not add one; AgentCore's MCP protocol works without it.
- **Same tools and answers** as on a workstation. The server instructions and tool descriptions are unchanged.

## Update and tear down

Use the following steps to update or remove the runtime:

- **Update:** deploy the new code with the CLI, or push a new image tag and run `update-agent-runtime` with it. Then reconnect the clients and start a new chat.
- **Tear down:** delete the runtime (`agentcore` CLI, or `aws bedrock-agentcore-control delete-agent-runtime --agent-runtime-id <id>`). Then delete the ECR repository if you created one. Delete the Gateway and Cognito resources if you set them up for AWS Quick. Last, delete the data lake policy of the execution role.

## Security checklist

Check the following before you use the runtime:

- [ ] The runtime uses IAM, or a JWT authorizer with allowed clients and allowed scopes. Use allowed audiences only for identity providers that put `aud` in access tokens.
- [ ] For AWS Quick users through Amazon Cognito, multi-factor authentication (MFA) is turned on in the user pool.
- [ ] The runtime uses VPC network mode with an S3 gateway endpoint (PUBLIC only for a test).
- [ ] `MCP_ALLOWED_HOSTS=*` is used only on this runtime, never on a host or a plain container.
- [ ] The execution role is read-only on the data lake prefix, with no write access.
- [ ] Callers are granted `InvokeAgentRuntime` on this runtime only, or hold tokens for its allowed clients only.
- [ ] Everyone who can invoke the runtime can read the whole data lake through it. Grant access as you would read access to the data lake itself.

## Troubleshooting

The following table lists symptoms and fixes:

| Symptom | Fix |
|---|---|
| `CREATE_FAILED` | Read `failureReason`. Usual causes: the image is not ARM64, the execution role cannot pull from ECR, or the role's trust policy is wrong |
| `403` or `AccessDeniedException` from the endpoint | IAM: the caller lacks `InvokeAgentRuntime`. JWT: the token's client or audience is not allowed |
| `Authorization method mismatch` | The client uses SigV4 on a JWT runtime, or a bearer token on an IAM runtime |
| `421 Misdirected Request` or `Invalid Host header` in the runtime logs | `MCP_ALLOWED_HOSTS=*` is missing from the environment |
| `Refusing to bind to 0.0.0.0` in the runtime logs | `MCP_CONTAINER_MODE=1` is missing from the environment |
| `Configuration error: DATALAKE_BUCKET ...` | The data lake variables are missing from the environment |
| `AccessDenied` on S3 in tool results | The execution role lacks the read-only policy, the KMS grant, or the cross-account bucket policy |
| First answers in a chat are slow | A new session starts a cold microVM; later calls in the same session are faster |
