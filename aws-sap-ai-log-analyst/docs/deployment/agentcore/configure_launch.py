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

from bedrock_agentcore_starter_toolkit import Runtime

rt = Runtime()

rt.configure(
    entrypoint="agentcore_entrypoint.py",
    # Pre-created roles (IAM roles section of docs/deployment/agentcore/README.md). The deploy role (R3) has no
    # IAM write permissions; it can only pass these two roles.
    auto_create_execution_role=False,
    execution_role="arn:aws:iam::<HOST_ACCT>:role/AmazonBedrockAgentCore-aila-exec",              # R1
    code_build_execution_role="arn:aws:iam::<HOST_ACCT>:role/AmazonBedrockAgentCore-aila-codebuild",  # R4
    auto_create_ecr=True,
    requirements_file="requirements.txt",
    region="us-east-1",                 # host Region for the runtime
    agent_name="ai_log_analyst",        # letters/numbers/underscores only; start with a letter; <=48 chars
    disable_otel=True,                  # observability OFF: no trace export, no Transaction Search auto-enable
)

res = rt.launch(
    # Stop the runtime's ADOT span export so the run log has no OTEL 400 noise.
    env_vars={"DISABLE_ADOT_OBSERVABILITY": "true"},
    # Recommended: accept only configs under your config prefix (the wrapper rejects others).
    # env_vars={"DISABLE_ADOT_OBSERVABILITY": "true",
    #           "AILA_ALLOWED_CONFIG_PREFIX": "s3://<BUCKET>/ai-log-analyst/config/"},
)

# The toolkit returns a LaunchResult object (not a dict).
print(getattr(res, "agent_arn", None) or getattr(res, "agent_id", res))
