<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# Linux SAP document: component reference

This folder contains the AWS CloudFormation template `ai-log-analyst-cw-agent-ssm.yaml`. It creates one AWS Systems Manager (SSM) Command document, `AILogAnalyst-DeployCWAgentConfig`. The document configures the Amazon CloudWatch agent on SAP hosts on Linux. It does not install the agent.

For prerequisites, deployment, parameters, the log groups, verification and roll back, see the [repository README](../../README.md). The [planning guide](planning-guide.md) explains why each log is collected and gives a sample configuration for manual setup.

## Script steps

The document runs one Bash script as `root`, with a timeout of 300 seconds. The script runs the following steps:

1. It checks the parameters. `WorkloadType=sap-abap` requires `SAPSID`, and `WorkloadType=dp-agent` requires `DPAgentSID`.
2. For `sap-abap`, it detects the application server, SAP HANA, ASCS and ERS instance numbers from the directories under `/usr/sap/`.
3. It reads the time zone of the host with `timedatectl` and sets the agent time zone to `UTC` or `Local`. It does not change the time zone of the host.
4. For `sap-abap`, it detects the role of the host and the SAP HANA trace host directories. Other workload types skip this step.
5. If `BackupExistingConfig=true`, it copies the current agent configuration to a backup file.
6. It writes the new configuration with a metrics section and the log list for the role or workload type. If `LogsTargetRoleArn` is set, it adds `credentials` with `role_arn` to the `logs` section.
7. It validates the JSON with `python3`. If the JSON is not valid, it restores the backup and stops.
8. It installs the systemd drop-in `restart.conf` and reloads systemd.
9. It applies the configuration with `amazon-cloudwatch-agent-ctl -a fetch-config`.
10. It checks that the agent runs and that the restart policy is `always`, and prints a summary.

## Files on the host

The script reads and writes the following files:

| File | Purpose |
|---|---|
| `/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json` | The generated configuration. The `fetch-config` action moves it into `amazon-cloudwatch-agent.d/` |
| `/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.d/file_amazon-cloudwatch-agent.json` | The configuration that the agent uses after the first run |
| `/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json.backup.<unix-time>` | Backup of the previous configuration |
| `/etc/systemd/system/amazon-cloudwatch-agent.service.d/restart.conf` | Drop-in that sets `Restart=always` and `RestartSec=30` |

## Change the template

The log entries are in the shell functions of the script, one function for each part of the system. To change a path or a retention, edit the entry in the matching function. Give each log group one retention value everywhere it appears. The agent stops with an error if two entries for one group have different values.
