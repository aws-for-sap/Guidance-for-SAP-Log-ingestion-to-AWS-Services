<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> **Purpose.** Written for an **AI agent working in a local clone** of this repository: changing a file, validating a change, or deploying the toolkit to test it. For the domain knowledge and the workflow that turns a requirement into a deployment, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md). The analyst that reads the logs is a separate repository, `sap-ai-log-analyst`. Its rules are in that repository.

## Find your way around

The following table maps the folders of the repository:

| Path | Contains | Organized by |
|------|----------|--------------|
| `cloudwatch-agent/linux-sap/` | AWS CloudFormation template `ai-log-analyst-cw-agent-ssm.yaml` (SSM document for SAP on Linux), `planning-guide.md`, `README.md` | One template. The shell functions inside it hold one function for each part of the system |
| `cloudwatch-agent/windows-print/` | The generated, deployable template `ai-log-analyst-cw-agent-ssm-windows.yaml` and `README.md` | One deployable file, built from `source/` |
| `cloudwatch-agent/windows-print/source/` | Commented source template and the build scripts. For maintainers | Source, build, checks |
| `scheduling/` | `ai-log-analyst-run-batch` (Bash), `ai-log-analyst-batch.crontab.example`, `README.md` | One script and one example |
| `architecture.drawio`, `architecture.png` | The architecture figure. The `.drawio` file is the editable source | One pair |

A SAP workload is a parameter of a document, not a new folder.

## Rules that a change often breaks

[`README.md`](README.md) is the contract. These rules are the ones that a change most often breaks.

- **Never edit the deployable Windows template by hand.** Edit `source/ai-log-analyst-cw-agent-ssm-windows.src.yaml`, then rebuild. The header of the deployable file records the SHA-256 hash of the source. `--check` fails on a stale or hand-edited file.
- **Never deploy the Windows source template.** The SSM document limit is 64 KiB and the source is about 116 KB. CloudFormation reports `CREATE_FAILED` with `64 KiB`.
- **Keep the log group names stable.** The forms `/sap/<sid>/<layer>/<log-name>` and `/sap/<component>/<env>/<layer>/<log>` are the interface to the analyst. Its workload configs select log groups with wildcards. A rename makes a selection match nothing, and no error shows in the toolkit.
- **Give one log group one retention value in every entry.** The Linux component reference says that the agent stops with an error when two entries for one group differ.
- **Use one entry for each file in a wildcard.** For a wildcard `file_path`, the agent sends only the newest matching file. Do not replace a list of per-file entries with a wildcard.
- **Keep the Linux apply mode.** The Linux document uses `fetch-config`, which supersedes every other agent configuration on the host. The Windows document uses `append-config` by default. Do not change one to match the other without a design decision.
- **Never use `-c all` with `remove-config` in a Windows instruction.** It removes every agent configuration on the host.
- **Keep the SSM parameter patterns strict.** Every parameter has `allowedValues` or `allowedPattern`. The Windows patterns exclude quotes, backticks and `$`. A looser pattern opens a command injection path in a script that runs as `root` or `SYSTEM`.
- **Keep `CollectAgentLog` off by default on Windows.** On its first read the agent ships its whole log with the current time.
- **Keep the batch script free of carriage returns.** A script with CRLF line endings fails on Linux. The README gives `sed -i 's/\r$//'`.
- **Keep `--starttime` and `--endtime` out of the batch script.** It refuses them. An exact window uses `ai-log-analyst-run`.
- **Put the copyright line and `SPDX-License-Identifier: MIT-0` in every source file**, after any shebang, and in each README.
- **Use placeholder values only**: account `111122223333`, Region `us-east-1`, domain `example.internal`, CIDR `10.0.0.0/16`. Write no internal host name, account ID, resource ID, ticket ID or alias in any file, commit message or merge request.
- **Treat file paths as a public interface.** `README.md`, the component references and the cron example link to the templates and scripts by path. Call out a rename or a move in the merge request.

## Validate a change

The repository has no unit tests and no CI configuration. Run the checks that match what you changed. In your hand-back, say which checks ran and which did not. If a tool is not installed, say so. Do not report the check as passed.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| Windows source template or build scripts | From `cloudwatch-agent/windows-print`: `python source/build-windows-template.py`, then `python source/build-windows-template.py --check`. Needs Windows, Windows PowerShell 5.1 and `pip install -r source/requirements.txt` | No |
| Linux template or Windows deployable template | `aws cloudformation deploy --no-execute-changeset` with a test stack name, then read the change set | Yes, read-only until you run the change set |
| `ai-log-analyst-run-batch` | `bash -n scheduling/ai-log-analyst-run-batch`, then `DRY_RUN=1` with a list file. It prints each command, runs nothing and takes no lock. The wrapper and each local config must exist | No |
| Behavior of a document on a host | Run it on one test host and complete the Verify section of `README.md`. The user runs this step | Yes |
| Any Markdown file | Read each relative link and anchor by hand. No link checker is configured | No |
| Any file, before a merge request | `python scripts/sanitization_scan.py .` from the repository folder. Expect exit code 0 and `Findings: 0`. The user sets `SANITIZE_RULES` to the internal rules file. Without it the scan skips the internal link and host name checks and prints a notice. Add `sanitize-ignore` to a line only for a confirmed false positive | No |

## Deploy safely

- **Ask before you deploy.** The documents run as `root` or `SYSTEM` on SAP and Windows hosts and change the agent configuration. The agent then ships logs, which bill by volume. Read the Cost estimate section of `README.md` and quote it to the user.
- **Recommend a non-production account and one test host first.** Read the whole command output before you target more hosts.
- **Pin the document version and limit the rollout.** Use `--document-version` with `--max-concurrency 10% --max-errors 1`, as in Step 4 of the README.
- **Preview a stack change** with `--no-execute-changeset` before you update an existing stack.
- **Leave mutating commands to the user.** Give the exact `aws cloudformation deploy`, `aws ssm send-command`, `aws logs associate-kms-key`, `aws cloudformation delete-stack` and `crontab` commands, and let the user run them. `sudo crontab -u <user> <file>` replaces the whole crontab of that user.
- **Run the Roll back and Clean up sections** of `README.md` when the test is finished.

## Contribute

- Work on a branch. Do not push to `main`. Open a merge request, and a person approves and merges it.
- Keep ticket IDs and internal links out of commit messages and merge requests.
- Keep the non-production notice at the top of `README.md`.

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as the CloudWatch agent install, the instance profile permissions or the cron lines.
