<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst MCP server v1.0.0 in a container

How to run the server in a container on your own host, and what any container platform must provide. This repository does not ship a container image or build file; build one to your own standards from the following requirements. For a managed container platform with authentication, see `../agentcore/README.md`.

> **The port publish is the security boundary.** The server has no authentication of its own. Inside the container it listens on all interfaces, so only publish its port to `127.0.0.1` on the host, or not at all. Never publish it on all interfaces, open it in a security group, or put it behind a load balancer without authentication.

## What the image needs

The image must meet the following requirements:

| Item | Requirement |
|---|---|
| Base | Python 3.10 or later (for example an official `python:3.12-slim` image) |
| Code | This repository's code only: `server.py`, `core/`, `tools/`, `scripts/`, `requirements.txt`. **Not** `.env`, `.venv`, `index_cache*`, `.git/` or any local editor or test files |
| Packages | `pip install --no-cache-dir --only-binary=:all: -r requirements.txt` (versions are pinned) |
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
# A folder that holds temporary credentials for the reader profile only (they expire; run this again to refresh)
D="$HOME/.aws-ai-log-analyst-mcp"; install -d -m 700 "$D"
eval "$(aws configure export-credentials --profile ai-log-analyst-mcp-reader --format env)"
( umask 077; printf '[ai-log-analyst-mcp-reader]\naws_access_key_id = %s\naws_secret_access_key = %s\naws_session_token = %s\n' \
    "$AWS_ACCESS_KEY_ID" "$AWS_SECRET_ACCESS_KEY" "$AWS_SESSION_TOKEN" > "$D/credentials" )
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN

# Its own network, so other containers on the default bridge cannot reach the server
docker network create ai-log-analyst-mcp-net 2>/dev/null || true
docker run --rm --name ai-log-analyst-mcp --network ai-log-analyst-mcp-net \
  -p 127.0.0.1:3077:3077 \
  -e DATALAKE_BUCKET=amzn-s3-demo-bucket -e DATALAKE_PREFIX=ai-log-analyst/ -e DATALAKE_REGION=us-east-1 \
  -e AWS_PROFILE=ai-log-analyst-mcp-reader \
  -v "$D:/home/app/.aws:ro" \
  -v ai-log-analyst-mcp-cache:/data/index_cache \
  ai-log-analyst-mcp
# Delete the temporary credentials when the container exits
rm -f "$D/credentials"
```
- **`-p 127.0.0.1:3077:3077`** publishes the port on the host's loopback interface only. A bare `-p 3077:3077` publishes it on every interface; do not use it.
- **Credentials:** mount a folder that holds only the temporary credentials of the reader profile, read-only, as described earlier. Never mount your whole `~/.aws`. It holds the credentials and SSO tokens of every profile you have. Replace `/home/app` with the home folder of the image's user. The file has mode 600 and belongs to your user, so the container user must have the same UID. If the container cannot read the file, add `--user "$(id -u):$(id -g)"` to `docker run`. Delete the file when the container exits, as the last command in the preceding example does. With Docker Compose, run `rm -f "$HOME/.aws-ai-log-analyst-mcp/credentials"` after `docker compose down`.
- **Network:** the server listens on all interfaces inside the container. On Docker's default bridge network, every other container on the host can reach it by IP address, without the port publish. Run it on its own user-defined network, as described earlier.
- **Client:** point it at `http://127.0.0.1:3077/mcp` ([Connect an MCP client](../../README.md#connect-an-mcp-client)).
- **Check:** `docker logs ai-log-analyst-mcp` shows `SAP AI Log Analyst MCP server 1.0.0 ...`, `Container mode: listening on 0.0.0.0` and `Uvicorn running on http://0.0.0.0:3077` (inside the container). On the host, `lsof -nP -iTCP:3077 -sTCP:LISTEN` or `ss -ltn` shows `127.0.0.1:3077` only.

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
      - ${HOME}/.aws-ai-log-analyst-mcp:/home/app/.aws:ro   # reader profile only, see above
      - cache:/data/index_cache
volumes:
  cache: {}
```
If another container in the same Compose project is the MCP client, it can reach the server at `http://ai-log-analyst-mcp:3077/mcp` on the Compose network. Add `MCP_ALLOWED_HOSTS: "ai-log-analyst-mcp:*"` to the environment so the server accepts that host name, and do not publish the port at all. Every container in the same Compose project can reach the server, so keep only the client in it.

## Other container platforms

The following table lists other platforms that can run the container:

| Platform | Notes |
|---|---|
| Amazon Bedrock AgentCore Runtime | Managed, with AWS Identity and Access Management (IAM) or OAuth inbound authorization in front of the container. See `../agentcore/README.md` |
| Amazon ECS, Amazon EKS | Use a task role or IAM roles for service accounts with the read-only policy. Do not expose the container through a load balancer or a public IP: the server has no authentication. Reaching it from a workstation is not covered by these guides |

## Security checklist

Check the following before you run the container:

- [ ] The image holds code only: no `.env`, credentials, cache or dev files.
- [ ] The container runs as a non-root user.
- [ ] The port is published to `127.0.0.1` only, or not at all.
- [ ] `MCP_CONTAINER_MODE=1` is set in the container's environment only, never on a host.
- [ ] `MCP_ALLOWED_HOSTS` is unset, or lists specific names. `*` only on AgentCore Runtime.
- [ ] The credentials are read-only on the data lake prefix (`../ai-log-analyst-mcp-reader-policy.json`).
- [ ] The cache volume is protected like the logs; it holds samples of log lines.
- [ ] Only the credentials of the reader profile are mounted, not the whole `~/.aws`.
- [ ] The container runs on its own network, not on the default Docker bridge.
