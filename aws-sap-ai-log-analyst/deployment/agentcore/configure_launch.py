#!/usr/bin/env python3.12
# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""
Starter Toolkit launcher for AI Log Analyst on Amazon Bedrock AgentCore Runtime.

Run it from INSIDE the stage/ directory so the toolkit uses stage/ as the Docker
build context:

    source ~/agentcore-deployment/.venv/bin/activate
    cd ~/agentcore-deployment/stage
    python3.12 ../configure_launch.py

The toolkit builds the ARM64 image with CodeBuild (no local Docker required),
pushes it to ECR, and creates or updates the runtime. It prints the runtime ARN
at the end and also writes it into stage/.bedrock_agentcore.yaml.
"""

import time

import boto3
from bedrock_agentcore_starter_toolkit import Runtime

REGION = "us-east-1"                    # AIOps Region for the runtime
ENV_VARS = {
    # Stop the runtime's ADOT span export so the run log has no OTEL 400 noise.
    "DISABLE_ADOT_OBSERVABILITY": "true",
    # Required: the wrapper accepts only configs under this prefix and refuses every run without it.
    "AILA_ALLOWED_CONFIG_PREFIX": "s3://<BUCKET>/ai-log-analyst/config/",
}

rt = Runtime()

rt.configure(
    entrypoint="agentcore_entrypoint.py",
    # Pre-created roles (IAM roles section of deployment/agentcore/README.md). The deploy role (R3) has no
    # IAM write permissions; it can only pass these two roles.
    auto_create_execution_role=False,
    execution_role="arn:aws:iam::<AIOPS_ACCT>:role/AmazonBedrockAgentCore-aila-exec",              # R1
    code_build_execution_role="arn:aws:iam::<AIOPS_ACCT>:role/AmazonBedrockAgentCore-aila-codebuild",  # R4
    auto_create_ecr=True,
    requirements_file="requirements.txt",
    region=REGION,
    agent_name="ai_log_analyst",        # letters/numbers/underscores only; start with a letter; <=48 chars
    disable_otel=True,                  # observability OFF: no trace export, no Transaction Search auto-enable
)

res = rt.launch(
    env_vars=ENV_VARS,
)

# The toolkit returns a LaunchResult object (not a dict).
agent_arn = getattr(res, "agent_arn", None) or ""
runtime_id = getattr(res, "agent_id", None) or agent_arn.rsplit("/", 1)[-1]

# Require MMDSv2. Since 30 June 2026, AgentCore Runtime rejects invocations of runtimes
# without metadataConfiguration.requireMMDSV2 = true ("Troubleshoot AgentCore Runtime" in the
# AgentCore Developer Guide). Set it here with UpdateAgentRuntime instead of relying on a
# toolkit default, and keep the settings that launch() applied. R3 allows Get/UpdateAgentRuntime.
ctl = boto3.client("bedrock-agentcore-control", region_name=REGION)


def _wait_ready(rid, tries=60, delay=10):
    for _ in range(tries):
        info = ctl.get_agent_runtime(agentRuntimeId=rid)
        status = info.get("status")
        if status == "READY":
            return info
        if status in ("CREATE_FAILED", "UPDATE_FAILED"):
            reason = info.get("failureReason") or "no reason reported"
            raise SystemExit(f"Runtime {rid} is {status}: {reason}")
        time.sleep(delay)
    raise SystemExit(f"Runtime {rid} did not reach READY within {tries * delay} seconds")


current = _wait_ready(runtime_id)
if not (current.get("metadataConfiguration") or {}).get("requireMMDSV2"):
    # Send back every setting the runtime has, so the update changes only MMDSv2 and the
    # environment variables. Take the field names from the client's own UpdateAgentRuntime
    # input shape, so this keeps working when AgentCore adds fields.
    accepted = set(ctl.meta.service_model.operation_model("UpdateAgentRuntime").input_shape.members)
    skip = {"agentRuntimeId", "clientToken", "metadataConfiguration", "environmentVariables"}
    update = {k: v for k, v in current.items() if k in accepted and k not in skip and v}
    update["environmentVariables"] = {**(current.get("environmentVariables") or {}), **ENV_VARS}
    update["metadataConfiguration"] = {**(current.get("metadataConfiguration") or {}), "requireMMDSV2": True}
    ctl.update_agent_runtime(agentRuntimeId=runtime_id, **update)
    current = _wait_ready(runtime_id)

mmds = (current.get("metadataConfiguration") or {}).get("requireMMDSV2")
print("requireMMDSV2:", mmds,
      "| networkMode:", (current.get("networkConfiguration") or {}).get("networkMode"),
      "| platformVersion:", current.get("platformVersion", "not reported"))
print(agent_arn or runtime_id)
if mmds is not True:
    raise SystemExit("requireMMDSV2 is not True on the runtime, so AgentCore rejects every invocation. "
                     "Call UpdateAgentRuntime with metadataConfiguration={'requireMMDSV2': True}.")
