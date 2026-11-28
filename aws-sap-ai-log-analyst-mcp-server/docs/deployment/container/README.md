<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AI Log Analyst MCP Server v1.0.0 in a container

How to run the server in a container on your own host, and what any container platform must provide. This repository doesn't ship a container image or build file; build one to your own standards from the following requirements. For a managed container platform with authentication, see `../agentcore/README.md`.

> **The port publish is the security boundary.** The server has no authentication of its own. Inside the container it listens on all interfaces, so only publish its port to `127.0.0.1` on the host, or not at all. Never publish it on all interfaces, open it in a security group, or put it behind a load balancer without authentication.

## What the image needs

| Item | Requirement |
|---|---|
| Base | Python 3.10 or later (for example an official `python:3.12-slim` image) |
| Code | This repository's code only: `server.py`, the other `*.py` files, `tools/`, `scripts/`, `requirements.txt`. **Not** `.env`, `.venv`, `index_cache*`, `.git/` or any local editor or test files |
| Packages | `pip install --no-cache-dir -r requirements.txt` (versions are pinned) |
| User | A non-root user that owns only the cache folder |
| Command | `python server.py` in the code folder. The transport, host and port come from the environment variables in the next table |
| Port | One TCP port, for example `3077` (`8000` on AgentCore) |
| Writable folder | The cache folder (`INDEX_DIR`), for example `/data/index_cache`. Mount a volume to keep it across restarts |

**Environment:**

| Variable | Value | Why |
|---|---|---|
| `MCP_TRANSPORT` | `streamable-http` | Clients connect by URL |
| `MCP_HOST` | `0.0.0.0` | Accept connections from the container network |
| `MCP_PORT` | `3077` | The port inside the container |
| `MCP_CONTAINER_MODE` | `1` | Allows the non-loopback bind. The server refuses `0.0.0.0` without it. Set it only in a container |
| `INDEX_DIR` | `/data/index_cache` | The writable cache folder |
| `MCP_ALLOWED_HOSTS` | not set | Only if clients use another host name than `127.0.0.1` or `localhost`, for example `ai-log-analyst-mcp:*` on a Compose network. Never `*` on your own host |
| `DATALAKE_BUCKET`, `DATALAKE_PREFIX`, `DATALAKE_REGION` | your data lake | Pass at run time, not in the image |

Credentials never go in the image. Pass them at run time, as the next section shows, or use the platform's role.

## Run it on your own host

With Docker, Finch or Podman, after building an image named `ai-log-analyst-mcp`:
```bash
docker run --rm --name ai-log-analyst-mcp \
  -p 127.0.0.1:3077:3077 \
  -e DATALAKE_BUCKET=amzn-s3-demo-bucket -e DATALAKE_PREFIX=ai-log-analyst/ -e DATALAKE_REGION=us-east-1 \
  -e AWS_PROFILE=ai-log-analyst-mcp-reader \
  -v "$HOME/.aws:/home/app/.aws:ro" \
  -v ai-log-analyst-mcp-cache:/data/index_cache \
  ai-log-analyst-mcp
```
- **`-p 127.0.0.1:3077:3077`** publishes the port on the host's loopback interface only. A bare `-p 3077:3077` publishes it on every interface; don't use it.
- **Credentials:** the AWS config folder is mounted read-only, for a profile that assumes the read-only role (step 3 of [Deploy on your workstation](../../../README.md#deploy-on-your-workstation)). Replace `/home/app` with the home folder of the image's user. Profiles that need a browser login (IAM Identity Center) must be logged in on the host first; the cached token is in the mounted folder.
- **Client:** point it at `http://127.0.0.1:3077/mcp` ([Connect an MCP client](../../../README.md#connect-an-mcp-client)).
- **Check:** `docker logs ai-log-analyst-mcp` shows `AI Log Analyst MCP Server 1.0.0 ...`, `Container mode: listening on 0.0.0.0` and `Uvicorn running on http://0.0.0.0:3077` (inside the container). On the host, `lsof -nP -iTCP:3077 -sTCP:LISTEN` or `ss -ltn` shows `127.0.0.1:3077` only.

**Docker Compose:** publish the same way:
```yaml
services:
  ai-log-analyst-mcp:
    image: ai-log-analyst-mcp
    ports: ["127.0.0.1:3077:3077"]          # never "3077:3077"
    environment:
      DATALAKE_BUCKET: amzn-s3-demo-bucket
      DATALAKE_PREFIX: ai-log-analyst/
      DATALAKE_REGION: us-east-1
      AWS_PROFILE: ai-log-analyst-mcp-reader
    volumes:
      - ${HOME}/.aws:/home/app/.aws:ro
      - cache:/data/index_cache
volumes:
  cache: {}
```
If another container in the same Compose project is the MCP client, it can reach the server at `http://ai-log-analyst-mcp:3077/mcp` on the Compose network. Add `MCP_ALLOWED_HOSTS: "ai-log-analyst-mcp:*"` to the environment so the server accepts that host name, and don't publish the port at all.

## Other container platforms

| Platform | Notes |
|---|---|
| Amazon Bedrock AgentCore Runtime | Managed, with IAM or OAuth inbound authorization in front of the container. See `../agentcore/README.md` |
| Amazon ECS, Amazon EKS | Use a task role or IAM roles for service accounts with the read-only policy. Don't expose the container through a load balancer or a public IP: the server has no authentication. Reaching it from a workstation is not covered by these guides |

## Security checklist

- [ ] The image holds code only: no `.env`, credentials, cache or dev files.
- [ ] The container runs as a non-root user.
- [ ] The port is published to `127.0.0.1` only, or not at all.
- [ ] `MCP_CONTAINER_MODE=1` is set in the container's environment only, never on a host.
- [ ] `MCP_ALLOWED_HOSTS` is unset, or lists specific names. `*` only on AgentCore Runtime.
- [ ] The credentials are read-only on the data lake prefix (`../ai-log-analyst-mcp-reader-policy.json`).
- [ ] The cache volume is protected like the logs; it holds samples of log lines.
