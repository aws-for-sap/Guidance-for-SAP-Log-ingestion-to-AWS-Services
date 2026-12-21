<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

AWS code samples are example code that demonstrates practical implementations of AWS services for specific use cases and scenarios.

These application solutions are not supported products in their own right, but educational examples to help our customers use our products for their applications. As our customer, any applications you integrate these examples into should be thoroughly tested, secured, and optimized according to your business's security standards & policies before deploying to production or handling production workloads.

# Guidance for SAP Log ingestion to AWS Services

This repository provides guidance and a reference implementation for ingesting SAP logs into AWS services.

## Solutions

The repository has the following folders. Each folder has its own README:

- **[AWS SAP LogServ Log Forwarder](aws-sap-logserv-forwarder/README.md)**: A serverless application built with AWS Lambda and the AWS Serverless Application Model (AWS SAM). It reads RISE with SAP LogServ event notifications for Amazon Simple Storage Service (Amazon S3) from Amazon Simple Queue Service (Amazon SQS) and filters them. It copies the log files that match to a destination Amazon S3 bucket. The [README](aws-sap-logserv-forwarder/README.md) describes the architecture, parameters and deployment steps.
- **[AWS SAP LogServ CloudWatch Ingestion Solution](aws-sap-logserv-cloudwatch-ingestion/README.md)**: A connector that reads SAP LogServ log files from Amazon S3 and writes each record to Amazon CloudWatch Logs. It uses one log group for each SAP system and log type. The [README](aws-sap-logserv-cloudwatch-ingestion/README.md) describes the architecture, the deployment and the security guidance.
- **[AWS SAP AI Log Analyst](aws-sap-ai-log-analyst/README.md)**: A batch program that queries Amazon CloudWatch Logs and analyzes the logs with Amazon Bedrock. It writes a report and an HTML dashboard of the issues that it finds. The [README](aws-sap-ai-log-analyst/README.md) describes the architecture, the configuration and the security guidance.
- **[AWS SAP Log Analyst Toolkit](aws-sap-log-analyst-toolkit/README.md)**: AWS Systems Manager documents that configure the Amazon CloudWatch agent on SAP hosts. The toolkit also has a script that runs the AI Log Analyst for many SAP systems. The [README](aws-sap-log-analyst-toolkit/README.md) describes the tools and the deployment steps.
- **[AWS SAP AI Log Analyst MCP Server](aws-sap-ai-log-analyst-mcp-server/README.md)**: A read-only Model Context Protocol (MCP) server. It gives an MCP client access to an Amazon S3 data lake of SAP log analysis that the AI Log Analyst sample writes. The [README](aws-sap-ai-log-analyst-mcp-server/README.md) describes the tools, the deployment options and the security guidance.

## Recommended deployment pattern

RISE with SAP LogServ can deliver logs in more than one AWS Region. The components in this repository form a pipeline, and each component runs in an AWS account that you choose. The following pattern separates the accounts by job and by Region. It limits the access that each account needs and keeps the log data of each Region in that Region until the analysis step.

The following figure shows the pattern for two Regions.

Figure 1: Recommended deployment pattern for two Regions

![Architecture diagram of a staging account and an ingestion account for each Region and one AIOps account.](images/recommended-deployment-pattern.svg)

The figure shows two Regions. In each Region, SAP delivers log files to an SAP managed Amazon S3 bucket and sends events to an Amazon SQS queue. The AWS SAP LogServ Log Forwarder in the staging account reads the queue. It reads each file from the SAP managed bucket and copies the file to the destination bucket. The AWS SAP LogServ CloudWatch Ingestion connector in the ingestion account assumes a reader role in the staging account. It reads the destination bucket and writes the records to Amazon CloudWatch Logs. One artificial intelligence operations (AIOps) account runs the AWS SAP AI Log Analyst and the AWS SAP AI Log Analyst MCP Server. The analyst assumes a reader role in each ingestion account and queries the log groups. It calls Amazon Bedrock to analyze the logs and writes its results to an Amazon S3 data lake in the AIOps account. An MCP client or AIOps agent reads the data lake through the MCP server. In the figure, the connector, the analyst and the MCP server run on Amazon EC2. Green arrows show access to Amazon S3, and blue arrows show other calls. Each label names the action. A read arrow points to the resource that is read.

The following table shows where to deploy each component:

| Component | Recommended account | Number of accounts | Why |
|---|---|---|---|
| AWS SAP LogServ Log Forwarder | Staging account | One for each Region | The account holds the destination bucket and receives the SAP events for that Region. Only the connector needs to read the bucket. |
| AWS SAP LogServ CloudWatch Ingestion | Ingestion account | One for each Region | The account holds the log groups and the reader role for that Region. Queries and retention apply to the log groups in the same Region. |
| AWS SAP AI Log Analyst and AWS SAP AI Log Analyst MCP Server | AIOps account | One for all Regions | The analyst reads the log groups of every Region through reader roles. The data lake gives the MCP server one view across Regions. |

The AWS SAP Log Analyst Toolkit runs on the SAP hosts and in the account that owns them. It does not need a separate account.

### Links between the accounts

The accounts connect through two permissions. Create both permissions with least privilege.

| From | To | Permission | Created in |
|---|---|---|---|
| Connector instance role in the ingestion account | Destination bucket in the staging account | A reader role that the connector instance role can assume. The role allows read access to the LogServ prefix. Set its ARN in `source.role_arn` | Staging account |
| Analyst instance role in the AIOps account | Log groups in the ingestion account | A reader role that the analyst instance role can assume. The role allows Amazon CloudWatch Logs Insights queries on the `/sap-logserv/*` log groups of that Region | Ingestion account |

The MCP server reads only the data lake bucket in the AIOps account. It does not need access to the staging account or the ingestion account.

### Merge accounts if you prefer

You can use fewer accounts. Each merge removes a cross-account permission and an account boundary. The following table lists the options:

| Option | Accounts | Use this option when | What you give up |
|---|---|---|---|
| Recommended | A staging account and an ingestion account for each Region, one AIOps account | You have more than one Region, or separate teams own staging, ingestion and analysis | Nothing. This option needs the most accounts. |
| Merge staging and ingestion | One account for each Region, plus the AIOps account | One team owns staging and ingestion | The separation between the raw LogServ files and the CloudWatch log groups |
| Merge ingestion and AIOps | One account for each Region that runs ingestion and analysis | Data residency rules keep the analysis in each Region | The single view across Regions. Each Region needs its own MCP server, or you copy the results to one data lake. |
| One account for each Region | One account for each Region that runs all components | You want no cross-account access | The single view across Regions and the account separation |
| One account | One account in one Region | You have one LogServ Region, no data residency limit, one team and a small landscape | The separation between jobs, and the option to add Regions without a redesign |

### Decisions for multiple Regions

Make these decisions before you deploy the analyst across Regions:

- **Data residency.** The analyst sends log lines to the Amazon Bedrock Region that you set for each workload. It stores its results in the data lake Region. Confirm that this meets your rules. If it does not, run an analyst and a data lake in each Region.
- **One data lake for each MCP server.** The MCP server reads one bucket and prefix. To answer questions across Regions, write the results of all Regions to one data lake. To keep a data lake in each Region, deploy one MCP server for each data lake.
- **Workload names.** Put the Region in each workload name, for example `PRD-EU-<SID>`. The same SAP system ID, and the `multi-sid` and `no-sid` groups, can exist in more than one Region.
- **Network cost.** The analyst calls the Amazon CloudWatch Logs endpoint of each ingestion Region. Calls to a Region other than the AIOps Region leave the analyst VPC through its network address translation (NAT) gateway. NAT gateway data processing charges apply in the AIOps account. To reduce this cost, you can create an interface VPC endpoint for CloudWatch Logs (AWS PrivateLink) in the AIOps account. An interface endpoint has an hourly charge for each Availability Zone and a charge for each GB processed. Cross-Region interface endpoints to AWS services are available in some Regions only. Check that CloudWatch Logs and your Regions are supported, and compare the cost for your query volume before you use this option.
- **Query cost and quotas.** The analyst runs its queries with the reader role of the ingestion account. The Logs Insights charge for the data scanned and the quota for concurrent queries therefore apply in the ingestion account, not in the AIOps account.
- **Retention.** The analyst can look back only as far as the retention period of the log groups.
- **Schedule.** Start the analyst runs after the connector run of each Region.

The README of each component has the deployment steps and the settings. If an AI assistant helps you plan the deployment, point it to [AGENTS.md](AGENTS.md).

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](LICENSE) file.


## Notices
Customers are responsible for making their own independent assessment of the information in this Guidance. This Guidance: (a) is for informational purposes only, (b) represents AWS current product offerings and practices, which are subject to change without notice, and (c) does not create any commitments or assurances from AWS and its affiliates, suppliers or licensors. AWS products or services are provided “as is” without warranties, representations, or conditions of any kind, whether express or implied. AWS responsibilities and liabilities to its customers are controlled by AWS agreements, and this Guidance is not part of, nor does it modify, any agreement between AWS and its customers.
