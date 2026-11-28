<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# Deployment files

This folder holds the deployment files for AWS SAP AI Log Analyst. The [main README](../../README.md#deployment) describes how to use them.

The folder has these contents:

- `ai-log-analyst-ec2.yaml`: the AWS CloudFormation template that builds an Amazon EC2 instance and the related AWS resources.
- `run-scripts/`: sample wrapper scripts to run the analyst from cron.
- `agentcore/`: the files to run the analyst on Amazon Bedrock AgentCore Runtime.
