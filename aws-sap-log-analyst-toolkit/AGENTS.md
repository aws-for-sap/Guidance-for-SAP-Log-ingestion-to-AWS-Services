<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> **Purpose.** Written for an AI agent that works in a local clone of this repository. The agent changes a file, validates a change, or deploys the SAP AI Log Analyst toolkit to test it.
>
> For the domain knowledge and the workflow that turns a requirement into a deployment, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md). The analyst that reads the logs is in the [`aws-sap-ai-log-analyst`](https://github.com/aws-for-sap/Guidance-for-SAP-Log-ingestion-to-AWS-Services/tree/main/aws-sap-ai-log-analyst) folder of the Guidance repository. Its rules are in that folder.

## Find your way around

The following table maps the folders of the repository:

| Path | Contains | Organized by |
|------|----------|--------------|
| `cloudwatch-agent/linux-sap/` | AWS CloudFormation template `ai-log-analyst-cw-agent-ssm.yaml` (SSM document for SAP on Linux), `planning-guide.md`, `README.md` | One template. The shell functions inside it hold one function for each part of the system |
| `cloudwatch-agent/windows-print/` | The generated, deployable template `ai-log-analyst-cw-agent-ssm-windows.yaml` and `README.md` | One deployable file, built from `source/` |
| `cloudwatch-agent/windows-print/source/` | Commented source template and the build scripts. For maintainers | Source, build, checks |
| `scheduling/` | `ai-log-analyst-run-batch` (Bash), `ai-log-analyst-batch.crontab.example`, `README.md` | One script and one example |
| `architecture.drawio`, `architecture.png`, `architecture.svg`, `architecture.tsx` | The architecture figure. The `.drawio` file is the editable source. The `.tsx` file is the scene that draws it. Keep the four files in step | One set of four |

A SAP workload is a parameter of a document, not a new folder.

## Rules that a change can break

[`README.md`](README.md) is the contract. The following rules are the ones that a change is most likely to break:

- **Never edit the deployable Windows template by hand.** Edit `source/ai-log-analyst-cw-agent-ssm-windows.src.yaml`, then rebuild. The header of the deployable file records the SHA-256 hash of the source. `--check` fails on a stale or hand-edited file.
- **Never deploy the Windows source template.** The SSM document limit is 64 KiB and the source is about 117 KB. CloudFormation reports `CREATE_FAILED` with `64 KiB`.
- **Keep the log group names stable.** The forms `/sap/<sid>/<layer>/<log-name>` and `/sap/<component>/<env>/<layer>/<log>` are the interface to the analyst. Its workload configs select log groups with wildcards. A rename makes a selection match nothing, and no error shows in the toolkit.
- **Give one log group one retention value in every entry.** The agent stops with an error when two entries for one group differ. The Linux component reference describes this.
- **Use one entry for each file in a wildcard.** For a wildcard `file_path`, the agent sends only the newest matching file. Do not replace a list of per-file entries with a wildcard.
- **Keep the Linux apply mode.** The Linux document uses `fetch-config`, which supersedes every other agent configuration on the host. The Windows document uses `append-config` by default. Do not change one to match the other without a design decision.
- **Never use `-c all` with `remove-config` in a Windows instruction.** It removes every agent configuration on the host.
- **Keep the SSM parameter patterns strict.** Every parameter has `allowedValues` or `allowedPattern`. The Windows patterns exclude quotes, backticks and `$`. A looser pattern opens a command injection path in a script that runs as `root` or `SYSTEM`.
- **Keep `LogsTargetRoleArn` empty by default.** An empty value must write the same agent configuration as before. The role goes in the `logs` section only, never in `agent` or `metrics`. Pass the same value on every run of the Linux document, because it replaces the whole configuration.
- **Keep `CollectAgentLog` off by default on Windows.** On its first read the agent ships its whole log with the current time.
- **Keep the batch script free of carriage returns.** A script with CRLF line endings fails on Linux. The README gives `sed -i 's/\r$//'`.
- **Keep `--starttime` and `--endtime` out of the batch script.** It refuses them. An exact window uses `ai-log-analyst-run`.
- **Add the MIT-0 license header to every new source file**, after any shebang. The header is the Amazon copyright line and `SPDX-License-Identifier: MIT-0`.
- **Use placeholder values only.** Each account has its own example ID: AIOps account `111122223333`, SAP managed account `222233334444`, Ingestion account `444455556666`, SAP systems account `555566667777`, Staging account `777788889999`. Other values: bucket `amzn-s3-demo-bucket`, Region `us-east-1`, domain `example.internal`, CIDR `10.0.0.0/16`.
- **Treat file paths as a public interface.** `README.md`, the component references and the cron example link to the templates and scripts by path. Call out a rename or a move in the pull request.

## Validate a change

The repository has no unit tests and no CI configuration. Run the checks that match what you changed. In your hand-back, say which checks ran and which did not. If a tool is not installed, say so. Do not report the check as passed.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| Windows source template or build scripts | From `cloudwatch-agent/windows-print`: `python source/build-windows-template.py`, then `python source/build-windows-template.py --check`. Needs Windows, Windows PowerShell 5.1 and `pip install --require-hashes -r source/requirements.txt` | No |
| Linux template or Windows deployable template | `aws cloudformation deploy --no-execute-changeset` with a test stack name, then read the change set | Yes, read-only until you run the change set |
| `ai-log-analyst-run-batch` | `bash -n scheduling/ai-log-analyst-run-batch`, then `DRY_RUN=1` with a list file. It prints each command, runs nothing and takes no lock. The wrapper and each local config must exist | No |
| Behavior of a document on a host | Run it on one test host and complete the Verify section of `README.md`. The user runs this step | Yes |
| Any Markdown file | Read each relative link and anchor by hand. No link checker is configured | No |

## Plan the accounts before you deploy

Ask these questions in order. Ask one question at a time and record each answer. Do not deploy before you have all answers.

1. **SAP systems account.** Ask which AWS account holds the SAP hosts, and in which Region.
2. **Ingestion account.** Ask which AWS account holds Amazon CloudWatch Logs and the `/sap/*` log groups. If it is the SAP systems account, skip question 4.
3. **AIOps account.** Ask which AWS account runs the analyst. The analyst assumes a reader role in the Ingestion account.
4. **Cross-account role.** If the SAP systems account and the Ingestion account differ, tell the user to set `LogsTargetRoleArn` in both documents. See the section "Deliver logs to another account" in `README.md`. Ask for the instance role name of the SAP hosts and the owner of the writer role. Tell the user that the delivery is not tested on a host yet. Offer one account as the simple alternative.

Use this order to deploy. Create each role before the role or policy that names it. Deploy the analyst before the reader role that trusts its instance role:

1. In the Ingestion account, create the writer role `sap-logs-writer`. It trusts the instance role of the SAP hosts, which must already exist. The agent creates the log groups.
2. In the SAP systems account, add `sts:AssumeRole` on the writer role to the instance role of the hosts.
3. In the SAP systems account, deploy the two stacks. Run the documents on one test host with `LogsTargetRoleArn` set.
4. Verify the log groups in the Ingestion account. Then roll out to the other hosts with a pinned document version.
5. In the AIOps account, create the data lake bucket and deploy the SAP AI Log Analyst stack. Read the stack output `InstanceRoleArn`.
6. In the Ingestion account, create the reader role `ai-log-analyst-cw-reader`. It trusts the analyst instance role.
7. In the AIOps account, update the analyst stack with `CrossAccountRoleArns` set to the reader role ARN. Set the workload config, run a two-hour window and install the batch runner. Then deploy the SAP AI Log Analyst MCP server.

Steps 1 and 2 apply only when the SAP systems account and the Ingestion account differ. With one account, the instance profile of the hosts needs the policy in the Prerequisites of `README.md`.

## Deploy safely

Follow these rules when you deploy the toolkit to test a change:

- **Ask before you deploy.** The documents run as `root` or `SYSTEM` on SAP and Windows hosts and change the agent configuration. The agent then ships logs, which bill by volume. Read the Cost estimate section of `README.md` and quote it to the user.
- **Recommend a non-production account and one test host first.** Read the whole command output before you target more hosts.
- **Pin the document version and limit the rollout.** Pass a numeric `--document-version`, read with `aws ssm describe-document --query Document.DefaultVersion`, with `--max-concurrency 10% --max-errors 1`, as in Step 4 of the README.
- **Preview a stack change** with `--no-execute-changeset` before you update an existing stack.
- **Leave mutating commands to the user.** Give the exact `aws cloudformation deploy`, `aws ssm send-command`, `aws logs associate-kms-key`, `aws cloudformation delete-stack` and `crontab` commands, and let the user run them. `sudo crontab -u <user> <file>` replaces the whole crontab of that user.
- **Run the Roll back and Clean up sections** of `README.md` when the test is finished.

## Contribute

Follow these rules when you contribute a change:

- Work on a branch. Do not push to `main`. Open a pull request, and a person approves and merges it.
- Keep the non-production notice at the top of `README.md`.

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as the CloudWatch agent install, the instance profile permissions or the cron lines.
