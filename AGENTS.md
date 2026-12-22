<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

Guidance for an AI assistant that helps a customer plan where to deploy the components in this repository. This file covers the choice of AWS accounts and Regions. Each component folder has its own README and AGENTS.md for the deployment steps.

## Goal

Help the customer choose an account layout, then give them a written plan. Do not deploy anything while you plan. Do not change AWS Identity and Access Management (IAM) policies, bucket policies or stacks in the customer accounts unless the customer asks for that step.

## Components

The following table lists the components and the account that runs each one:

| Component | Folder | Job | Runs in |
|---|---|---|---|
| SAP LogServ Log Forwarder | `aws-sap-logserv-forwarder` | Copies SAP LogServ files from the SAP managed account to the Destination bucket | Staging account |
| CloudWatch Ingestion connector | `aws-sap-logserv-cloudwatch-ingestion` | Reads the Destination bucket and writes the records to Amazon CloudWatch Logs | Ingestion account |
| SAP AI Log Analyst toolkit | `aws-sap-log-analyst-toolkit` | Configures the CloudWatch agent on SAP hosts. A script on the analyst instance runs the analyst for many systems | SAP systems account for the SSM documents (the account that owns the SAP hosts). AIOps account for the batch script |
| SAP AI Log Analyst | `aws-sap-ai-log-analyst` | Queries CloudWatch Logs, analyzes the logs with Amazon Bedrock and writes the results to an S3 data lake | Artificial intelligence operations (AIOps) account |
| SAP AI Log Analyst MCP server | `aws-sap-ai-log-analyst-mcp-server` | Gives a Model Context Protocol (MCP) client read-only access to the data lake | AIOps account |

## Recommended pattern

Use this pattern unless the customer gives a reason to use another one:

1. Staging account: one for each Region that receives SAP LogServ data. It runs the SAP LogServ Log Forwarder. It holds the Destination bucket and the reader role of the connector.
2. Ingestion account: one for each Region. It runs the CloudWatch Ingestion connector. It holds the log groups and the reader role of the analyst. The reader role must allow the `/sap-logserv/*` log groups.
3. AIOps account: one for all Regions. It runs the SAP AI Log Analyst and the SAP AI Log Analyst MCP server and holds the data lake.

The SAP managed account belongs to SAP. It holds the SAP LogServ Amazon S3 bucket and the SAP LogServ Amazon Simple Queue Service (Amazon SQS) queue that the forwarder reads. SAP grants the forwarder read access to them after the customer sends an SAP service request.

The diagram is in `images/recommended-deployment-pattern.drawio`. The scene file is `images/recommended-deployment-pattern.tsx`. The README explains the pattern and the account merge options.

## Pattern without SAP LogServ

Use this pattern when the customer runs SAP systems on Amazon EC2 in the customer's own AWS account and does not use SAP LogServ:

1. SAP systems account: one for each account that owns SAP hosts. It holds the SAP hosts and the instance role of the hosts. The toolkit configures the CloudWatch agent on the hosts. This pattern has no Staging account, no SAP managed account, no forwarder and no CloudWatch Ingestion connector.
2. Ingestion account: one for each Region. It holds Amazon CloudWatch Logs with the `/sap/*` log groups, the reader role and the writer role.
3. AIOps account: one for all Regions. It runs the analyst and the MCP server and holds the data lake. The analyst assumes the reader role in each Ingestion account.

The SAP systems account and the Ingestion account are different accounts in the figure. The toolkit supports this split through the optional parameter `LogsTargetRoleArn` of both SSM documents. The parameter writes `credentials`, `role_arn` in the `logs` section of the agent configuration. Delivery to another account needs three items. The Ingestion account needs a writer role that trusts the instance role of the hosts. The instance role needs `sts:AssumeRole` on the writer role. Both documents need `LogsTargetRoleArn` with the writer role ARN. The delivery is not tested on a host yet. Three items are open: retention and log group listing under the assumed role, Windows append mode, and the size of the Windows document. If the customer prefers one account, merge the SAP systems account and the Ingestion account and leave the parameter empty.

The diagram is in `images/native-toolkit-deployment-pattern.drawio`. The scene file is `images/native-toolkit-deployment-pattern.tsx`. If the customer uses both SAP LogServ and SAP hosts on Amazon EC2, use both patterns. Allow the reader role of the analyst to query the `/sap-logserv/*` and `/sap/*` log groups. The README section Log groups that the analyst reader role allows has the pattern for each case.

## Questions to ask the customer

Ask these questions in order. Ask one question at a time and wait for the answer. Record each answer.

1. **Log source.** Ask whether the customer uses SAP LogServ, runs SAP systems on Amazon EC2 in its own accounts, or both. This answer selects the recommended pattern, the pattern without SAP LogServ, or both.
2. **SAP systems account.** Ask which AWS account holds the SAP systems. Ask whether one account or several accounts hold them. Skip this question when the customer uses only SAP LogServ.
3. **Staging account.** Ask which AWS account receives the SAP LogServ files and holds the Destination bucket in each Region. Ask whether the customer already has the SAP access to the SAP LogServ bucket and queue, and who asks SAP for it. Skip this question when the customer does not use SAP LogServ.
4. **Ingestion account.** Ask which AWS account holds Amazon CloudWatch Logs in each Region. For SAP LogServ, this is the Ingestion account. For SAP hosts on Amazon EC2, ask whether it is the SAP systems account or a separate Ingestion account. A separate account needs cross-account delivery.
5. **AIOps account.** Ask which AWS account runs the analyst and holds the data lake.
6. **Cross-account delivery.** Ask whether the SAP systems account and the Ingestion account differ. If they differ, tell the customer to set `LogsTargetRoleArn` in both toolkit SSM documents. Ask for the name of the instance role of the SAP hosts. Ask who creates the writer role in the Ingestion account, and for its ARN. Tell the customer that the delivery is not tested on a host yet. If they do not differ, use one account and leave the parameter empty. Skip this question when the customer uses only SAP LogServ.
7. **Regions.** Ask in which AWS Regions SAP LogServ delivers logs. Ask whether the customer expects to add Regions.
8. **Existing accounts.** Ask whether the customer has an AWS Organizations structure or a landing zone. Ask which accounts the customer can use for logging and for analysis, and who owns each account.
9. **Data residency.** Ask whether rules limit where log data can be processed or stored. If they do, ask which Regions are allowed for Amazon CloudWatch Logs, Amazon Bedrock and the data lake.
10. **Amazon Bedrock.** Ask which Regions offer the models that the customer approved in Amazon Bedrock.
11. **Analysis scope.** Ask whether the customer needs one view across all Regions. Ask how many SAP systems the analyst must cover and how far back the analysis must look.
12. **Operations.** Ask whether separate teams own staging, ingestion and analysis. Ask who approves cross-account access.
13. **Existing logs.** Ask whether the customer already sends SAP logs to CloudWatch Logs. Ask which log group names they use.

## How to choose the layout

Apply these rules to the answers:

- If the customer does not use SAP LogServ, use the pattern without SAP LogServ. Skip the Staging account, the forwarder and the connector. The customer needs a SAP systems account, an Ingestion account and one AIOps account.
- If the SAP systems account and the Ingestion account differ, use `LogsTargetRoleArn` in both toolkit SSM documents with a writer role in the Ingestion account. Give the three required items from the section on the pattern without SAP LogServ. Or recommend that the customer merges the two accounts.
- If the customer has one Region, no residency limit, one team and a small landscape, offer the single-account option. Name what it gives up.
- If the customer has more than one Region and no residency limit, recommend the pattern in this file.
- If a residency rule keeps data in each Region, place the analyst, its data lake and an MCP server in each Region. Merge the Ingestion account and the AIOps account for each Region. Tell the customer that this option has no single cross-Region view.
- If one team owns staging and ingestion, you can merge the Staging account and the Ingestion account for each Region. Tell the customer that this removes the cross-account permission between them and the separation of the raw files.
- If the answer to the data residency question is unknown, stop and ask the customer to confirm it before you finish the plan.

Keep the forwarder in the same Region as the SAP LogServ queue and bucket. Keep the connector in that Region too. A connector in another Region reads the bucket through the NAT gateway and adds data transfer charges.

## What to give the customer

Write a plan with these parts:

1. The account map: for each component, the account type, the Region and the reason.
2. The cross-account permissions: for each one, the source, the target, the action and the account where the customer creates it. In the recommended pattern, list three permissions. The first is the SAP access to the SAP LogServ bucket and queue. The second is the connector reader role in the Staging account. The third is the analyst reader role in the Ingestion account. In the pattern without SAP LogServ, list the writer role (SAP systems account to Ingestion account) and the reader role (AIOps account to Ingestion account).
3. The values to pass between accounts. For the recommended pattern, these are the Destination bucket name and Region and the connector instance role Amazon Resource Name (ARN). They also include the connector reader role ARN for `source.role_arn` and for the connector parameter `CrossAccountRoleArns`. For each Region, they include the analyst instance role ARN and the analyst reader role ARN. For the pattern without SAP LogServ, they are the writer role ARN, the instance role name of the SAP hosts and the reader role ARN. The writer role ARN is the value of `LogsTargetRoleArn`. Include the data lake bucket, prefix and Region, and the `data_lake_*` keys of the analyst workload config.
4. The settings that depend on the layout. These are the workload name with the Region in it, the assumed role Region, the Amazon Bedrock Region and the analyst schedule of each Region.
5. The open decisions and who must answer them.
6. The deployment order. Create each cross-account permission after the role that it names exists, and test each step before the next one. For the recommended pattern, the order is as follows. Repeat steps 1 to 4 and step 7 for each Region:
   1. In the Staging account, deploy the SAP LogServ Log Forwarder. SAP must grant the access to the SAP LogServ bucket and queue first. Confirm that the Destination bucket receives files.
   2. In the Ingestion account, deploy the CloudWatch Ingestion connector stack. Do not run the connector yet. The stack has no output for the instance role ARN. Find the connector instance role in the stack resources (logical ID `InstanceRole`) and read its ARN.
   3. In the Staging account, create the connector reader role `logserv-s3-reader`. It trusts the connector instance role.
   4. In the Ingestion account, update the connector stack with `CrossAccountRoleArns` set to the reader role ARN. Set `source.role_arn` to the same ARN. Run the connector and confirm that the log groups receive records.
   5. In the AIOps account, create the S3 data lake bucket with versioning and a TLS-only policy.
   6. In the AIOps account, deploy the SAP AI Log Analyst and read the `InstanceRoleArn` output. Give the analyst instance role write access to the data lake prefix.
   7. In the Ingestion account, create the analyst reader role `ai-log-analyst-cw-reader`. It trusts the analyst instance role and allows the `/sap-logserv/*` log groups.
   8. In the AIOps account, update the analyst stack with `CrossAccountRoleArns` set to the reader role ARN of each Region.
   9. In the AIOps account, set the `data_lake_*` keys in the workload config: `data_lake_location`, `data_lake_workload_name` with the Region in it, `data_lake_output_analysis_text: "Y"` and `data_lake_output_compressed_logs: "Y"`. Then run the analyst on a two-hour window and confirm that it writes the data lake.
   10. In the AIOps account, deploy the SAP AI Log Analyst MCP server.

   For the pattern without SAP LogServ, the order is as follows. With one account, skip steps 1 and 2 and leave `LogsTargetRoleArn` empty:
   1. In the Ingestion account, create the writer role `sap-logs-writer`. It trusts the instance role of the SAP hosts. The agent creates the log groups, so do not create them.
   2. In the SAP systems account, add `sts:AssumeRole` on the writer role to the instance role of the hosts.
   3. In the SAP systems account, deploy the toolkit stacks. Run the documents on one test host with `LogsTargetRoleArn` set to the writer role ARN. Check that the log groups in the Ingestion account receive lines.
   4. In the SAP systems account, roll out to the other hosts with Run Command or a State Manager association.
   5. In the AIOps account, create the S3 data lake bucket, deploy the SAP AI Log Analyst and read the `InstanceRoleArn` output. Give the analyst instance role write access to the data lake prefix.
   6. In the Ingestion account, create the reader role `ai-log-analyst-cw-reader`. It trusts the analyst instance role and allows the `/sap/*` log groups.
   7. In the AIOps account, update the analyst stack with `CrossAccountRoleArns`. Set the `data_lake_*` keys, run the analyst on a two-hour window and install the toolkit batch runner `ai-log-analyst-run-batch` on the analyst instance.
   8. In the AIOps account, deploy the SAP AI Log Analyst MCP server.

## Example account IDs

Use the following example account IDs in every plan and every example. They are example values only. Ask the customer for real values:

| Account | Example ID |
|---|---|
| AIOps account | `111122223333` |
| SAP managed account | `222233334444` |
| Ingestion account | `444455556666` |
| SAP systems account | `555566667777` |
| Staging account | `777788889999` |

## Rules

Follow these rules when you write the plan:

- Use placeholder values in examples: the account IDs in Example account IDs, bucket `amzn-s3-demo-bucket`, Region `us-east-1`, domain `example.internal` and CIDR `10.0.0.0/16`. Ask the customer for real values.
- Grant least privilege. Allow only the actions, resources and principals that each link needs.
- Do not put credentials, tokens or customer data in the plan.
- State when you are not sure. Link to the component README for the exact parameters. Do not guess a parameter name.
- Tell the customer to review the IAM policies and the bucket policies before they apply them.
