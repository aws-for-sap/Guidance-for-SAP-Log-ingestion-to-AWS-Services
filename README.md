<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

AWS code samples are example code that demonstrates practical implementations of AWS services for specific use cases and scenarios.

These application solutions are not supported products in their own right, but educational examples to help our customers use our products for their applications. As our customer, any applications you integrate these examples into should be thoroughly tested, secured, and optimized according to your business's security standards & policies before deploying to production or handling production workloads.

# Guidance for SAP Log ingestion to AWS Services

This repository provides guidance and a reference implementation for ingesting SAP logs into AWS services.

## Components

The repository has the following component folders. Each folder has its own README:

- **[SAP LogServ Log Forwarder](aws-sap-logserv-forwarder/README.md)**: A serverless application built with AWS Lambda and the AWS Serverless Application Model (AWS SAM). It reads RISE with SAP LogServ event notifications for Amazon Simple Storage Service (Amazon S3) from Amazon Simple Queue Service (Amazon SQS) and filters them. It copies the log files that match from the SAP managed account to the Destination bucket in the Staging account. The [README](aws-sap-logserv-forwarder/README.md) describes the architecture, parameters and deployment steps.
- **[CloudWatch Ingestion connector](aws-sap-logserv-cloudwatch-ingestion/README.md)**: A connector that reads the SAP LogServ log files from the Destination bucket. It writes each record to Amazon CloudWatch Logs in the Ingestion account. It uses one log group for each SAP system and log type. The [README](aws-sap-logserv-cloudwatch-ingestion/README.md) describes the architecture, the deployment and the security guidance.
- **[SAP AI Log Analyst](aws-sap-ai-log-analyst/README.md)**: A batch program that queries Amazon CloudWatch Logs and analyzes the logs with Amazon Bedrock. It writes a report and an HTML dashboard of the issues that it finds. It can also write results to an S3 data lake in the AIOps account. The [README](aws-sap-ai-log-analyst/README.md) describes the architecture, the configuration and the security guidance.
- **[SAP AI Log Analyst toolkit](aws-sap-log-analyst-toolkit/README.md)**: AWS Systems Manager documents that configure the Amazon CloudWatch agent on SAP hosts. The toolkit also has a script that runs the SAP AI Log Analyst for many SAP systems. The script runs on the analyst instance in the AIOps account. The [README](aws-sap-log-analyst-toolkit/README.md) describes the tools and the deployment steps.
- **[SAP AI Log Analyst MCP server](aws-sap-ai-log-analyst-mcp-server/README.md)**: A read-only Model Context Protocol (MCP) server. It gives an MCP client access to the S3 data lake of SAP log analysis in the AIOps account. The SAP AI Log Analyst writes this data lake. The [README](aws-sap-ai-log-analyst-mcp-server/README.md) describes the tools, the deployment options and the security guidance.

## Recommended deployment pattern

RISE with SAP LogServ can deliver logs in more than one AWS Region. The components in this repository form a pipeline, and each component runs in an AWS account that you choose. The following pattern separates the accounts by job and by Region. It limits the access that each account needs and keeps the log data of each Region in that Region until the analysis step.

The following figure shows the pattern for two Regions.

Figure 1: Recommended deployment pattern for two Regions

![Architecture diagram of a Staging account and an Ingestion account for each of two Regions, and one AIOps account.](images/recommended-deployment-pattern.svg)

The figure shows two Regions. In each Region, the SAP managed account holds the SAP LogServ Amazon S3 bucket and the SAP LogServ Amazon SQS queue. The bucket sends an event to the queue for each new file. The SAP LogServ Log Forwarder in the Staging account pulls the events from the queue. It reads each file from the SAP LogServ bucket and copies the file to the Destination bucket. The CloudWatch Ingestion connector in the Ingestion account assumes a reader role in the Staging account. It reads the Destination bucket and writes the records to Amazon CloudWatch Logs in the Ingestion account. The label read on this arrow includes the assumed reader role. One artificial intelligence operations (AIOps) account runs the SAP AI Log Analyst and the SAP AI Log Analyst MCP server. The analyst assumes a reader role in each Ingestion account and queries the log groups. It calls Amazon Bedrock to analyze the logs and writes its results to the S3 data lake in the AIOps account. An MCP client or AIOps agent reads the data lake through the MCP server. The MCP server only reads the data lake. In the figure, the connector, the analyst and the MCP server run on Amazon EC2. The analyst and the MCP server can also run on Amazon Bedrock AgentCore Runtime. Their READMEs describe this option. Green arrows show access to Amazon S3, and blue arrows show other calls. Each label names the action. A read arrow points to the resource that is read.

The following table shows where to deploy each component:

| Component | Recommended account | Number of accounts | Why |
|---|---|---|---|
| SAP LogServ Log Forwarder | Staging account | One for each Region | The account holds the Destination bucket. The forwarder reads the SAP LogServ queue and bucket of that Region. Only the connector needs to read the Destination bucket. |
| CloudWatch Ingestion connector | Ingestion account | One for each Region | The account holds the log groups and the reader role for that Region. Queries and retention apply to the log groups in the same Region. |
| SAP AI Log Analyst and SAP AI Log Analyst MCP server | AIOps account | One for all Regions | The analyst reads the log groups of every Region through reader roles. The data lake gives the MCP server one view across Regions. |

The SAP AI Log Analyst toolkit runs on the SAP hosts and in the account that owns them. It does not need a separate account. For SAP systems that do not use SAP LogServ, see [Deployment pattern without SAP LogServ](#deployment-pattern-without-sap-logserv).

### Example account IDs

The documents in this repository use the following example account IDs. They are example values only. Replace them with your own account IDs:

| Account | Example ID |
|---|---|
| AIOps account | `111122223333` |
| SAP managed account | `222233334444` |
| Ingestion account | `444455556666` |
| SAP systems account | `555566667777` |
| Staging account | `777788889999` |

Use the same example IDs in the README of every component.

### Links between the accounts

The accounts connect through two permissions that you create and one permission that SAP grants. Create your permissions with least privilege.

| From | To | Permission | Created in |
|---|---|---|---|
| Forwarder role in the Staging account | SAP LogServ bucket and queue in the SAP managed account | Read access to the bucket and the queue. SAP grants this access after you send an SAP service request | SAP managed account, by SAP |
| Connector instance role in the Ingestion account | Destination bucket in the Staging account | A reader role that the connector instance role can assume, for example `logserv-s3-reader`. The role allows `s3:ListBucket` and `s3:GetObject` on the LogServ prefix. Set its ARN in `source.role_arn`, and in the connector stack parameter `CrossAccountRoleArns` | Staging account |
| Analyst instance role in the AIOps account | Log groups in the Ingestion account | A reader role that the analyst instance role can assume, for example `ai-log-analyst-cw-reader`. The role allows Amazon CloudWatch Logs Insights queries on the `/sap-logserv/*` log groups of that Region. Set its ARN in the analyst stack parameter `CrossAccountRoleArns` | Ingestion account |

The MCP server reads only the data lake bucket in the AIOps account. It does not need access to the Staging account or the Ingestion account. The reader role that the connector uses is the recommended link between the Staging account and the Ingestion account. The forwarder README describes `AllowedPrincipalArns` as an alternative for readers that do not assume a role.

### Log groups that the analyst reader role allows

The reader role of the analyst in the Ingestion account allows the actions `logs:DescribeLogGroups`, `logs:StartQuery` and `logs:GetQueryResults`. Limit `logs:StartQuery` to the log groups of your pattern. The connector writes `/sap-logserv/*` log groups, and the toolkit writes `/sap/*` log groups. The following table shows the log group name pattern for each case. Add each pattern to the `Resource` list of `logs:StartQuery` and add the same ARN with `:*` at the end:

| Case | Log group name pattern in the reader role |
|---|---|
| Recommended pattern | `/sap-logserv/*` |
| Pattern without SAP LogServ | `/sap/*` |
| Both patterns | `/sap-logserv/*` and `/sap/*` |

For example, the ARN for the recommended pattern is `arn:aws:logs:us-east-1:444455556666:log-group:/sap-logserv/*`. Use the Region and the Ingestion account ID of your own log groups. The analyst stack parameter `LogGroupNamePattern` limits only the log groups in the AIOps account. The reader role controls the log groups in the Ingestion account. The [analyst README](aws-sap-ai-log-analyst/README.md) has the full policy.

### Deployment order for the recommended pattern

Create each role before the policy or setting that names it. Test each step before the next one. Repeat steps 1 to 4 and step 7 for each Region. Use the following order:

1. In the Staging account, deploy the SAP LogServ Log Forwarder. SAP must grant the access to the SAP LogServ bucket and queue first. Check that the Destination bucket receives files.
2. In the Ingestion account, deploy the CloudWatch Ingestion connector stack. Do not run the connector yet. The stack has no output for the instance role ARN. Find the connector instance role in the stack resources (logical ID `InstanceRole`) and read its ARN.
3. In the Staging account, create the reader role `logserv-s3-reader`. Its trust policy names the connector instance role. The role allows `s3:ListBucket` and `s3:GetObject` on the LogServ prefix.
4. In the Ingestion account, update the connector stack with `CrossAccountRoleArns` set to the reader role ARN. Set `source.role_arn` to the same ARN. Run the connector and check that the log groups receive records.
5. In the AIOps account, create the S3 data lake bucket. Turn on versioning and require TLS, as the MCP server README describes in the section Data lake bucket settings.
6. In the AIOps account, deploy the SAP AI Log Analyst and read the `InstanceRoleArn` output. Give the instance role write access to the data lake prefix.
7. In the Ingestion account, create the reader role `ai-log-analyst-cw-reader`. Its trust policy names the analyst instance role. It allows the log groups in the previous section.
8. In the AIOps account, update the analyst stack with `CrossAccountRoleArns` set to the reader role ARN of each Region.
9. In the AIOps account, write the workload config with the data lake keys, and run the analyst on a two-hour window. Check that it writes the data lake. The keys are listed in the following section.
10. In the AIOps account, deploy the SAP AI Log Analyst MCP server.

### Data lake keys

The analyst writes no data lake records by default. Set the following keys in the workload config before you deploy the MCP server:

| Key | Value |
|---|---|
| `data_lake_location` | The bucket path and Region of the S3 data lake, for example `s3://amzn-s3-demo-bucket/ai-log-analyst/` |
| `data_lake_workload_name` | The workload name with the Region in it, for example `PRD-EU-<SID>` |
| `data_lake_output_analysis_text` | `"Y"` |
| `data_lake_output_compressed_logs` | `"Y"`. This key needs `use_algorithmic_log_compression: "Y"`. |

### Values that pass between the accounts

The following table lists the values that one step produces and a later step uses:

| Value | Produced by | Used by |
|---|---|---|
| Destination bucket name and Region | Forwarder stack output `DestBucketNameOutput` | Connector parameters `SourceBucketName` and `SourceRegion`. Set `SourcePrefix` as the connector README describes. |
| Connector instance role ARN | Connector stack resource `InstanceRole` | Trust policy of `logserv-s3-reader` |
| Reader role ARN in the Staging account | Step 3 | Connector `source.role_arn` and `CrossAccountRoleArns` |
| Analyst instance role ARN | Analyst stack output `InstanceRoleArn` | Trust policy of `ai-log-analyst-cw-reader` |
| Reader role ARN in the Ingestion account | Step 7 | Analyst `CrossAccountRoleArns` and `default_assume_role_arn_on_all_cw_log_groups` |
| Data lake bucket, prefix and Region | Step 5 | Analyst `data_lake_location` and the MCP server data lake settings |

### Merge accounts if you prefer

You can use fewer accounts. Each merge removes a cross-account permission and an account boundary. The following table lists the options:

| Option | Accounts | Use this option when | What you give up |
|---|---|---|---|
| Recommended | A Staging account and an Ingestion account for each Region, one AIOps account | You have more than one Region, or separate teams own staging, ingestion and analysis | Nothing. This option needs the most accounts. |
| Merge the Staging and Ingestion accounts | One account for each Region, plus the AIOps account | One team owns staging and ingestion | The separation between the raw LogServ files and the CloudWatch log groups |
| Merge the Ingestion and AIOps accounts | One account for each Region that runs ingestion and analysis | Data residency rules keep the analysis in each Region | The single view across Regions. Each Region needs its own MCP server, or you copy the results to one data lake. |
| One account for each Region | One account for each Region that runs all components | You want no cross-account access | The single view across Regions and the account separation |
| One account | One account in one Region | You have one LogServ Region, no data residency limit, one team and a small landscape | The separation between jobs, and the option to add Regions without a redesign |

### Decisions for multiple Regions

Make these decisions before you deploy the analyst across Regions:

- **Data residency.** The analyst sends log lines to the Amazon Bedrock Region that you set for each workload. It stores its results in the data lake Region. Confirm that this meets your rules. If it does not, run an analyst and a data lake in each Region.
- **One data lake for each MCP server.** The MCP server reads one bucket and prefix. To answer questions across Regions, write the results of all Regions to one data lake. To keep a data lake in each Region, deploy one MCP server for each data lake.
- **Workload names.** Put the Region in each workload name, for example `PRD-EU-<SID>`. The same SAP system ID, and the `multi-sid` and `no-sid` groups, can exist in more than one Region.
- **Network cost.** The analyst calls the Amazon CloudWatch Logs endpoint of the Region of each Ingestion account. Calls to a Region other than the AIOps Region leave the analyst VPC through its network address translation (NAT) gateway. NAT gateway data processing charges apply in the AIOps account. To reduce this cost, you can create an interface VPC endpoint for CloudWatch Logs (AWS PrivateLink) in the AIOps account. An interface endpoint has an hourly charge for each Availability Zone and a charge for each GB processed. Cross-Region interface endpoints to AWS services are available in some Regions only. Check that CloudWatch Logs and your Regions are supported, and compare the cost for your query volume before you use this option.
- **Query cost and quotas.** The analyst runs its queries with the reader role of the Ingestion account. The Logs Insights charge for the data scanned and the quota for concurrent queries therefore apply in the Ingestion account, not in the AIOps account.
- **Retention.** The analyst can look back only as far as the retention period of the log groups.
- **Schedule.** Start the analyst runs after the connector run of each Region.

The README of each component has the deployment steps and the settings. If the MCP server runs in another account than the data lake, see the MCP server README. If an AI assistant helps you plan the deployment, point it to [AGENTS.md](AGENTS.md).

## Deployment pattern without SAP LogServ

Use this pattern when your SAP systems run on Amazon EC2 in your own AWS account and you do not use RISE with SAP LogServ. The logs come from your SAP hosts, not from SAP. This pattern has no SAP managed account. It does not use the SAP LogServ Log Forwarder or the CloudWatch Ingestion connector. It has no Staging account.

The following figure shows the pattern for one Region.

Figure 2: Deployment pattern without SAP LogServ

![Architecture diagram of SAP hosts that send logs to an Ingestion account, and an AIOps account that reads the logs.](images/native-toolkit-deployment-pattern.svg)

The figure shows one Region with two accounts, and one AIOps account. The SAP systems account holds your SAP hosts on Linux and Windows, which run on Amazon EC2. The [SAP AI Log Analyst toolkit](aws-sap-log-analyst-toolkit/README.md) provides AWS Systems Manager documents. AWS Systems Manager Run Command runs the documents on the hosts and configures the Amazon CloudWatch agent. The agent sends the logs to Amazon CloudWatch Logs in the Ingestion account, which is a different account. The label send logs on this arrow includes the assumed writer role. The Ingestion account holds the log groups, the writer role and the reader role. One AIOps account runs the [SAP AI Log Analyst](aws-sap-ai-log-analyst/README.md) and the [SAP AI Log Analyst MCP server](aws-sap-ai-log-analyst-mcp-server/README.md), as in the recommended pattern. The analyst assumes the reader role in the Ingestion account and queries the log groups. It calls Amazon Bedrock to analyze the logs and writes its results to the S3 data lake in the AIOps account. An MCP client or AIOps agent reads the data lake through the MCP server. In the figure, the analyst and the MCP server run on Amazon EC2. Green arrows show access to Amazon S3, blue arrows show other calls, and black arrows show management actions. If you have more than one Region, repeat the Ingestion account and its roles in each Region.

The following table shows which pattern to use:

| Your situation | Pattern | Components |
|---|---|---|
| SAP delivers your logs with RISE with SAP LogServ | Recommended deployment pattern | SAP LogServ Log Forwarder, CloudWatch Ingestion connector, SAP AI Log Analyst and SAP AI Log Analyst MCP server |
| Your SAP systems run on Amazon EC2 in your accounts and you manage their logs | This pattern | SAP AI Log Analyst toolkit, SAP AI Log Analyst and SAP AI Log Analyst MCP server |
| You have both | Both patterns | All components. Send both sets of logs to CloudWatch Logs in an Ingestion account of each Region. |

If you use both patterns, allow the reader role of the analyst to query the `/sap-logserv/*` and `/sap/*` log groups. See [Log groups that the analyst reader role allows](#log-groups-that-the-analyst-reader-role-allows).

The following table shows where to deploy each component in this pattern:

| Component | Account | Number of accounts | Why |
|---|---|---|---|
| SAP AI Log Analyst toolkit | SAP systems account | One for each account that owns SAP hosts | The account owns the SAP hosts. The toolkit configures the CloudWatch agent on the hosts of that account. |
| Log groups, reader role and writer role | Ingestion account | One for each Region | The account holds the `/sap/*` log groups. It is the one place where the analyst reads the logs of the Region. |
| SAP AI Log Analyst and SAP AI Log Analyst MCP server | AIOps account | One for all Regions | The analyst reads the log groups of every Region through reader roles. The data lake gives the MCP server one view across Regions. |

The accounts connect through two permissions. The first permission lets the SAP hosts write logs to the Ingestion account. The second permission lets the analyst read the logs. For the second permission, the analyst instance role in the AIOps account assumes a reader role in the Ingestion account. The reader role allows Amazon CloudWatch Logs Insights queries on the `/sap/*` log groups. If you also use SAP LogServ, see [Log groups that the analyst reader role allows](#log-groups-that-the-analyst-reader-role-allows). The MCP server reads only the data lake bucket in the AIOps account.

The toolkit supports the first permission through the optional parameter `LogsTargetRoleArn` of both SSM documents. When you set it, the documents write the role ARN to `credentials`, `role_arn` in the `logs` section of the agent configuration. The agent assumes the role and sends the logs to the account that owns the role. The `CWAgent` metrics stay in the SAP systems account. When the parameter is empty, the agent sends the logs to the account of the host. Delivery to another account needs the following items:

1. A writer role in the Ingestion account. Its trust policy names the instance role of the SAP hosts. It allows `logs:CreateLogGroup`, `logs:CreateLogStream`, `logs:DescribeLogStreams`, `logs:PutLogEvents` and `logs:PutRetentionPolicy` on the `/sap/*` log groups. It also allows `logs:DescribeLogGroups`.
2. A policy on the instance role of the SAP hosts that allows `sts:AssumeRole` on the writer role.
3. The parameter `LogsTargetRoleArn` with the writer role ARN, set in both toolkit SSM documents.

Create each role before the policy or document that names it. Use the following order:

1. In the Ingestion account, create the writer role `sap-logs-writer`. The agent creates the log groups, so you do not create them.
2. In the SAP systems account, add the `sts:AssumeRole` policy for the writer role to the instance role of the SAP hosts.
3. In the SAP systems account, deploy the toolkit SSM documents. Run them on one test host with `LogsTargetRoleArn` set, and check that the log groups in the Ingestion account receive lines.
4. Create the State Manager association with the same parameters, or use Run Command, to roll out to the other hosts.
5. In the AIOps account, create the S3 data lake bucket, deploy the SAP AI Log Analyst and read the `InstanceRoleArn` output. Give the instance role write access to the data lake prefix.
6. In the Ingestion account, create the reader role `ai-log-analyst-cw-reader`. Its trust policy names the analyst instance role. It allows the `/sap/*` log groups.
7. In the AIOps account, update the analyst stack with `CrossAccountRoleArns`. Set the workload config with the keys in [Data lake keys](#data-lake-keys), and run the analyst on a two-hour window. Install the batch runner `ai-log-analyst-run-batch` of the toolkit on the analyst instance.
8. In the AIOps account, deploy the SAP AI Log Analyst MCP server.

The [toolkit README](aws-sap-log-analyst-toolkit/README.md) has the policies and the verification commands. The delivery is not tested on a host yet. The following items are open:

- The agent sets the retention and lists log groups. These calls must use the assumed role. Confirm this on a test host.
- On Windows in append mode, the AWS documentation does not state whether the agent keeps `credentials` when it merges the file with another configuration. Test this on a host that has a second configuration.
- Deploy the Windows stack once to confirm that SSM accepts the size of the Windows document.

The simple alternative is to merge the SAP systems account and the Ingestion account. Then the agent writes to the account of the host, and you leave `LogsTargetRoleArn` empty. The merge options in [Merge accounts if you prefer](#merge-accounts-if-you-prefer) also apply to this pattern. For example, you can use one account for the SAP hosts, the log groups and the analyst when one team owns all three. The log group names hold no account ID, so use one SID in one Ingestion account.

## Files in this repository

The root of the repository holds the following files and folders:

| File or folder | Content |
|---|---|
| `README.md` | This guidance |
| `AGENTS.md` | Guidance for an AI assistant that plans the deployment |
| `CONTRIBUTING.md` | Rules for changes in this repository |
| `images/recommended-deployment-pattern.*` | Figure 1 as `.drawio`, `.svg`, `.png` and `.tsx` scene |
| `images/native-toolkit-deployment-pattern.*` | Figure 2 as `.drawio`, `.svg`, `.png` and `.tsx` scene |

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](LICENSE) file.


## Notices
Customers are responsible for making their own independent assessment of the information in this Guidance. This Guidance: (a) is for informational purposes only, (b) represents AWS current product offerings and practices, which are subject to change without notice, and (c) does not create any commitments or assurances from AWS and its affiliates, suppliers or licensors. AWS products or services are provided “as is” without warranties, representations, or conditions of any kind, whether express or implied. AWS responsibilities and liabilities to its customers are controlled by AWS agreements, and this Guidance is not part of, nor does it modify, any agreement between AWS and its customers.
