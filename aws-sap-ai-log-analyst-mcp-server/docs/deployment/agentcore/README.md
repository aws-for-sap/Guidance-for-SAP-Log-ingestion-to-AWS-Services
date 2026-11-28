<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AI Log Analyst MCP Server v1.0.0 on Amazon Bedrock AgentCore Runtime

Host the server on AgentCore Runtime with the MCP protocol. AgentCore runs it in an isolated microVM per session, and checks every request with inbound authorization before it reaches the server: IAM (SigV4) for Kiro, Amazon Q Developer and other AWS-credentialed clients, or OAuth (JWT) for users of your identity provider, including Amazon Quick through AgentCore Gateway. The server reads the data lake with the runtime's execution role.

- **Time:** about 60 minutes (estimate; not yet tested end to end)
- **AWS documentation:** [Deploy MCP servers in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp.html) has the current CLI commands for both deployment options. This guide covers what is specific to this server.

## Architecture

The AgentCore Runtime path is the lower path in the repository diagram, [`architecture.png`](../../../architecture.png). A request flows in the following steps:

1. The MCP client sends a request over HTTPS. Kiro and Amazon Q Developer sign it with SigV4 through `mcp-proxy-for-aws`. Amazon Quick sends a bearer token through AgentCore Gateway.
2. AgentCore Runtime checks the request with its inbound authorization, IAM or JWT.
3. AgentCore Runtime passes the request to a microVM for the session. The container runs `server.py` on `0.0.0.0:8000/mcp` with `MCP_CONTAINER_MODE=1`.
4. The server reads `manifests/`, `analysis/` and `compressed-logs/` in the S3 data lake with the execution role, read only.

**Who can call the server:** only callers that pass the runtime's inbound authorization. One runtime uses one method: IAM, or a JWT authorizer. Create a second runtime for the other method.

| Inbound authorization | Callers | They need |
|---|---|---|
| IAM (SigV4), the default | People and programs with AWS credentials: Kiro, Amazon Q Developer, Claude Desktop through `mcp-proxy-for-aws` | `bedrock-agentcore:InvokeAgentRuntime` on the runtime |
| JWT (CUSTOM_JWT) | Users of your OAuth identity provider (for example Amazon Cognito); Amazon Quick through AgentCore Gateway | A token from the identity provider that passes the authorizer (discovery URL, allowed clients or audiences, scopes) |

## Before you start

- An AI Log Analyst data lake in this account, or option 2 (bucket policy) of [Read a data lake in another account](../../../README.md#read-a-data-lake-in-another-account) for a data lake in another account.
- Permission to create AgentCore runtimes, IAM roles and, for the container option, an Amazon ECR repository.
- The AgentCore CLI (direct code deployment), or a way to build ARM64 container images (container option).
- A Region where AgentCore Runtime is available.

## Step 1: Create the execution role

AgentCore Runtime assumes this role to run the server. Create it as described in [Execution role for running an agent in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-permissions.html) (the AgentCore CLI can create it for you), then add the read-only data lake policy:

```bash
sed -e "s#amzn-s3-demo-bucket#<bucket>#g" -e "s#ai-log-analyst/#<prefix>#g" \
  docs/deployment/ai-log-analyst-mcp-reader-policy.json > /tmp/reader-policy.json
aws iam put-role-policy --role-name <execution-role-name> --policy-name ai-log-analyst-mcp-read-only \
  --policy-document file:///tmp/reader-policy.json
```
- **SSE-KMS:** add `kms:Decrypt` on the key.
- **Data lake in another account:** allow this role in the bucket policy there (option 2 of [Read a data lake in another account](../../../README.md#read-a-data-lake-in-another-account)).
- Don't give the role any S3 write permissions for the data lake.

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
| `INDEX_WARM_DAYS` | `0` | Don't index in the background: each session starts a fresh microVM. Pattern questions build what they need within the call (and say `partial` until done) |
| `CONTENT_CACHE_MB` | `256` | Lower if you give the runtime less memory |

Don't set `AWS_PROFILE` or any credentials: the server uses the execution role.

## Step 3: Deploy

Choose one option. Both are described step by step in the AWS documentation that this guide links to at the start.

**Option A: direct code deployment (AgentCore CLI).** The CLI packages your code and its dependencies, uploads them to S3, and AgentCore runs them.
- Create a project and add a runtime with `--protocol MCP`. For IAM inbound authorization, leave out the authorizer options. For JWT, use `--authorizer-type CUSTOM_JWT` and your identity provider's discovery URL and allowed clients.
- Copy this repository's code (not `.env`, `.venv`, `index_cache*` or `.git/`) into the runtime's code folder, and make the entrypoint start `server.py`, which reads its transport, host and port from the environment in step 2.
- Use `requirements.txt` for the dependencies. `mcp` is pinned to 1.30.0 (MCP Python SDK v1, FastMCP); AgentCore supports it with stateless HTTP.
- Build and deploy with the CLI, then note the runtime ARN.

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
- Leaving out `--authorizer-configuration` gives IAM (SigV4) inbound authorization. For JWT, add `--authorizer-configuration '{"customJWTAuthorizer":{"discoveryUrl":"...","allowedClients":["..."]}}'`.
- Wait until `aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id <id> --query status` is `READY`. On `CREATE_FAILED`, read `failureReason`.
- **Network mode:** `PUBLIC` gives the runtime outbound access to S3. To keep traffic in your VPC, use VPC mode with an S3 gateway endpoint (see the AgentCore documentation).

## Step 4: Connect clients

**IAM (SigV4).** Use `mcp-proxy-for-aws`, which signs each request with the caller's AWS credentials. The client settings are in the "Connect an MCP client" section of the [repository README](../../../README.md#connect-an-mcp-client). The endpoint is:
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

**JWT.** Clients send `Authorization: Bearer <token>` from your identity provider to the same endpoint. A request without a token gets `401` with a `WWW-Authenticate` header that points to the runtime's OAuth metadata, so OAuth-capable MCP clients can discover the identity provider.

**Amazon Quick in the browser.** AWS documents this pattern in [Connect an AgentCore Runtime hosted MCP server to Amazon Quick](https://aws.amazon.com/blogs/machine-learning/connect-an-agentcore-runtime-hosted-mcp-server-to-amazon-quick/): AgentCore Gateway in front of the runtime, with Amazon Cognito for inbound authorization from Quick and OAuth from the Gateway to the runtime. Then register the Gateway as an MCP integration in Quick, create a chat agent, and paste `../../clients/amazon-quick-agent-instructions.md` into its instructions.

## Step 5: Test

Ask the client: "List the workloads in the data lake." Expect each workload with its run count, its log time range and a default 7-day window. The runtime's CloudWatch Logs show one line per tool call, and the startup line `AI Log Analyst MCP Server 1.0.0 ...`.

## How the server behaves on AgentCore

- **Each session gets its own microVM.** Requests with the same session ID go to the same microVM, so a chat keeps its warm caches. A new session starts cold: the first call lists the workloads' runs (a few seconds per workload), and pattern questions build the index they need within the call.
- **The cache is temporary.** `/tmp/index_cache` disappears with the microVM. Nothing is written to S3.
- **No `/ping` route.** AWS recommends a `/ping` health check endpoint for runtimes. This server doesn't add one; AgentCore's MCP protocol works without it.
- **Same tools and answers** as on a workstation. The server instructions and tool descriptions are unchanged.

## Update and tear down

- **Update:** deploy the new code with the CLI, or push a new image tag and run `update-agent-runtime` with it. Then reconnect the clients and start a new chat.
- **Tear down:** delete the runtime (`agentcore` CLI, or `aws bedrock-agentcore-control delete-agent-runtime --agent-runtime-id <id>`), the ECR repository if you created one, the Gateway and Cognito resources if you set them up for Quick, and the execution role's data lake policy.

## Security checklist

- [ ] The runtime uses IAM or a JWT authorizer with every validation field you can set (allowed clients or audiences, scopes).
- [ ] `MCP_ALLOWED_HOSTS=*` is used only on this runtime, never on a host or a plain container.
- [ ] The execution role is read-only on the data lake prefix, with no write access.
- [ ] Callers are granted `InvokeAgentRuntime` on this runtime only, or hold tokens for its allowed clients only.
- [ ] Everyone who can invoke the runtime can read the whole data lake through it. Grant access as you would read access to the data lake itself.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `CREATE_FAILED` | Read `failureReason`. Usual causes: the image isn't ARM64, the execution role can't pull from ECR, or the role's trust policy is wrong |
| `403` or `AccessDeniedException` from the endpoint | IAM: the caller lacks `InvokeAgentRuntime`. JWT: the token's client or audience isn't allowed |
| `Authorization method mismatch` | The client uses SigV4 on a JWT runtime, or a bearer token on an IAM runtime |
| `421 Misdirected Request` or `Invalid Host header` in the runtime logs | `MCP_ALLOWED_HOSTS=*` is missing from the environment |
| `Refusing to bind to 0.0.0.0` in the runtime logs | `MCP_CONTAINER_MODE=1` is missing from the environment |
| `Configuration error: DATALAKE_BUCKET ...` | The data lake variables are missing from the environment |
| `AccessDenied` on S3 in tool results | The execution role lacks the read-only policy, the KMS grant, or the cross-account bucket policy |
| First answers in a chat are slow | A new session starts a cold microVM; later calls in the same session are faster |
