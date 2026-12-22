<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# CloudWatch agent planning guide: SAP logs on Linux

**Version:** 1.1 | **Applies to:** SAP ABAP systems (SAP NetWeaver 7.50 or later, SAP S/4HANA) on Linux, with SAP HANA or Oracle

This guide explains which SAP, database, OS and cluster logs to send to Amazon CloudWatch Logs for the SAP AI Log Analyst, and why. It ends with a sample Amazon CloudWatch agent configuration that you can edit and deploy by hand.

The recommended way to deploy is the AWS Systems Manager (SSM) document `AILogAnalyst-DeployCWAgentConfig`, described in the [repository README](../../README.md). It detects the role of each host and writes the configuration for you. The core sample in section 3 is the same configuration that the SSM document writes. So the log group names, retention and timestamp settings match, and one AI Log Analyst workload config works with either method. Use this guide for the following tasks:

- Understand what the SSM document collects and why.
- Configure a host by hand, for example where SSM Run Command is not available.
- Add the optional logs in section 3.2, such as Oracle, which the SSM document does not collect.

For the agent installation, see [Installing the CloudWatch agent](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Install-CloudWatch-Agent.html).

## 1. Before you deploy

Complete the following actions before you deploy the sample:

| # | Action |
|---|---|
| 1 | **Do not combine this sample with the SSM document on the same host.** Both ship the same files to the same log groups, so the agent sends every line twice. |
| 2 | Keep the sections that match the host (ASCS, ERS, application server, SAP HANA, Oracle, cluster) and delete the others. See the role table in [Log groups of the Linux document](../../README.md#log-groups-of-the-linux-document). |
| 3 | Replace the placeholders in the following table. Leave `{hostname}` as it is, because the agent fills it in. |
| 4 | Check every `file_path` against your hosts. If a path does not exist, the agent skips it without an error or a warning. |
| 5 | The sample runs the agent as `root`, so it can read trace files owned by `<sid>adm`. To run it without root, set `"run_as_user": "cwagent"`. Then give `cwagent` read access to each listed file and execute access to each directory in its path. See [common scenarios](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-common-scenarios.html). |
| 6 | If the agent already runs, merge the `collect_list` entries into your configuration. Or apply this file as a second configuration with `amazon-cloudwatch-agent-ctl -a append-config`. **Give each log group one retention value everywhere it appears.** If two entries for one group have different `retention_in_days` values, the agent stops with an error. |
| 7 | Give the instance profile the `CloudWatchAgentServerPolicy` managed policy. It includes `logs:PutRetentionPolicy`, which the agent needs to set the retention. If you use a custom policy instead, include that action, and check that no SCP or permissions boundary denies it. |
| 8 | Validate the file before you deploy with `python3 -m json.tool config.json`. No error means that the file is valid. If you edited it on Windows, run `dos2unix` first. |
| 9 | To send the logs to log groups in another account, add `"credentials": {"role_arn": "<writer role ARN>"}` as the first entry of the `logs` section. Create the roles first. See [Deliver logs to another account](../../README.md#deliver-logs-to-another-account). |

The sample uses the following placeholders:

| Placeholder | Replace with | Example |
|---|---|---|
| `<SID>`, `<sid>` | ABAP SID, upper case and lower case | `S4H`, `s4h` |
| `<HANASID>`, `<hanasid>` | SAP HANA SID, upper case and lower case. It can differ from the ABAP SID | `HDB`, `hdb` |
| `<ascs-nn>`, `<ers-nn>`, `<app-nn>`, `<hdb-nn>` | Instance numbers of ASCS, ERS, the application server and SAP HANA | `10`, `12`, `00`, `00` |
| `<hana-host>` | The host name directory under `/usr/sap/<HANASID>/HDB<hdb-nn>/` | `hanahost01` |

**Which SID goes in the group name.** SAP, OS, cluster and agent logs go under the ABAP SID. SAP HANA logs go under the SAP HANA SID. On a host that runs only SAP HANA, the SSM document puts the OS, cluster and agent logs under the SAP HANA SID too. Do the same when you configure a host by hand.

---

## 2. What to send, and why

Log groups are named `/sap/<sid>/<layer>/<log-name>`, and each log stream is named `{hostname}`. The following table lists the logs for each layer:

| Layer | Logs | Monitoring value | Retention |
|---|---|---|---|
| **SAP** (`basis/`): ASCS, ERS, application server | `dev_ms`, `dev_enq_server`, `dev_enq_replicator`, `dev_w*`, `dev_disp`, `dev_icm`, `gw_log*`, `dev_rfc*`, `sapstart.log`, `sapstartsrv.log` | Message server, enqueue, work process, dispatcher, ICM, gateway and RFC errors. Startup failures | 90 d |
| **SAP security** (`app/`) | `D<app-nn>/log/audit_*` | Security Audit Log (SM20) | 365 d |
| **SAP HANA** (`hana/`) | Name server, index server, compile server and daemon traces; the alert trace of every service; `alert_<HANASID>.trc` | Database alerts, crashes, memory pressure, blocking | 90 d |
| **SAP HANA backup and audit** (`hana/`) | `backup.log`, `backint.log` (SYSTEMDB and tenant), `audit.csv` | Backup failures, database audit | 365 d |
| **Linux OS** (`os/`) | `messages`, `cron`, `dnf.log` | System errors, scheduled jobs, package changes | 90 d |
| **Linux security and crashes** (`os/`) | `secure`, `audit/audit.log`, `vmcore-dmesg.txt` | Authentication, audit trail, kernel crashes | 365 d |
| **Pacemaker** (`ha/`) | `pacemaker.log`, `corosync.log` | Failover and fencing events, cluster health | 90 d |
| **AWS agents** (`aws/`) | CloudWatch agent log, AWS Backint Agent log | Agent errors, errors of backups to Amazon Simple Storage Service (Amazon S3) | 90 d |
| **Optional** (section 3.2) | SAP HANA `nameserver_history`, runtime dumps and expensive statements; the Pacemaker alert file; RHEL 7 `yum.log`; Oracle | See section 3.2 | 90 d, Oracle audit 365 d |

**Security Audit Log location.** The sample reads `audit_*` files from the `log` directory of the application server. This is the default target of `rsau/local/file`. If your systems write the Security Audit Log to another directory, such as `/usr/sap/<SID>/SYS/global/security/audit/`, change the path.

### Timestamps

Without `timestamp_format`, the agent stamps each line with the time that it **read** the line. After an agent outage, the agent replays the backlog from where it stopped. Every replayed line then carries the replay time, so days of logs arrive as one short burst. The sample therefore tells the agent where the timestamp is in each line, as in the following table:

| Files | Line starts with | `timestamp_format` |
|---|---|---|
| `messages`, `secure`, `cron` (syslog style) | `Nov 10 15:00:37` | `%b %-d %H:%M:%S` |
| `pacemaker.log`, `corosync.log` | `Nov 10 15:00:37.123` | `%b %-d %H:%M:%S%f` |
| `dnf.log` | `2026-11-10T15:00:37+0000` | `%Y-%m-%dT%H:%M:%S%z` |

Syslog-style lines carry no time zone, so these entries also set `"timezone": "Local"`, which means the time zone of the host. The SSM document sets `UTC` instead on a host that runs in UTC. Nodes of one cluster can use different time zones, so check each host.

### One file per entry

For a `file_path` with wildcards, the [agent configuration reference](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Agent-Configuration-File-Details.html) states that "only the latest file is pushed to CloudWatch Logs based on file modification time". SAP writes several of its logs as one file for each process, such as `dev_w0` and `dev_w1`. So the `dev_w*`, `gw_log*`, `dev_rfc*` and `audit_*` groups do not always contain the file of every process. Check on one host before you rely on these groups being complete.

For the same reason, the SAP HANA trace patterns have the form `<service>_*.<port>.<rotation>.trc`, with a five-digit port and a three-digit rotation number. A plain `nameserver_*.trc` also matches the alert trace, `nameserver_history.trc`, expensive-statement traces and runtime dumps. The agent can then follow one of those files instead. The pattern works for any instance number and any tenant port.

### Volume and cost watch list

The following items carry the highest volume risk:

| Item | Risk | Guidance |
|---|---|---|
| `dev_w*` at trace level 2 or higher | Can reach several GB a day for each instance | Keep `rdisp/TRACE` at 1 in normal operation. |
| SAP HANA expensive statements (optional) | Can be the largest SAP HANA log source by volume | Turn it on only if you use it for SQL analysis. |
| `audit_*`, `*.aud` | The wildcards also match old rotated files | On the first deployment, expect a backfill. Narrow the patterns or archive old files first. |
| Oracle trace files | Grow without limit | Purge them regularly with `adrci`. |
| `/var/log/audit/audit.log` | High volume on hardened hosts | Check your audit rules before you enable it. |
| SAP Cloud Connector `tunnel_traffic_*.trc` | Can grow by many GB a day | Never collect it. The `cloud-connector` workload type of the SSM document leaves it out. |

### Not included

The sample leaves out the following files, because they have low value or high noise:

- Rotated or backup files: `*.old`, `*.bak`, and numbered copies other than the active traces.
- SAP developer and debug traces that you turn on only for a specific support case. Add them for that case and remove them afterwards.
- SAP HANA full trace dumps and `SNAP*.trc` short-dump snapshots. They are large and unstructured.

### Cluster logging differs by OS version

On RHEL 7, Pacemaker writes to `/var/log/messages`. On RHEL 8 and 9, it writes to `/var/log/pacemaker/pacemaker.log`, as set by `PCMK_logfile` in `/etc/sysconfig/pacemaker`. Check where your hosts write these logs before you deploy.

### Other workloads

The `WorkloadType` parameter of the SSM document covers SAP Cloud Connector, the SAP HANA Data Provisioning Agent and Redwood RunMyJobs. See [Log groups of the Linux document](../../README.md#log-groups-of-the-linux-document). The [Windows document](../windows-print/README.md) covers Windows print servers and SAP EHS WWI hosts.

---

## 3. Sample configuration

The default location of the file is `/opt/aws/amazon-cloudwatch-agent/etc/config.json`. You can also store it in an AWS Systems Manager Parameter Store parameter. Apply the file with the following command:

```bash
sudo /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -s \
  -c file:/opt/aws/amazon-cloudwatch-agent/etc/config.json
```

The sample collects logs only. The SSM document also adds a metrics section with CPU, memory, swap and disk metrics, which the SAP AI Log Analyst does not need.

### 3.1 Core configuration

The following configuration has the same 45 entries that the SSM document writes, for every role together. Delete the sections that the host does not run:

```json
{
  "agent": {
    "metrics_collection_interval": 60,
    "run_as_user": "root"
  },
  "logs": {
    "logs_collected": {
      "files": {
        "collect_list": [
          {
            "file_path": "/var/log/messages",
            "log_group_name": "/sap/<sid>/os/messages",
            "log_stream_name": "{hostname}",
            "timestamp_format": "%b %-d %H:%M:%S",
            "timezone": "Local",
            "retention_in_days": 90
          },
          {
            "file_path": "/var/log/audit/audit.log",
            "log_group_name": "/sap/<sid>/os/audit",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/var/log/secure",
            "log_group_name": "/sap/<sid>/os/secure",
            "log_stream_name": "{hostname}",
            "timestamp_format": "%b %-d %H:%M:%S",
            "timezone": "Local",
            "retention_in_days": 365
          },
          {
            "file_path": "/var/log/cron",
            "log_group_name": "/sap/<sid>/os/cron",
            "log_stream_name": "{hostname}",
            "timestamp_format": "%b %-d %H:%M:%S",
            "timezone": "Local",
            "retention_in_days": 90
          },
          {
            "file_path": "/var/log/dnf.log",
            "log_group_name": "/sap/<sid>/os/package-history",
            "log_stream_name": "{hostname}",
            "timestamp_format": "%Y-%m-%dT%H:%M:%S%z",
            "retention_in_days": 90
          },
          {
            "file_path": "/var/crash/*/vmcore-dmesg.txt",
            "log_group_name": "/sap/<sid>/os/kdump",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/usr/sap/<SID>/ASCS<ascs-nn>/work/dev_ms",
            "log_group_name": "/sap/<sid>/basis/message-server",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/ASCS<ascs-nn>/work/dev_enq_server",
            "log_group_name": "/sap/<sid>/basis/enqueue-server",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/ASCS<ascs-nn>/work/sapstart.log",
            "log_group_name": "/sap/<sid>/basis/sapstart-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/ASCS<ascs-nn>/work/sapstartsrv.log",
            "log_group_name": "/sap/<sid>/basis/sapstartsrv-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/ERS<ers-nn>/work/dev_enq_replicator",
            "log_group_name": "/sap/<sid>/basis/enqueue-replicator",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/ERS<ers-nn>/work/sapstart.log",
            "log_group_name": "/sap/<sid>/basis/sapstart-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/ERS<ers-nn>/work/sapstartsrv.log",
            "log_group_name": "/sap/<sid>/basis/sapstartsrv-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/work/dev_w*",
            "log_group_name": "/sap/<sid>/basis/work-process-trace",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/work/dev_disp",
            "log_group_name": "/sap/<sid>/basis/dispatcher",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/work/dev_icm",
            "log_group_name": "/sap/<sid>/basis/icm-trace",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/work/gw_log*",
            "log_group_name": "/sap/<sid>/basis/gateway-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/work/dev_rfc*",
            "log_group_name": "/sap/<sid>/basis/rfc-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/work/sapstart.log",
            "log_group_name": "/sap/<sid>/basis/sapstart-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/work/sapstartsrv.log",
            "log_group_name": "/sap/<sid>/basis/sapstartsrv-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<SID>/D<app-nn>/log/audit_*",
            "log_group_name": "/sap/<sid>/app/security-audit-sm20",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/nameserver_*.[0-9][0-9][0-9][0-9][0-9].[0-9][0-9][0-9].trc",
            "log_group_name": "/sap/<hanasid>/hana/nameserver-trace",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/nameserver_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/nameserver-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/compileserver_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/compileserver-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/preprocessor_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/preprocessor-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/webdispatcher_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/webdispatcher-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/indexserver_*.[0-9][0-9][0-9][0-9][0-9].[0-9][0-9][0-9].trc",
            "log_group_name": "/sap/<hanasid>/hana/indexserver-trace",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/indexserver_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/indexserver-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/diserver_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/diserver-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/dpserver_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/dpserver-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/scriptserver_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/scriptserver-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/xsengine_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/xsengine-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/docstore_alert_*.trc",
            "log_group_name": "/sap/<hanasid>/hana/docstore-alert",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/alert_<HANASID>.trc",
            "log_group_name": "/sap/<hanasid>/hana/alert-trace",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/backup.log",
            "log_group_name": "/sap/<hanasid>/hana/backup-log-systemdb",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/backint.log",
            "log_group_name": "/sap/<hanasid>/hana/backint-log-systemdb",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/backup.log",
            "log_group_name": "/sap/<hanasid>/hana/backup-log-tenant",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/backint.log",
            "log_group_name": "/sap/<hanasid>/hana/backint-log-tenant",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/daemon_*.[0-9][0-9][0-9][0-9][0-9].[0-9][0-9][0-9].trc",
            "log_group_name": "/sap/<hanasid>/hana/daemon-trace",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/compileserver_*.[0-9][0-9][0-9][0-9][0-9].[0-9][0-9][0-9].trc",
            "log_group_name": "/sap/<hanasid>/hana/compileserver-trace",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/audit/audit.csv",
            "log_group_name": "/sap/<hanasid>/hana/audit-log",
            "log_stream_name": "{hostname}",
            "retention_in_days": 365
          },
          {
            "file_path": "/var/log/pacemaker/pacemaker.log",
            "log_group_name": "/sap/<sid>/ha/pacemaker",
            "log_stream_name": "{hostname}",
            "timestamp_format": "%b %-d %H:%M:%S%f",
            "timezone": "Local",
            "retention_in_days": 90
          },
          {
            "file_path": "/var/log/cluster/corosync.log",
            "log_group_name": "/sap/<sid>/ha/corosync",
            "log_stream_name": "{hostname}",
            "timestamp_format": "%b %-d %H:%M:%S%f",
            "timezone": "Local",
            "retention_in_days": 90
          },
          {
            "file_path": "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
            "log_group_name": "/sap/<sid>/aws/cloudwatch-agent",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          },
          {
            "file_path": "/hana/shared/aws-backint-agent/aws-backint-agent.log",
            "log_group_name": "/sap/<hanasid>/aws/backint-agent",
            "log_stream_name": "{hostname}",
            "retention_in_days": 90
          }
        ]
      }
    }
  }
}
```

### 3.2 Optional entries

The SSM document does not collect the following 14 entries. Add the ones that you need to the `collect_list` of section 3.1:

- **SAP HANA:** `nameserver_history.trc`; runtime dumps for out of memory, blocked savepoints and long-running transactions; and expensive-statement traces. The traces have a high volume, see the watch list.
- **Pacemaker:** the alert file, if your cluster has a file alert agent.
- **RHEL 7:** `yum.log` instead of `dnf.log`.
- **Oracle:** for systems on Oracle instead of SAP HANA. Delete the SAP HANA section of 3.1 and add these entries.

The optional entries are as follows:

```json
{
  "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/nameserver_history.trc",
  "log_group_name": "/sap/<hanasid>/hana/nameserver-history",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/indexserver_*.rtedump.*compositelimit_oom.trc",
  "log_group_name": "/sap/<hanasid>/hana/rtedump-oom",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/nameserver_*.rtedump.*savepoint_blocked.trc",
  "log_group_name": "/sap/<hanasid>/hana/rtedump-savepoint-blocked",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/nameserver_*.rtedump.*longrunning_transaction.trc",
  "log_group_name": "/sap/<hanasid>/hana/rtedump-longrunning-transaction",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/DB_<HANASID>/indexserver_*.[0-9][0-9][0-9][0-9][0-9].expensive_statements.[0-9][0-9][0-9].trc",
  "log_group_name": "/sap/<hanasid>/hana/indexserver-expensive-statements",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/usr/sap/<HANASID>/HDB<hdb-nn>/<hana-host>/trace/nameserver_*.[0-9][0-9][0-9][0-9][0-9].expensive_statements.[0-9][0-9][0-9].trc",
  "log_group_name": "/sap/<hanasid>/hana/nameserver-expensive-statements",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/var/log/pcmk_alert_file.log",
  "log_group_name": "/sap/<sid>/ha/pacemaker-alerts",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/var/log/yum.log",
  "log_group_name": "/sap/<sid>/os/package-history",
  "log_stream_name": "{hostname}",
  "timestamp_format": "%b %-d %H:%M:%S",
  "timezone": "Local",
  "retention_in_days": 90
},
{
  "file_path": "/oracle/<SID>/saptrace/diag/rdbms/<sid>/<SID>/trace/alert_*.log",
  "log_group_name": "/sap/<sid>/oracle/alert-log",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/oracle/<SID>/saptrace/diag/rdbms/<sid>/<SID>/trace/*_lgwr_*.trc",
  "log_group_name": "/sap/<sid>/oracle/log-writer-trace",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/oracle/<SID>/saptrace/diag/rdbms/<sid>/<SID>/trace/*_arc*_*.trc",
  "log_group_name": "/sap/<sid>/oracle/archiver-trace",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/oracle/<SID>/saptrace/diag/rdbms/<sid>/<SID>/trace/*_smon*_*.trc",
  "log_group_name": "/sap/<sid>/oracle/smon-trace",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
},
{
  "file_path": "/oracle/<SID>/saptrace/audit/*.aud",
  "log_group_name": "/sap/<sid>/oracle/audit-log",
  "log_stream_name": "{hostname}",
  "retention_in_days": 365
},
{
  "file_path": "/oracle/<SID>/saptrace/diag/tnslsnr/*/listener_<sid>/trace/listener*.log",
  "log_group_name": "/sap/<sid>/oracle/listener-log",
  "log_stream_name": "{hostname}",
  "retention_in_days": 90
}
```
