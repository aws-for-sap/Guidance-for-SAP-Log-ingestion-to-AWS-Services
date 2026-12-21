<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

Guidance for an AI assistant that helps a customer plan where to deploy the components in this repository. This file covers the choice of AWS accounts and Regions. Each component folder has its own README and AGENTS.md for the deployment steps.

## Goal

Help the customer choose an account layout, then give them a written plan. Do not deploy anything while you plan. Do not change AWS Identity and Access Management (IAM) policies, bucket policies or stacks in the customer accounts unless the customer asks for that step.

## Components

The following table lists the components and the account that runs each one:

| Folder | Job | Runs in |
|---|---|---|
| `aws-sap-logserv-forwarder` | Copies SAP LogServ files to a destination bucket | Staging account |
| `aws-sap-logserv-cloudwatch-ingestion` | Writes the staged records to Amazon CloudWatch Logs | Ingestion account |
| `aws-sap-log-analyst-toolkit` | Configures the CloudWatch agent on SAP hosts and runs the analyst for many systems | The account that owns the SAP hosts |
| `aws-sap-ai-log-analyst` | Queries CloudWatch Logs and analyzes the logs with Amazon Bedrock | Artificial intelligence operations (AIOps) account |
| `aws-sap-ai-log-analyst-mcp-server` | Gives a Model Context Protocol (MCP) client read-only access to the analysis results | AIOps account |

## Recommended pattern

Use this pattern unless the customer gives a reason to use another one:

1. Staging account: one for each Region that receives SAP LogServ data. It runs the forwarder and holds the destination bucket.
2. Ingestion account: one for each Region. It runs the CloudWatch Ingestion connector and holds the log groups and the reader role.
3. AIOps account: one for all Regions. It runs the analyst and the MCP server and holds the data lake.

The diagram is in `images/recommended-deployment-pattern.drawio`. The README explains the pattern and the account merge options.

## Questions to ask the customer

Ask these questions in order. Ask one question at a time and wait for the answer. Record each answer.

1. **Regions.** Ask in which AWS Regions SAP LogServ delivers logs. Ask whether the customer expects to add Regions.
2. **Existing accounts.** Ask whether the customer has an AWS Organizations structure or a landing zone. Ask which accounts the customer can use for logging and for analysis, and who owns each account.
3. **Data residency.** Ask whether rules limit where log data can be processed or stored. If they do, ask which Regions are allowed for Amazon CloudWatch Logs, Amazon Bedrock and the data lake.
4. **Amazon Bedrock.** Ask which Regions offer the models that the customer approved in Amazon Bedrock.
5. **Analysis scope.** Ask whether the customer needs one view across all Regions. Ask how many SAP systems the analyst must cover and how far back the analysis must look.
6. **Operations.** Ask whether separate teams own staging, ingestion and analysis. Ask who approves cross-account access.
7. **Existing logs.** Ask whether the customer already sends SAP logs to CloudWatch Logs. Ask which log group names they use.

## How to choose the layout

Apply these rules to the answers:

- If the customer has one Region, no residency limit, one team and a small landscape, offer the single-account option. Name what it gives up.
- If the customer has more than one Region and no residency limit, recommend the pattern in this file.
- If a residency rule keeps data in each Region, place the analyst, its data lake and an MCP server in each Region. Merge the ingestion account and the AIOps account for each Region. Tell the customer that this option has no single cross-Region view.
- If one team owns staging and ingestion, you can merge the staging account and the ingestion account for each Region. Tell the customer that this removes the cross-account permission between them and the separation of the raw files.
- If the answer to the data residency question is unknown, stop and ask the customer to confirm it before you finish the plan.

Keep the forwarder in the same Region as the SAP LogServ queue and bucket. Keep the connector in that Region too. A connector in another Region reads the bucket through the NAT gateway and adds data transfer charges.

## What to give the customer

Write a plan with these parts:

1. The account map: for each component, the account type, the Region and the reason.
2. The cross-account permissions: for each one, the source, the target, the action and the account where the customer creates it.
3. The values to pass between accounts. These are the destination bucket name and Region and the connector instance role name. They also include the reader role Amazon Resource Name (ARN) of each Region and the data lake bucket and prefix.
4. The settings that depend on the layout. These are the workload name with the Region in it, the assumed role Region, the Amazon Bedrock Region and the analyst schedule of each Region.
5. The open decisions and who must answer them.
6. The deployment order: staging account, then ingestion account, then AIOps account. Create each cross-account permission after the role that it names exists, and test each step before the next one.

## Rules

Follow these rules when you write the plan:

- Use placeholder values in examples: account `111122223333`, Region `us-east-1` and domain `example.internal`. Ask the customer for real values.
- Grant least privilege. Allow only the actions, resources and principals that each link needs.
- Do not put credentials, tokens or customer data in the plan.
- State when you are not sure. Link to the component README for the exact parameters. Do not guess a parameter name.
- Tell the customer to review the IAM policies and the bucket policies before they apply them.
