<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# SAP AI Log Analyst toolkit

> **Important:** This sample code is a non-production reference implementation. It is for demonstration and evaluation. It is not intended for production use without your own review, testing and security assessment. Before you use it with production workloads, review the AWS Identity and Access Management (IAM) permissions and the cost. Also review the logs that it collects with their retention, and the changes that it makes on each host. See [Notices](#notices).

## Overview

The SAP AI Log Analyst reads logs in Amazon CloudWatch Logs and uses Amazon Bedrock to report on them. It is in the `aws-sap-ai-log-analyst` folder of the Guidance repository: [SAP AI Log Analyst](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst). The SAP AI Log Analyst toolkit covers the work before and around the analyst in a multi-system SAP landscape:

- **Collect.** It configures the Amazon CloudWatch agent on SAP hosts on Linux and on Windows print and SAP EHS WWI hosts. All logs use one log group naming convention.
- **Schedule.** It runs the analyst for many SAP systems from one cron line, under one lock.

SAP EHS WWI is the Windows Wordprocessor Integration of SAP Environment, Health, and Safety. The toolkit has three tools, and each tool works on its own:

| Tool | Type | Runs as | Use it to |
|---|---|---|---|
| `AILogAnalyst-DeployCWAgentConfig` | AWS Systems Manager (SSM) Command document, created by an AWS CloudFormation template | `root` on the Linux host | Detect the SAP role of the host and ship its SAP, SAP HANA, Pacemaker and OS logs. It also covers SAP Cloud Connector, the SAP HANA Data Provisioning Agent and Redwood RunMyJobs |
| `AILogAnalyst-DeployCWAgentConfig-Windows` | SSM Command document, created by a CloudFormation template | `SYSTEM` on the Windows host | Ship Windows event channels, printer status and WWI request-trace errors |
| `ai-log-analyst-run-batch` | Bash script for cron | The analyst app user | Run the analyst for a list of workload configs in sequence |

The toolkit does not install the CloudWatch agent. It does not create IAM roles or AWS Key Management Service (AWS KMS) keys, and it does not call Amazon Bedrock itself. The SSM documents do not need the analyst, and the batch script works with any workload config. The SSM documents run on the SAP hosts in the SAP systems account. The batch runner runs on the analyst instance in the AIOps account.

## Architecture

The following figure shows the toolkit, the AWS services that it uses, and the flows between them.

Figure 1: SAP AI Log Analyst toolkit architecture

![Architecture diagram of the toolkit that configures the CloudWatch agent on SAP hosts for the SAP AI Log Analyst](architecture.png)

An operator deploys two CloudFormation stacks, which create the two SSM documents. The operator runs the documents with AWS Systems Manager Run Command. On each host, the CloudWatch agent then sends log lines to the `/sap/` log groups in CloudWatch Logs with the `PutLogEvents` API. On the SAP AI Log Analyst instance, cron runs the batch script. A workload config can be a local file or an `s3://` URI of an Amazon Simple Storage Service (Amazon S3) object. The figure does not show this config source. The analyst reads the log groups with CloudWatch Logs Insights and calls Amazon Bedrock with `InvokeModel`. The figure shows the SAP hosts on Linux, the Windows hosts and the analyst as Amazon EC2 instances. The figure shows one Region and three accounts. The SAP systems account holds the SAP hosts and the SSM documents. The Ingestion account holds the log groups. The AIOps account holds the analyst, which assumes a role in the Ingestion account. The optional parameter `LogsTargetRoleArn` supports the arrow between the SAP systems account and the Ingestion account. The figure labels this arrow `send logs`. See [Deliver logs to another account](#deliver-logs-to-another-account). You can also use one account for the SAP hosts and the log groups. This is the simple alternative. The toolkit creates no network resources, so the figure shows no VPC. The root folder of the toolkit has the editable source `architecture.drawio`, the SVG copy `architecture.svg` and the scene `architecture.tsx`.

The flow has the following steps:

1. **Deploy.** An operator deploys the two CloudFormation templates. Each template creates one SSM Command document.
2. **Configure a Linux host.** Run Command runs the Linux document as `root`. The script detects the SAP role of the host, writes a CloudWatch agent configuration and applies it with `fetch-config`.
3. **Configure a Windows host.** Run Command runs the Windows document as `SYSTEM`. The script installs up to two collector scripts as scheduled tasks and adds its agent configuration with `append-config`.
4. **Ship.** The CloudWatch agent sends log lines over HTTPS with the credentials of the Amazon Elastic Compute Cloud (Amazon EC2) instance profile. The agent sends the lines to `/sap/` log groups with a set retention. With the optional parameter `LogsTargetRoleArn`, the agent assumes a writer role in the Ingestion account and sends the lines there. Without it, the log groups are in the account of the host. See [Deliver logs to another account](#deliver-logs-to-another-account).
5. **Analyze.** Cron runs `ai-log-analyst-run-batch` on the analyst instance. The script runs the analyst once for each workload config in a list file.
6. **Report.** The analyst reads the log groups with CloudWatch Logs Insights and calls Amazon Bedrock. It writes a report for each workload config.

## Repository layout

The repository has the following structure:

```text
cloudwatch-agent/
  linux-sap/
    ai-log-analyst-cw-agent-ssm.yaml           CloudFormation template: SSM document for SAP on Linux
    planning-guide.md                          what to collect and why; sample configuration for manual setup
    README.md                                  component reference
  windows-print/
    ai-log-analyst-cw-agent-ssm-windows.yaml   CloudFormation template: SSM document for Windows (generated, deploy this)
    source/                                    commented source and the build (maintainers only)
    README.md                                  component reference and build process
scheduling/
  ai-log-analyst-run-batch                     runs many workload configs in sequence
  ai-log-analyst-batch.crontab.example         example schedule
  README.md                                    component reference
architecture.drawio                            architecture diagram, editable source
architecture.png                               architecture diagram, image
architecture.svg                               architecture diagram, SVG copy
architecture.tsx                               scene that draws the diagram (aws-archify)
```

## Prerequisites

Before you deploy, make sure that you have the following:

1. **A SAP systems account and an AWS Region** where the SAP hosts run. The toolkit sends the logs to the log groups of this account. To send the logs to a separate Ingestion account, set `LogsTargetRoleArn` as described in [Deliver logs to another account](#deliver-logs-to-another-account). You need permission to deploy CloudFormation stacks and to run SSM commands.
2. **Hosts managed by Systems Manager**, with SSM Agent running.
3. **The CloudWatch agent installed** on each host. Install it with the `AWS-ConfigureAWSPackage` SSM document and the package `AmazonCloudWatchAgent`. The Windows document stops with an error if the agent is missing.
4. **Instance profile permissions.** Attach the `CloudWatchAgentServerPolicy` AWS managed policy. It includes `logs:PutRetentionPolicy`, which the agent needs to set the retention of each log group. If you replace the managed policy with a policy of your own, include that action. Also check that no service control policy (SCP) or permissions boundary denies it. See [Production hardening](#production-hardening).
5. **On Linux hosts:** `python3`. The document uses it to validate the generated configuration before it applies it.
6. **On Windows hosts:** Windows PowerShell 5.1.
7. **For the batch runner:** an Amazon EC2 instance in the AIOps account, with the SAP AI Log Analyst installed, with its wrapper `/usr/local/bin/ai-log-analyst-run`. The script also needs `bash` and `flock` from the `util-linux` package.

### Supported versions

The toolkit applies to the following versions:

| Item | Version | Notes |
|---|---|---|
| SAP ABAP | SAP NetWeaver 7.50 or later, SAP S/4HANA | Standard paths `/usr/sap/<SID>/ASCS##`, `/ERS##` and `/D##` |
| SAP HANA | SAP HANA 2.0 | Tenant traces are read from `trace/DB_<HANASID>/`. This assumes that the tenant database has the same name as the system |
| Linux | Red Hat Enterprise Linux (RHEL) 8 and 9 file paths | The OS log paths are RHEL defaults. On other distributions, files such as `/var/log/secure` and `/var/log/dnf.log` do not exist, so their log groups are not created |
| Windows | Windows Server 2022 with Windows PowerShell 5.1 | The Windows document was built and tested on Windows Server 2022 |
| CloudWatch agent | 1.300051.0 or later recommended | Earlier versions can stop with a concurrent map write error. The Linux document restarts the agent when it stops |

## Deployment

Complete the following steps in order. The examples use the AWS Command Line Interface (AWS CLI) and the Region `us-east-1`.

### Step 1: Deploy the SSM documents

Deploy each template once for each account and Region. Run the following commands from the root folder of the toolkit:

```bash
aws cloudformation deploy --region us-east-1 \
  --template-file cloudwatch-agent/linux-sap/ai-log-analyst-cw-agent-ssm.yaml \
  --stack-name ai-log-analyst-cw-agent-ssm

aws cloudformation deploy --region us-east-1 \
  --template-file cloudwatch-agent/windows-print/ai-log-analyst-cw-agent-ssm-windows.yaml \
  --stack-name ai-log-analyst-cw-agent-ssm-windows
```

Do not deploy anything from `cloudwatch-agent/windows-print/source/`. The commented source is larger than the SSM document size limit.

### Step 2: Configure one Linux host

Run the Linux document on one test host and read the whole command output before you continue. The following command configures a host of the ABAP system `S4H` with the SAP HANA database `HDB`:

```bash
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig \
  --targets Key=InstanceIds,Values=<instance-id> \
  --parameters 'SAPSID=S4H,HANASID=HDB' \
  --comment "SAP AI Log Analyst agent configuration, first host"
```

Use the same `SAPSID` and `HANASID` on every host of the system. The document detects the role of each host. For other SAP workloads, set `WorkloadType`. The following commands show the three other workload types:

```bash
# SAP Cloud Connector, production. Run it on every Cloud Connector node.
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig \
  --targets Key=tag:Role,Values=sap-cloud-connector \
  --parameters 'WorkloadType=cloud-connector,WorkloadEnvironment=prd'

# SAP HANA Data Provisioning Agent installed with the SID DPA
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig \
  --targets Key=InstanceIds,Values=<instance-id> \
  --parameters 'WorkloadType=dp-agent,DPAgentSID=DPA'

# Redwood RunMyJobs: collect the shared application logs on this one node only
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig \
  --targets Key=InstanceIds,Values=<instance-id> \
  --parameters 'WorkloadType=job-scheduler,WorkloadEnvironment=prd,RMJCollectAppLogs=true'
```

To read the output of one invocation, run the following command:

```bash
aws ssm get-command-invocation --region us-east-1 \
  --command-id <command-id> --instance-id <instance-id> \
  --query 'StandardOutputContent' --output text
```

### Step 3: Configure one Windows host

Run the Windows document on one test host. Its output is long on purpose. It lists the state of the host before the run, every change, and how to reverse each change. The following commands configure a print server and a WWI host:

```bash
# A Windows print server
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig-Windows \
  --targets Key=InstanceIds,Values=<instance-id> \
  --parameters 'WorkloadType=print,WorkloadEnvironment=prd'

# A WWI host with WWI installed on drive D
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig-Windows \
  --targets Key=InstanceIds,Values=<instance-id> \
  --parameters 'WorkloadType=wwi,WorkloadEnvironment=dev,WWIBaseDir=D:\WWI'
```

### Step 4: Roll out to the remaining hosts

After the test host is correct, run the document on the other hosts. Pin the document version, and limit concurrency and errors. Each stack update creates a new document version and makes it the default. Read the number of the default version, which the test host ran, and pass that number. A later stack update then does not change what the rollout runs. If the stack changed after the test, test again first. The following commands target the hosts tagged `SAPSystem=S4H`:

```bash
DOC_VERSION=$(aws ssm describe-document --region us-east-1 \
  --name AILogAnalyst-DeployCWAgentConfig \
  --query Document.DefaultVersion --output text)

aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig \
  --document-version "$DOC_VERSION" \
  --targets Key=tag:SAPSystem,Values=S4H \
  --max-concurrency 10% --max-errors 1 \
  --parameters 'SAPSID=S4H,HANASID=HDB'
```

### Step 5: Install the batch runner

On the SAP AI Log Analyst instance, run the following command as a user with sudo:

```bash
sudo install -m 0755 scheduling/ai-log-analyst-run-batch /usr/local/bin/ai-log-analyst-run-batch
```

If you copy the file from Windows, remove the carriage returns first with `sed -i 's/\r$//' ai-log-analyst-run-batch`.

### Step 6: Create the workload configs and the schedule

Create one workload config for each system and report type, and one list file for each batch. Then add one cron line for each list file. See [Choose the systems in a run](#choose-the-systems-in-a-run) and [Schedule with cron](#schedule-with-cron).

## Parameters

This section lists the parameters of the two SSM documents and the options of the batch runner.

### Linux document parameters

The Linux document has the following parameters:

| Parameter | Default | Allowed values | Description |
|---|---|---|---|
| `SAPSID` | `NON` | One upper-case letter and two upper-case letters or digits | ABAP SID. Required for `WorkloadType=sap-abap` |
| `HANASID` | `NONE` | `NONE`, or a SID in the same format | SAP HANA SID, or `NONE` if the system has no SAP HANA |
| `HANAInstanceNumber` | `00` | Two digits | Used only when no `/usr/sap/<HANASID>/HDB##` directory is found |
| `ASCSInstanceNumber` | `10` | Two digits | Used only when no `/usr/sap/<SID>/ASCS##` directory is found |
| `ERSInstanceNumber` | `12` | Two digits | Used only when no `/usr/sap/<SID>/ERS##` directory is found |
| `AppServerInstance` | `AUTO` | `AUTO` or two digits | Application server instance number. `AUTO` uses the first `/usr/sap/<SID>/D##` directory |
| `BackupExistingConfig` | `true` | `true`, `false` | Copy the current agent configuration before the document replaces it |
| `WorkloadType` | `sap-abap` | `sap-abap`, `cloud-connector`, `dp-agent`, `job-scheduler` | Selects role detection (`sap-abap`) or a fixed log list for the other workloads |
| `WorkloadEnvironment` | `prd` | `sbx`, `dev`, `pp`, `prd` | The `<env>` path token for `cloud-connector` and `job-scheduler` |
| `DPAgentSID` | `NONE` | `NONE`, or one upper-case letter and two to four upper-case letters or digits | SID of the Data Provisioning Agent installation. Required for `dp-agent` |
| `RMJCollectAppLogs` | `false` | `true`, `false` | For `job-scheduler` only. Set `true` on the one node that collects the shared application logs |
| `LogsTargetRoleArn` | Empty | Empty, or the ARN of an IAM role | ARN of the writer role in the Ingestion account. When set, the agent sends the logs to that account. Pass the same value on every run, because each run replaces the agent configuration. See [Deliver logs to another account](#deliver-logs-to-another-account) |

The document detects the SAP HANA, ASCS and ERS instance numbers from the first matching directory on the host. When a directory matches, the detected number replaces the parameter value. Set `AppServerInstance` when a host runs more than one application server instance.

### Windows document parameters

The Windows document has the following parameters:

| Parameter | Default | Description |
|---|---|---|
| `WorkloadType` | `wwi` | `wwi` for a WWI host: WWI files, event channels and printer status. `print` for a print server: event channels, printer status and optional Print Queue metrics |
| `WorkloadEnvironment` | `prd` | `sbx`, `dev`, `pp` or `prd`. The `<env>` token in the log group path |
| `ApplyMode` | `append` | `append` adds the configuration beside existing ones. `replace` supersedes every configuration on the host. Use `replace` only on a host that has no other configuration that you need |
| `WWIBaseDir` | `E:\WWI` | WWI installation root, the folder that holds `dev_rfc.log` and `TEMP`. Set it to that root and no other folder: the collectors run as `SYSTEM` and ship lines from files with these names under whatever folder you give. For `wwi` only |
| `SpoolErrorCollection` | `harvester` | `harvester`, `none` or `glob`. `glob` is a plain wildcard for tests only, because the agent reads only the newest matching file. For `wwi` only |
| `SpoolHarvestIntervalMinutes` | `5` | `1`, `5`, `10` or `15`. This sets the delay. It does not change coverage |
| `SpoolLineFilter` | `errors` | `errors` ships the trace lines that are not informational. `all` ships every line of a trace that has such a line. Use `all` only for a time-limited investigation |
| `DeployPrinterStatusCollector` | `true` | Install the printer-status collector |
| `PrinterStatusIntervalMinutes` | `15` | `5`, `10`, `15`, `30` or `60` |
| `ExcludedPrinterNames` | The three Microsoft virtual printers | Comma-separated printer names to skip. Names are exact, whole-name and case-insensitive, with no wildcards. A name that contains a comma or an apostrophe cannot be listed |
| `EnablePrintServiceChannels` | `true` | Collect the `Microsoft-Windows-PrintService` Operational and Admin channels, and enable them if they are disabled. This is the only Windows setting that the document changes |
| `CollectSystemEventLog` | `true` | Also collect the System channel |
| `EventLevels` | `ERROR,CRITICAL,WARNING` | `ERROR,CRITICAL`, `ERROR,CRITICAL,WARNING` or `ERROR,CRITICAL,WARNING,INFORMATION`. Informational events are most of the volume and the cost |
| `CollectMetrics` | `false` | Add a metrics section: CPU, memory, disk, paging and network, plus Print Queue totals for `print`. The analyst does not use metrics |
| `BackupExistingConfig` | `true` | Copy every existing agent configuration file first |
| `CollectAgentLog` | `false` | Ship the log of the agent itself. See [Key design decisions](#key-design-decisions) before you set `true` |
| `LogsTargetRoleArn` | Empty | ARN of the writer role in the Ingestion account. When set, the agent sends the logs to that account. The setting applies to every log that the agent sends from the host. See [Deliver logs to another account](#deliver-logs-to-another-account) |

The default for `ExcludedPrinterNames` is `Microsoft Print to PDF,Microsoft XPS Document Writer,OneNote (Desktop)`. To exclude one more queue, append its name, as in the following example:

```bash
--parameters 'WorkloadType=print,ExcludedPrinterNames=Microsoft Print to PDF,Microsoft XPS Document Writer,OneNote (Desktop),Test Queue 01'
```

### Batch runner options

The batch runner has the following options and environment variables:

| Option or variable | Default | Description |
|---|---|---|
| `--days N` | None | Analyze the last `N` whole UTC days, from 1 to 30, that end yesterday. Applies to every config |
| `--list FILE` | None | Read config paths from `FILE`. You can combine it with paths on the command line |
| `AILOG_LOCK_WAIT` | `0` | Seconds to wait for the lock. `0` exits at once if another batch runs |
| `AILOG_LOCK_FILE` | `/opt/ai-log-analyst/run/ai-log-analyst-batch.lock` | Lock file. Every batch uses the same file unless you change it |
| `AILOG_RUNNER` | `/usr/local/bin/ai-log-analyst-run` | Wrapper that the script calls for each config |
| `DRY_RUN=1` | Not set | Print each command and run nothing. No lock is taken |

Without `--days`, each config uses its own `number_of_days_to_look_back`. For an exact window, such as an incident, use `ai-log-analyst-run` with `--starttime` and `--endtime`. The batch script refuses those two options.

The batch runner returns the following exit codes:

| Exit code | Meaning |
|---|---|
| `0` | Every config exited 0 |
| `1` | At least one config failed, or the batch did not start: a config or the wrapper is missing, or another batch holds the lock |
| `2` | The arguments are not valid, or the list file does not exist |

## Configure

This section describes the log groups that the documents create and how to scope the analyst runs.

### Log group layout

Both documents name log groups by system and layer, in one of the following two forms:

```text
/sap/<sid>/<layer>/<log-name>            for example /sap/s4h/basis/work-process-trace
/sap/<component>/<env>/<layer>/<log>     for example /sap/print/prd/app/printer-status
```

The layers are `os`, `basis`, `app`, `hana`, `ha` or `cluster`, `aws`, and `dpagent`. An analyst workload config selects a whole system, or one layer, with wildcards. The following example selects an ABAP system and its database:

```yaml
cloudwatch_log_groups_to_process:
  - cloudwatch_log_group: "/sap/s4h/*"
  - cloudwatch_log_group: "/sap/hdb/*"
```

A selection of `/sap/s4h/os/*` and `/sap/s4h/ha/*` only gives an OS and cluster report. For Windows print servers, select `/sap/print/prd/*`.

### Log groups of the Linux document

In the group names, `<sid>` is the lower-case SID. On a host that runs only SAP HANA, the OS logs go under the SAP HANA SID. On every other host, they go under the ABAP SID. The document collects the following log groups for each part of the system:

| Part of the system | Log groups |
|---|---|
| Every host | `os/messages`, `os/audit`, `os/secure`, `os/cron`, `os/package-history` from `dnf.log`, `os/kdump`, `aws/cloudwatch-agent` |
| ABAP Central Services (ASCS) | `basis/message-server`, `basis/enqueue-server`, `basis/sapstart-log`, `basis/sapstartsrv-log` |
| Enqueue Replication Server (ERS) | `basis/enqueue-replicator`, `basis/sapstart-log`, `basis/sapstartsrv-log` |
| Application server (`D##`) | `basis/work-process-trace`, `basis/dispatcher`, `basis/icm-trace`, `basis/gateway-log`, `basis/rfc-log`, `basis/sapstart-log`, `basis/sapstartsrv-log`, `app/security-audit-sm20` |
| SAP HANA | `hana/` traces of the name server, index server, compile server and daemon; the alert traces of every service; `alert-trace`; `backup-log` and `backint-log` for SYSTEMDB and the tenant; `audit-log`; `aws/backint-agent` |
| Pacemaker cluster | `ha/pacemaker`, `ha/corosync` |

The document detects one role for each host and collects the parts of that role. It checks the roles in the following order and uses the first one that matches:

| Role | Detected when | Parts collected |
|---|---|---|
| `single-host` | ASCS, an application server and SAP HANA are on the host | ASCS, application server, SAP HANA |
| `hana-cluster` | SAP HANA is present and Pacemaker runs | SAP HANA, cluster |
| `ascs-ers-cluster` | An ASCS directory is present and Pacemaker runs | ASCS, ERS, cluster |
| `app-server` | An application server directory is present | Application server |
| `hana-standalone` | SAP HANA is present and no cluster runs | SAP HANA |
| `os-only` | None of these conditions match | OS only |

An ASCS host without Pacemaker and without an application server gets the `os-only` role. If SAP HANA runs on more than one host directory under `HDB##`, the document collects the traces of each directory.

The other three SAP workloads use `WorkloadType` and skip role detection. They collect the following log groups:

| `WorkloadType` | Log groups | Notes |
|---|---|---|
| `cloud-connector` | `/sap/scc/<env>/os/*`, `app/core-trace`, `app/audit`, `app/http-access` | Run it on every SAP Cloud Connector node. The document never collects `tunnel_traffic_*.trc`, because it can grow by many GB a day |
| `dp-agent` | `/sap/<dp-sid>/os/*`, `dpagent/framework-trace`, `dpagent/framework-alert`, `dpagent/framework-ext`, `dpagent/service-daemon` | Reads `/usr/sap/<DPAgentSID>/dataprovagent/log/` |
| `job-scheduler` | `/sap/rmj/<env>/os/*`, `cluster/pacemaker`, `cluster/corosync`, `cluster/pcsd`. With `RMJCollectAppLogs=true`, also `app/scheduler`, `app/tomcat`, `app/norowsupdated`, `app/db-init` | Redwood RunMyJobs. The application logs are on shared storage, so collect them on one node only. Their stream name is `rmj-app` |

The RunMyJobs application log path in the template is `/RMJ/j2ee/cluster/server1/logs`. This is an example path. Edit it in the template to match your installation.

Some groups keep their data for 365 days. These are `os/audit`, `os/secure`, `os/kdump`, `app/security-audit-sm20`, the SAP HANA backup, Backint and audit logs, and the SAP Cloud Connector audit log. All other groups keep their data for 90 days.

### Log groups of the Windows document

In the group names, `<ns>` is `wwi` for `WorkloadType=wwi` and `print` for `WorkloadType=print`. Every group is under `/sap/<ns>/<env>/` and keeps its data for 90 days. The document collects the following log groups:

| Log group | Source | Collected when |
|---|---|---|
| `os/windows-application` | Application event channel | Always |
| `os/windows-system` | System event channel | `CollectSystemEventLog=true` |
| `app/printservice-operational`, `app/printservice-admin` | `Microsoft-Windows-PrintService` channels | `EnablePrintServiceChannels=true` and the channel is enabled |
| `app/printer-status` | Printer-status collector | `DeployPrinterStatusCollector=true` |
| `app/rfc-trace` | `<WWIBaseDir>\dev_rfc.log` | `wwi` only |
| `app/spool-errors` | Request-trace harvester | `wwi` only, with `SpoolErrorCollection=harvester` |
| `aws/ailoganalyst-collector` | Diagnostic log of the collectors | One or both collectors are deployed |
| `aws/cloudwatch-agent` | Log of the agent itself | `CollectAgentLog=true` |

Event channels are collected at the levels in `EventLevels`. The two collectors work as follows:

- **Printer status.** The collector samples every queue every `PrinterStatusIntervalMinutes`. It writes one line for each printer with its status, job count, error jobs and the age of the oldest job. It adds an `ALERT` line for each printer that is not in the `Normal` state, and one summary line. It skips the excluded virtual printers and printers redirected into Remote Desktop sessions.
- **WWI request traces.** WWI writes one trace file for each request under `<WWIBaseDir>\TEMP\` and never deletes them. The harvester runs every `SpoolHarvestIntervalMinutes`. It ships the error and warning lines of new traces, with the SID, client and request number, into one file that the agent reads. Its first run ships nothing and records the existing traces as already seen. After that, each run picks up every trace written since the last successful run.

### Choose the systems in a run

The batch script holds no list of SAP systems. You set the scope in the following two places:

| Scope | Where | Example |
|---|---|---|
| Which systems a batch covers | The list file, or the paths on the command line. Use one workload config for each system | `sap-full.list` names `prd-s4h.yaml` and `prd-bw.yaml` |
| Which logs of each system the analyst reads | `cloudwatch_log_groups_to_process` in each workload config | `/sap/s4h/*` and `/sap/hs4/*` |

To add a system to a scheduled run, create its workload config and add one line to the list file. The cron line does not change. The following example covers three production systems and two report types.

First, create one workload config for each system and report type. Start from the minimal sample workload config in the [`aws-sap-ai-log-analyst`](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst) folder of the Guidance repository. Keep it in the same folder as `ai-log-analyst-customer-defaults.yaml`. The following settings change for each system:

```yaml
# /opt/ai-log-analyst/config/prd-s4h.yaml: full SAP scope for S4H and its database HS4
cloudwatch_log_groups_to_process:
  - cloudwatch_log_group: "/sap/s4h/*"
  - cloudwatch_log_group: "/sap/hs4/*"
output_locations: "/opt/ai-log-analyst/output/prd-s4h/"
send_email_to: "sap-basis-team@example.internal"
```

The OS and cluster config of the same system selects only two layers, as follows:

```yaml
# /opt/ai-log-analyst/config/prd-s4h-os.yaml: OS and cluster scope only
cloudwatch_log_groups_to_process:
  - cloudwatch_log_group: "/sap/s4h/os/*"
  - cloudwatch_log_group: "/sap/s4h/ha/*"
  - cloudwatch_log_group: "/sap/hs4/os/*"
  - cloudwatch_log_group: "/sap/hs4/ha/*"
output_locations: "/opt/ai-log-analyst/output/prd-s4h-os/"
send_email_to: "infrastructure-team@example.internal"
```

Next, create one list file for each batch. The script ignores blank lines and lines that start with `#`. A line can also be an `s3://` URI. The following two list files cover the same systems:

```text
# /opt/ai-log-analyst/config/sap-full.list: full SAP report, one config for each system
/opt/ai-log-analyst/config/prd-s4h.yaml
/opt/ai-log-analyst/config/prd-bw.yaml
/opt/ai-log-analyst/config/prd-grc.yaml
```

```text
# /opt/ai-log-analyst/config/os-cluster.list: OS and cluster report for the same systems
/opt/ai-log-analyst/config/prd-s4h-os.yaml
/opt/ai-log-analyst/config/prd-bw-os.yaml
/opt/ai-log-analyst/config/prd-grc-os.yaml
```

To take a system out of a batch without deleting its config, comment out its line. The configs run in the order of the list.

### Schedule with cron

The file `scheduling/ai-log-analyst-batch.crontab.example` shows two batches over the same systems. One is a full SAP report for the SAP Basis team. The other is an OS and cluster report for the infrastructure team. Add its lines to the crontab of the app user with `sudo crontab -u ai-log-analyst -e`:

```text
# Monday 01:00: the last 3 days (Friday to Sunday)
0 1 * * 1   /usr/local/bin/ai-log-analyst-run-batch --days 3 --list /opt/ai-log-analyst/config/sap-full.list >/dev/null 2>&1
0 9 * * 1   AILOG_LOCK_WAIT=5400 /usr/local/bin/ai-log-analyst-run-batch --days 3 --list /opt/ai-log-analyst/config/os-cluster.list >/dev/null 2>&1

# Tuesday to Friday 01:00: yesterday only
0 1 * * 2-5 /usr/local/bin/ai-log-analyst-run-batch --days 1 --list /opt/ai-log-analyst/config/sap-full.list >/dev/null 2>&1
0 9 * * 2-5 AILOG_LOCK_WAIT=5400 /usr/local/bin/ai-log-analyst-run-batch --days 1 --list /opt/ai-log-analyst/config/os-cluster.list >/dev/null 2>&1
```

The command `sudo crontab -u ai-log-analyst <file>` replaces the whole crontab of the user. The cron times use the host clock, and the analysis window is always UTC. Do not use sudo in the cron line. Follow these rules when you choose the times:

- **Measure before you schedule.** A run takes from a few minutes to over an hour for each system. Run the batch once by hand and time it.
- **Leave a gap between batches.** A second batch that starts during the first one waits up to `AILOG_LOCK_WAIT` seconds. Then it exits and runs nothing.
- **Measure again when you add systems.** Each new config makes the batch longer.

## Verify

Complete the following checks after the first run on each host type.

1. **Read the command output.** On Linux, it shows the detected role, every instance found and the log group prefix. On Windows, it ends with a summary of every log group configured.
2. **Check the agent on a Linux host.** Run the following commands. The agent log must have no `E!` or `AccessDenied` lines:

   ```bash
   sudo /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a status
   sudo tail -50 /opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log | grep -E 'E!|AccessDenied'
   systemctl show amazon-cloudwatch-agent -p Restart -p RestartUSec
   ```

3. **Check the agent and collectors on a Windows host.** Run the following commands in an elevated Windows PowerShell session. Each task must show `LastTaskResult` 0:

   ```powershell
   & "C:\Program Files\Amazon\AmazonCloudWatchAgent\amazon-cloudwatch-agent-ctl.ps1" -a status
   Get-ScheduledTask -TaskPath '\AILogAnalyst\' | Get-ScheduledTaskInfo
   Get-Content C:\ProgramData\AILogAnalyst\printer-status.log -Tail 5
   Get-Content C:\ProgramData\AILogAnalyst\collector.log -Tail 5
   ```

4. **Check the log groups.** Run the following command from any workstation with read access. Each group must show the expected retention. If you set `LogsTargetRoleArn`, use credentials of the Ingestion account:

   ```bash
   aws logs describe-log-groups --region us-east-1 \
     --log-group-name-prefix /sap/s4h/ \
     --query 'logGroups[].[logGroupName,retentionInDays,kmsKeyId]' --output table
   ```

5. **Dry-run the batch.** The following command prints one command for each config and runs nothing:

   ```bash
   DRY_RUN=1 /usr/local/bin/ai-log-analyst-run-batch --days 3 --list /opt/ai-log-analyst/config/sap-full.list
   ```

The agent creates a log group when it sends the first line of its file. A missing group can mean that the file does not exist yet or has no new lines. Alert traces, `kdump` and the enqueue logs can stay quiet for days.

## Operate

Use the following practices to keep the toolkit current:

- **Run the Linux document again after a change.** Examples are a new application server, a cluster change, or a move to another host or Region. The configuration reflects the host at the time of the run.
- **Run the Windows document again at any time.** It replaces its own configuration and tasks by name. The harvester continues from its saved state.
- **Keep the CloudWatch agent current.** Run `AWS-ConfigureAWSPackage` on a schedule.
- **Give each workload config its own `output_locations`.** Report file names carry a timestamp and no workload name, so a separate folder keeps the reports apart.
- **Test new workload configs with email off.** Set `send_email_enabled: "N"` in a copy of the config, and run it alone before you add it to a list.
- **Change the Windows document only in `source/`.** Then rebuild the deployable template. See the [Windows component reference](cloudwatch-agent/windows-print/README.md).

## Troubleshoot

The following sections describe common problems and how to fix them.

### A log group does not appear

**Symptom:** An expected log group does not exist.

**Cause:** The file does not exist yet, has no new lines, or is at a path that differs from the standard SAP path.

**Fix:** Check the file on the host. For a path that is not standard, edit the template, or use the sample configuration in the [planning guide](cloudwatch-agent/linux-sap/planning-guide.md).

**Verification:** The group appears after the file gets its next line.

### The agent cannot set the retention

**Symptom:** The agent log shows `AccessDenied` for `PutRetentionPolicy`.

**Cause:** The instance profile does not allow `logs:PutRetentionPolicy`. `CloudWatchAgentServerPolicy` includes the action. The error occurs when a custom or scoped policy replaces the managed policy without the action. It also occurs when an SCP or a permissions boundary denies the action.

**Fix:** Allow `logs:PutRetentionPolicy` for `arn:aws:logs:us-east-1:555566667777:log-group:/sap/*` in the policy of the instance profile, or remove the deny from the SCP or permissions boundary. If you set `LogsTargetRoleArn`, add the action to the writer role in the Ingestion account.

**Verification:** The `describe-log-groups` command in [Verify](#verify) shows a `retentionInDays` value for each group.

### Logs do not arrive in the Ingestion account

**Symptom:** The `/sap/` log groups do not exist in the Ingestion account. The agent log shows `AccessDenied` or an `AssumeRole` error.

**Cause:** The trust policy of the writer role does not name the instance role of the host. Or the instance role has no `sts:AssumeRole` permission on the writer role. Or the writer role lacks a log action.

**Fix:** Compare the trust policy and the permissions with the examples in [Deliver logs to another account](#deliver-logs-to-another-account). Run the document again with the same `LogsTargetRoleArn` value.

**Verification:** The `describe-log-groups` command in the Ingestion account lists the `/sap/` log groups.

### A cluster node stops shipping logs after an ASCS or ERS move

**Symptom:** A Pacemaker node sends no more logs after ASCS or ERS moves to another node.

**Cause:** The cluster unmounts the file system that the agent reads and stops the agent.

**Fix:** The Linux document installs `restart.conf` with `Restart=always` and `RestartSec=30`. If the drop-in is missing, run the document again.

**Verification:** `systemctl show amazon-cloudwatch-agent -p Restart` returns `Restart=always`.

### The agent configuration of another team stops working

**Symptom:** The logs or metrics of another team stop after the Linux document runs.

**Cause:** The Linux document applies its configuration with `fetch-config`, which supersedes every other configuration.

**Fix:** Restore the backup as described in [Roll back](#roll-back). Merge the other settings into the template and run the document again.

**Verification:** The log groups of both teams receive new events.

### Wildcard log groups are incomplete

**Symptom:** The `dev_w*`, `gw_log*`, `dev_rfc*` or `audit_*` groups do not contain every process.

**Cause:** For a wildcard `file_path`, the agent sends only the most recently modified file.

**Fix:** Add one entry for each file that you need. See the [planning guide](cloudwatch-agent/linux-sap/planning-guide.md#one-file-per-entry).

**Verification:** Each work process appears in the group.

### The batch exits at once

**Symptom:** The batch exits with code 1 and the message `another batch holds`.

**Cause:** A previous batch still runs.

**Fix:** Set `AILOG_LOCK_WAIT`, or move the schedule.

**Verification:** The second batch prints `waiting up to` and then runs.

### Old Windows agent errors appear as new

**Symptom:** The `aws/cloudwatch-agent` group of a Windows host gets a burst of old errors.

**Cause:** With `CollectAgentLog=true`, the agent reads its whole log on the first run and stamps each line with the time of ingestion.

**Fix:** Keep `CollectAgentLog=false` unless you need that log.

**Verification:** The group gets no new burst.

## Key design decisions

The toolkit makes the following design decisions:

- **The Linux document replaces the agent configuration.** It applies its configuration with `fetch-config`, which supersedes every other configuration of the agent. If another team configures the agent on these hosts, merge their settings into the template first.
- **Cross-account delivery is optional.** `LogsTargetRoleArn` is empty by default, and the documents then write the same configuration as before. When it is set, the documents write the role in the `logs` section only, so the `CWAgent` metrics stay in the account of the host.
- **The Windows document adds its configuration.** In `append` mode, it adds its file beside existing configurations with `append-config`. It edits or deletes no other configuration. The one exception is leftover `*.tmp` files in the `Configs` folder of the agent. A failed earlier apply leaves them, and the document uses their presence to detect a failed apply.
- **Timestamps come from the log line.** The Linux document parses syslog-style and cluster logs with the host time zone, which it detects on each host. A backlog that the agent replays after an outage keeps its real times.
- **The Linux agent restarts whenever it stops.** A cluster move of ASCS or ERS unmounts the file systems that the agent reads. This stops the agent. A systemd drop-in, `restart.conf`, sets `Restart=always` with a 30-second delay. It is installed on every host and has no effect where there is no cluster.
- **One file for each wildcard entry.** The agent sends only the most recently modified file that a wildcard matches. SAP writes some logs as one file for each process, such as `dev_w0` and `dev_w1`. The SAP HANA trace patterns include the port and rotation number, so they do not match other traces.
- **The Linux document always includes metrics.** It sends CPU, memory, swap and disk metrics to the `CWAgent` namespace. The analyst reads only logs, so you can remove the `metrics` block from the template. On Windows, metrics are off by default.
- **The Windows agent log is off by default.** On its first read, the agent sends every old line of its own log. It stamps each line with the current time. Months-old errors then look new.
- **The Windows deployable template is generated.** SSM limits the content of a document to 64 KB, and the commented source is about 117 KB. A build strips comments from the embedded PowerShell and proves that the result is token-for-token equivalent.
- **The harvester starts with a baseline.** Its first run ships nothing, so months of WWI trace history do not appear as new.
- **The batch reads the clock once.** With `--days`, a batch that runs past midnight UTC analyzes the same days for every config.

## Deliver logs to another account

The CloudWatch agent can send logs to Amazon CloudWatch Logs in another account. The optional parameter `LogsTargetRoleArn` of both documents turns this on. The architecture figure shows this layout. The SAP hosts are in a SAP systems account, and the log groups are in an Ingestion account.

The parameter has the following effect:

- **Empty (default).** The documents write the same agent configuration as before. The agent sends the logs to the account and Region of the host.
- **A role ARN.** The documents write `credentials` with `role_arn` in the `logs` section of the agent configuration. The agent assumes the role and sends the logs to the account that owns the role. The documents write no `credentials` entry in the `agent` or `metrics` section, so the `CWAgent` metrics stay in the account of the host.

The setting follows the AWS documentation of the CloudWatch agent. See [Manually create or edit the CloudWatch agent configuration file](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-Configuration-File-Details.html) and [Sending metrics, logs, and traces to a different account](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-common-scenarios.html#CloudWatch-Agent-send-to-different-AWS-account). The role applies to every log that the agent sends from the host. The toolkit creates no IAM roles, so you create the roles in the following order. The instance role of the SAP hosts must exist before you start:

1. In the Ingestion account, create the writer role with the trust policy and the permissions policy in this section. The writer role allows `logs:CreateLogGroup`, so the agent creates the log groups and sets their retention. You do not create them.
2. In the SAP systems account, add the `sts:AssumeRole` policy in this section to the instance role of the SAP hosts.
3. Deploy the two stacks again, so that the documents have the parameter. See [Step 1](#step-1-deploy-the-ssm-documents).
4. Run the document on one test host with `LogsTargetRoleArn` set. Use Run Command, or create a State Manager association with the same parameters.
5. Check the result as described later in this section. Then roll out as in [Step 4](#step-4-roll-out-to-the-remaining-hosts).

The writer role in the Ingestion account has the following trust policy. It names the instance role of the SAP hosts in the SAP systems account:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "AWS": "arn:aws:iam::555566667777:role/sap-host-instance-role"
      },
      "Action": "sts:AssumeRole"
    }
  ]
}
```

The writer role has the following permissions policy. It limits the log actions to the `/sap/*` log groups of the Ingestion account. Replace the Region and the account ID:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SapLogGroups",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "logs:DescribeLogStreams",
        "logs:PutRetentionPolicy"
      ],
      "Resource": [
        "arn:aws:logs:us-east-1:444455556666:log-group:/sap/*",
        "arn:aws:logs:us-east-1:444455556666:log-group:/sap/*:log-stream:*"
      ]
    },
    {
      "Sid": "NoResourceLevelSupport",
      "Effect": "Allow",
      "Action": "logs:DescribeLogGroups",
      "Resource": "*"
    }
  ]
}
```

The AWS documentation names `CloudWatchAgentServerPolicy` for the roles of both accounts. The preceding policy gives the writer role the same log access on `/sap/*` only. Test it on one host of each role before you roll out.

The instance role of the SAP hosts needs the following policy in addition to its own policies. Keep `CloudWatchAgentServerPolicy` or your scoped policy on the instance role:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "sts:AssumeRole",
      "Resource": "arn:aws:iam::444455556666:role/sap-logs-writer"
    }
  ]
}
```

The following command runs the Linux document with the parameter. The Windows document takes the same parameter:

```bash
aws ssm send-command --region us-east-1 \
  --document-name AILogAnalyst-DeployCWAgentConfig \
  --document-version "$DOC_VERSION" \
  --instance-ids i-0123456789abcdef0 \
  --parameters 'SAPSID=S4H,HANASID=HDB,LogsTargetRoleArn=arn:aws:iam::444455556666:role/sap-logs-writer'
```

Check the delivery with the following commands. Run the first command with credentials of the Ingestion account. It must list the `/sap/` log groups with their retention. Run the second command with credentials of the SAP systems account. It must list no `/sap/` log group that has new lines:

```bash
# Credentials of the Ingestion account
aws logs describe-log-groups --region us-east-1 \
  --log-group-name-prefix /sap/ \
  --query 'logGroups[].[logGroupName,retentionInDays]' --output table

# Credentials of the SAP systems account
aws logs describe-log-groups --region us-east-1 \
  --log-group-name-prefix /sap/ \
  --query 'logGroups[].logGroupName' --output table
```

Log groups that the agent created in the SAP systems account earlier stay there. The agent sends no new lines to them.

The analyst reads the log groups in the Ingestion account. Its instance role in the AIOps account assumes a reader role in the Ingestion account. The reader role allows Amazon CloudWatch Logs Insights queries on the `/sap/*` log groups. Deploy the analyst stack first, because the reader role trusts the instance role of the analyst. Then create the reader role and set `CrossAccountRoleArns` in the analyst stack, as described in [Cross-account log groups](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst#cross-account-log-groups).

To return to one account, run the document again with `LogsTargetRoleArn` empty. The agent then sends new lines to the account of the host. The log groups in the Ingestion account keep their data until the retention ends.

The log group names hold no account ID. Two SAP systems accounts with the same SID write to the same log groups in the Ingestion account. Use one SID in one Ingestion account. You can also use one account for the SAP hosts and the log groups, and leave the parameter empty. This is the simple alternative.

The delivery is not tested on a host yet. The documents and the generated configuration are checked offline only. The following items are open:

- **Retention and log group listing.** The agent sets the retention and lists log groups. These calls are expected to use the assumed role. Confirm this on a test host.
- **Windows `append` mode.** The document writes `credentials` in the `logs` section of its own configuration file. The AWS documentation does not state whether the agent keeps this entry when it merges the file with another configuration. Test `append` mode on a host that has a second configuration. Use `replace` mode on a host that has no other configuration.
- **Windows document size.** The content of the generated Windows document is 63,409 bytes. The SSM limit is 65,536 bytes. Deploy the stack once to confirm that SSM accepts the document.

## Security

The toolkit runs privileged code on SAP and Windows hosts and ships security-relevant logs. Under the AWS shared responsibility model, you own the decisions in the following table:

| Area | What the toolkit does | What you must do |
|---|---|---|
| Input validation | Every SSM parameter is limited by `allowedValues` or `allowedPattern`. Windows patterns exclude quotes, backticks and `$` | Do not grant `ssm:SendCommand` on `AWS-RunShellScript` to principals who only run these documents |
| Privileged code on hosts | The Linux script and the agent run as `root`. The Windows script and the collectors run as `SYSTEM` | Limit who can sign in to the hosts, and who can run and change the documents |
| Windows collector folder | The document sets the owner of `C:\ProgramData\AILogAnalyst` to `Administrators` with a protected ACL for `SYSTEM` and `Administrators` only. It stops, before it changes any ACL, if the folder or anything under it is a junction or symbolic link, and it passes `/L` to every `icacls` call. It also stops if it cannot verify the ACL | Do not grant other principals write access to the folder |
| IAM | Creates no IAM roles or policies | Scope log write permissions and `logs:PutRetentionPolicy` to `/sap/*`. Limit read access on `/sap/*` to the analyst role and named operators. For delivery to another account, limit the trust policy of the writer role to the instance role of the SAP hosts |
| Data in logs | Ships `os/secure`, `os/audit`, the SAP Security Audit Log, the SAP HANA audit log, and the SAP Cloud Connector audit and access logs. Never ships SAP Cloud Connector `tunnel_traffic` traces. Windows informational events are off by default | Classify each log group. Associate a customer managed AWS KMS key with the security and audit groups. Decide whether you can send these logs to Amazon Bedrock |
| Network | Opens no listener. The StatsD and collectd inputs of the agent are not enabled | No action |
| AI input | Collectors write lines in a fixed format | Treat log text as untrusted input to the analyst. Anything that writes a log line can influence the prompt, so use the prompt-injection controls of the analyst |
| Change control | Prints every change and its reversal. The Windows deployable records the SHA-256 hash of its source. Each stack update creates a new document version (`UpdateMethod: NewVersion`) | Pass a numeric `--document-version` when you run the documents, as in [Step 4](#step-4-roll-out-to-the-remaining-hosts) |
| Batch configs | Checks every config before the first run starts | Keep `/opt/ai-log-analyst/config` owned by root, with mode 0755 for the folder and 0644 for the files. Block public access on any Amazon Simple Storage Service (Amazon S3) config bucket |

`CloudWatchAgentServerPolicy` allows its log actions, including `logs:PutRetentionPolicy`, on every log group in the account. A statement scoped to `/sap/*` beside the managed policy therefore restricts nothing. To limit the agent to the `/sap/` log groups, replace the managed policy with a policy of your own, such as the following example. Replace the Region and account ID:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SapLogGroups",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "logs:DescribeLogStreams",
        "logs:PutRetentionPolicy"
      ],
      "Resource": [
        "arn:aws:logs:us-east-1:555566667777:log-group:/sap/*",
        "arn:aws:logs:us-east-1:555566667777:log-group:/sap/*:log-stream:*"
      ]
    },
    {
      "Sid": "NoResourceLevelSupport",
      "Effect": "Allow",
      "Action": [
        "logs:DescribeLogGroups",
        "ec2:DescribeTags",
        "ec2:DescribeVolumes"
      ],
      "Resource": "*"
    },
    {
      "Sid": "AgentMetrics",
      "Effect": "Allow",
      "Action": "cloudwatch:PutMetricData",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "cloudwatch:namespace": "CWAgent"
        }
      }
    }
  ]
}
```

The policy differs from `CloudWatchAgentServerPolicy` in the following ways:

- The log actions apply to the `/sap/*` log groups and their streams only.
- `cloudwatch:PutMetricData` is limited to the `CWAgent` namespace. Both documents use that namespace for agent metrics.
- It leaves out the AWS X-Ray actions and `cloudwatch:PutProfileRecords`, which the toolkit does not use.
- It leaves out `ssm:GetParameter`. The documents write the agent configuration to a local file and do not read it from Parameter Store.

If you add log groups outside `/sap/`, metrics in another namespace or a configuration in Parameter Store, add the matching permissions. Test the policy on one host of each role before you roll it out. For the actions, see [CloudWatchAgentServerPolicy](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/CloudWatchAgentServerPolicy.html) and [Actions, resources, and condition keys for Amazon CloudWatch Logs](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazoncloudwatchlogs.html).

## Production hardening

Apply the following measures before you use the toolkit in production:

- **Separate the deployment role.** Anyone who can change the documents or stacks can run any command as `root` or `SYSTEM` on every targeted host. These changes need `ssm:CreateDocument`, `ssm:UpdateDocument` or a stack update. Keep that deployment role separate from the operators. See [Secure administration and operations](#secure-administration-and-operations).
- **Scope the instance profile to `/sap/*`.** `CloudWatchAgentServerPolicy` allows its log actions on every log group in the account. Replace it with the scoped example policy in [Security](#security), which limits the log actions to the `/sap/*` log groups. Test the policy on one host of each role first.
- **Encrypt the security and audit groups with a customer managed AWS KMS key.** Allow the CloudWatch Logs service principal in the key policy. Grant the instance role of the hosts and the analyst role `kms:Encrypt`, `kms:Decrypt`, `kms:ReEncrypt*`, `kms:GenerateDataKey*` and `kms:Describe*`, with the condition `kms:ViaService` = `logs.<region>.amazonaws.com`. Without these permissions, log shipping stops. See [Encrypt log data in CloudWatch Logs using AWS KMS](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/encrypt-log-data-kms.html).
- **Alert on document and stack changes.** Create an Amazon EventBridge rule for the `CreateDocument`, `UpdateDocument` and `UpdateStack` events. The rule needs an AWS CloudTrail trail.
- **Run the Linux agent as a non-root user.** The Linux document runs the agent as `root`, which is the default of the agent on Linux. To use another user, set `"run_as_user": "cwagent"` in the `agent` section of the configuration that the template writes. Give that user read access to each collected file and execute access to each directory in its path. Many SAP and SAP HANA traces belong to `<sid>adm`. See [Running the CloudWatch agent as a different user](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-common-scenarios.html).
- **Pin what you deploy.** Both templates set `UpdateMethod: NewVersion`. Pass a numeric `--document-version` when you run the documents, as in [Step 4](#step-4-roll-out-to-the-remaining-hosts). Install the build dependencies of the Windows document with `pip install --require-hashes -r source/requirements.txt`.

## Secure administration and operations

Use the following controls for the people and roles that run the toolkit:

- **Who can run the documents.** Grant `ssm:SendCommand` on the two document ARNs only to the operators who configure hosts. Also limit the target instances, for example with a condition on an instance tag.
- **Who can change the documents.** Allow `ssm:CreateDocument`, `ssm:UpdateDocument`, `ssm:DeleteDocument` and stack updates only to a deployment role. The right to change a document or its stack is equal to `root` or `SYSTEM` access on every host that the document targets.
- **Who can read the logs.** Limit `logs:GetLogEvents`, `logs:FilterLogEvents` and `logs:StartQuery` on `/sap/*` to the analyst role and named operators.
- **Encrypt the security and audit groups.** The following commands associate a customer managed AWS KMS key with two of the groups. The key policy must allow the CloudWatch Logs service principal for the Region. The roles that write and read the groups need the key permissions in [Production hardening](#production-hardening):

  ```bash
  aws logs associate-kms-key --region us-east-1 \
    --log-group-name /sap/s4h/os/secure \
    --kms-key-id arn:aws:kms:us-east-1:444455556666:key/<key-id>
  aws logs associate-kms-key --region us-east-1 \
    --log-group-name /sap/s4h/app/security-audit-sm20 \
    --kms-key-id arn:aws:kms:us-east-1:444455556666:key/<key-id>
  ```

## Monitoring and alerting

Use the following signals to see whether collection and analysis work:

- **Agent errors.** Every Linux host sends its agent log to `aws/cloudwatch-agent`. Search it for `E!` and `AccessDenied`.
- **Collector errors.** Each Windows host sends the diagnostic log of its collectors to `aws/ailoganalyst-collector`. Printer problems appear as `ALERT` lines in `app/printer-status`.
- **Silent log groups.** A group that exists but stops getting data means that its writer stopped, or that the system moved. Compare the last event time of the groups of one system.
- **Batch results.** Each run writes its run log, stderr log and `run-history.log` entry through the standard wrapper. A batch exit code of 1 means that at least one config failed.
- **Document changes.** Create an alert on AWS CloudTrail `CreateDocument`, `UpdateDocument` and `UpdateStack` events for the two documents and their stacks.

## Cost estimate

The cost depends on the log volume of your systems. The following items drive it:

- **CloudWatch Logs** bills ingestion and storage for each GB. SAP work process and SAP HANA traces can be large.
- **Retention** is 365 days for audit, security and backup logs, and 90 days for the others. Change `retention_in_days` in the templates to match your policy.
- **Metrics** are on by default on Linux and off by default on Windows. Each custom metric has a monthly charge.
- **Each analyst run** calls Amazon Bedrock and CloudWatch Logs Insights. A batch costs the sum of its runs.

Check the volumes after the first day. The following command shows the stored size of each `/sap/` log group:

```bash
aws logs describe-log-groups --region us-east-1 \
  --log-group-name-prefix /sap/ \
  --query 'logGroups[].[logGroupName,storedBytes]' --output table
```

The following list shows the largest sources and how to limit them:

- **`dev_w*` at trace level 2 or higher** can reach several GB a day for each instance. Keep `rdisp/TRACE` at 1 in normal operation.
- **`audit_*`** also matches old rotated files. Expect a backfill on the first run, or archive old files first.
- **`/var/log/audit/audit.log`** has a high volume on hardened hosts. Check your audit rules.
- **Windows informational events** are most of the Windows volume. Add `INFORMATION` to `EventLevels` only for a time-limited investigation.

## Roll back

The log groups and their data stay in CloudWatch Logs until you delete them.

### Linux hosts

The document keeps a copy of the previous configuration in `/opt/aws/amazon-cloudwatch-agent/etc/` as `amazon-cloudwatch-agent.json.backup.<unix-time>`. The `fetch-config` action moves the file that it applies, so apply a copy of the backup. Run the following commands on the host:

```bash
cd /opt/aws/amazon-cloudwatch-agent
ls -l etc/amazon-cloudwatch-agent.json.backup.*
sudo cp etc/amazon-cloudwatch-agent.json.backup.<unix-time> etc/rollback.json
sudo bin/amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -s -c file:etc/rollback.json

# Remove the restart policy that the document installed
sudo rm /etc/systemd/system/amazon-cloudwatch-agent.service.d/restart.conf
sudo systemctl daemon-reload
```

Choose the backup from before your run.

### Windows hosts

The command output of the original run lists every change that it made. The document makes the following changes on the host:

| Change | Location |
|---|---|
| Agent configuration, added beside existing ones | `C:\ProgramData\AILogAnalyst\ailoganalyst-agent-config.json`, applied as `Configs\file_ailoganalyst-agent-config.json` |
| Collector scripts and their output. Each output file rotates at 20 MB | `C:\ProgramData\AILogAnalyst\` |
| Owner `Administrators` and a protected ACL on the folder and everything in it | `C:\ProgramData\AILogAnalyst\` |
| Scheduled tasks that run as `SYSTEM` | `\AILogAnalyst\AILogAnalyst-PrinterStatus`, `\AILogAnalyst\AILogAnalyst-WWISpoolErrors` |
| Backup of the existing agent configuration | `C:\ProgramData\AILogAnalyst\agent-config-backup-<unix-time>\` |
| PrintService Operational and Admin channels enabled, if they were disabled | Windows event log settings |

Run the following commands in an elevated Windows PowerShell session. Use only the steps that apply:

```powershell
$ctl = 'C:\Program Files\Amazon\AmazonCloudWatchAgent\amazon-cloudwatch-agent-ctl.ps1'

# 1. Remove the toolkit configuration (append mode). Other configurations stay.
#    Never use "-c all": it removes every configuration on the host.
& $ctl -a remove-config -m ec2 -s -c file:C:\ProgramData\AILogAnalyst\ailoganalyst-agent-config.json

# 2. Remove the collector tasks
Get-ScheduledTask -TaskPath '\AILogAnalyst\' | Unregister-ScheduledTask -Confirm:$false

# 3. Disable each PrintService channel again, only if the run output says that it enabled it
wevtutil set-log "Microsoft-Windows-PrintService/Operational" /enabled:false /quiet
wevtutil set-log "Microsoft-Windows-PrintService/Admin" /enabled:false /quiet
```

After a run with `ApplyMode=replace`, restore the backup instead of step 1. Complete the following steps:

1. Copy the files in `agent-config-backup-<unix-time>\Configs\` back to `C:\ProgramData\Amazon\AmazonCloudWatchAgent\Configs\`.
2. Copy the other backed-up files back to `C:\ProgramData\Amazon\AmazonCloudWatchAgent\`.
3. If the backup contains `amazon-cloudwatch-agent.json`, apply it with `& $ctl -a fetch-config -m ec2 -s -c file:C:\ProgramData\Amazon\AmazonCloudWatchAgent\amazon-cloudwatch-agent.json`. Otherwise, start the agent with `& $ctl -a start -m ec2`.

When you need nothing else from it, delete `C:\ProgramData\AILogAnalyst`.

## Clean up

To remove the toolkit, complete the following steps in order:

1. **Linux hosts.** Restore the previous agent configuration and remove `restart.conf`, as described in [Roll back](#roll-back).
2. **Windows hosts.** Remove the configuration and the tasks, disable the PrintService channels if the run enabled them, and delete `C:\ProgramData\AILogAnalyst`.
3. **Batch runner.** Remove the cron lines and `/usr/local/bin/ai-log-analyst-run-batch`.
4. **Documents.** Delete the stacks `ai-log-analyst-cw-agent-ssm` and `ai-log-analyst-cw-agent-ssm-windows`, as in the following commands:

   ```bash
   aws cloudformation delete-stack --region us-east-1 --stack-name ai-log-analyst-cw-agent-ssm
   aws cloudformation delete-stack --region us-east-1 --stack-name ai-log-analyst-cw-agent-ssm-windows
   ```

5. **Log groups.** The `/sap/` log groups and their data stay until you delete them. Delete them only after you confirm that you need none of the data.

## Documentation

The following references contain detail that is too long or too specialized for this README:

- [Planning guide for SAP logs on Linux](cloudwatch-agent/linux-sap/planning-guide.md): why each log is collected, and a sample agent configuration for manual setup. The sample has optional Oracle and SAP HANA entries.
- [Linux document component reference](cloudwatch-agent/linux-sap/README.md): the steps of the Linux script and the files that it changes on the host.
- [Windows document component reference](cloudwatch-agent/windows-print/README.md): the generated template, its source and the build process for maintainers.
- [Batch runner component reference](scheduling/README.md): the files of the batch runner and how the script runs each config.

## Notices

Customers are responsible for making their own independent assessment of the information in this Guidance. This Guidance: (a) is for informational purposes only, (b) represents AWS current product offerings and practices, which are subject to change without notice, and (c) does not create any commitments or assurances from AWS and its affiliates, suppliers or licensors. AWS products or services are provided "as is" without warranties, representations, or conditions of any kind, whether express or implied. AWS responsibilities and liabilities to its customers are controlled by AWS agreements, and this Guidance is not part of, nor does it modify, any agreement between AWS and its customers.

This toolkit is sample code for demonstration and reference. It is not intended for production use without your own review, testing and security assessment.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/blob/main/LICENSE) file.

SAP, SAP HANA, SAP EHS and other SAP products and services are trademarks or registered trademarks of SAP SE in Germany and other countries. Redwood and RunMyJobs are trademarks of Redwood Software. Microsoft and Windows are trademarks of the Microsoft group of companies.

## Revision history

The following table lists the changes to this README:

| Date | Change |
|---|---|
| 2026-12-20 | Restructured to the common section order and the documentation style rules. |
| 2026-12-21 | The figure shows a SAP systems account, an Ingestion account and an AIOps account. Added the section on delivery to another account. |
| 2026-12-21 | Added the optional parameter `LogsTargetRoleArn` to both documents. It sends the logs to an Ingestion account. The delivery is not tested on a host yet. |
| 2026-12-21 | Aligned the component names, the example account IDs and the links to the analyst. The deployment order puts the analyst stack before the reader role. |
