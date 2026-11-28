<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> **Purpose.** Written for an **AI agent working in a local clone** of this repository: changing a file, validating a change, or deploying the sample to test it. For the domain knowledge and the workflow that turns a requirement into a deployment, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md).

## Find your way around

| Path | Contains | Organized by |
|------|----------|--------------|
| `ai-log-analyst-v5-8-5.py` | The whole program. One file. The version is in `program_version` on line 9 | Top to bottom: notice, imports, config loader, CloudWatch query, compression, model calls, outputs |
| `ai-log-analyst-llm-prompt1-...txt`, `-prompt2-...txt`, `-prompt3-...txt` | The three prompt templates: one daily chunk, the final summary, the HTML dashboard | One file for each model call type |
| `ai-log-analyst-customer-defaults.yaml` | Shared defaults for every workload | Setting groups, with comments |
| `ai-log-analyst-sample-workload-*-config-v5.8.yaml` | Minimal and full workload samples | Minimal file for a start, full file documents every setting |
| `requirements.txt` | Exact dependency pins. Python 3.10 or later | Package |
| `docs/deployment/` | CloudFormation template for Amazon EC2, run scripts, AgentCore option | Deployment option |
| `docs/ai-log-analyst-data-lake-structure-reference.md` | Contract for the optional data lake records | Numbered sections |

A deployment option is a folder under `docs/deployment/`. A new use case is a workload YAML, not a new folder.

## Rules that a change often breaks

[`README.md`](README.md) is the contract. These rules are the ones that a change most often breaks.

- **Use the program and the three prompt files from the same release.** The prompt files carry no version field. The program carries `program_version = "5.8.5 (October 2026)"` in `ai-log-analyst-v5-8-5.py`. The program reads no version from the prompt files. It only checks that the slots `{customer_guidance}`, `{customer_guidance_check}`, `{customer_guidance_dashboard}` and `{customer_guidance_dashboard_issues}` exist, in `check_prompt_template_slots`. That check runs only when `customer_focus_areas` or `customer_ignore_areas` is set. When neither setting is set, a prompt file from another release gives no warning at all. When a setting is set and a slot is missing, the run continues and prints `Guidance will NOT be applied to that prompt`. Prompt files from v5.8.5 with code from v5.8.4 stop with an error (header comment, lines 76 to 79).
- **Prompts 1 and 2 are filled with `str.format`.** Any new `{` in these two files must name a key that the code passes, or the run stops with a `KeyError`. Write a literal brace as `{{` or `}}`. Prompt 3 uses `str.replace`, so CSS braces are safe there.
- **The program version is part of the file name.** If you change the version, update `program_version`, the file name, and every reference to `ai-log-analyst-v5-8-5.py`: `README.md`, `docs/deployment/agentcore/stage/agentcore_entrypoint.py` (default of `AILA_CORE_SCRIPT`) and the `v5.8.5` text in `requirements.txt` and `docs/deployment/ai-log-analyst-ec2.yaml`. The installer in the template stops if a package holds more than one `ai-log-analyst*.py` file.
- **The workload YAML wins over the customer defaults.** A key that is present and blank also wins and gets the code default. A list replaces the whole default list. Do not copy a default into a workload file when you want to inherit it.
- **Keep the analyst read-only.** It calls only `DescribeLogGroups`, `StartQuery` and `GetQueryResults` on log groups. Do not add a call that writes to CloudWatch Logs.
- **A run that skips blocks still exits with code 0.** The run log shows `Max retries hit for block` or `Timed out waiting for block`. Do not treat exit code 0 as a clean run.
- **The run log does not capture standard error.** A Python traceback shows only on the console or in the scheduler log. The wrapper `docs/deployment/run-scripts/ai-log-analyst-run` writes it to `log/ai-log-analyst-stderr.log`.
- **There is no dry run.** Every run calls Amazon Bedrock. Test with `--starttime` and `--endtime` over a 2-hour window.
- **Keep the data lake record format stable.** `schema_version` is `"1.0"` in the code and in `docs/ai-log-analyst-data-lake-structure-reference.md`. Change a field name only together with that document.
- **Put the copyright line and `SPDX-License-Identifier: MIT-0` in every source file**, after any shebang, and in `README.md`.
- **Use placeholder values only**: account `111122223333`, Region `us-east-1`, domain `example.internal`, CIDR `10.0.0.0/16`. Write no internal host name, account ID, resource ID, ticket ID or alias in any file, commit message or merge request.
- **Treat file paths as a public interface.** `README.md` and the deployment documents link to the prompt files, the YAML samples and the template by name. Call out a rename or a move in the merge request.

## Validate a change

The repository has no unit tests and no CI configuration. The real gate is a short run against real log groups. In your hand-back, say which checks ran and which did not. If a tool is not installed, say so. Do not report the check as passed.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| The program, a prompt file or a YAML file | A 2-hour run with `--starttime` and `--endtime`, as in the README section Verify. Check the `[CONFIG]` and `[DEFAULT]` lines, the `TOTAL LOG LINES FOUND PER LOG GROUP` table and `exit code: 0` | Yes. Calls Amazon CloudWatch Logs and Amazon Bedrock, and bills tokens |
| A prompt file | The same run. Search the output and the report footnotes for `WARNING` and for `Guidance will NOT be applied` | Yes |
| `docs/deployment/ai-log-analyst-ec2.yaml` | `aws cloudformation deploy ... --no-execute-changeset` to preview the change set | Yes, to preview |
| `requirements.txt` | `pip install -r requirements.txt` in a new virtual environment, then the 2-hour run | Network for PyPI |
| A Markdown file | Read each relative link and each section anchor by hand. No link checker is configured | No |
| Any file, before a merge request | `python scripts/sanitization_scan.py .` from the repository folder. Expect exit code 0 and `Findings: 0`. The user sets `SANITIZE_RULES` to the internal rules file. Without it the scan skips the internal link and host name checks and prints a notice. Add `sanitize-ignore` to a line only for a confirmed false positive | No |

## Deploy safely

- **Ask before you deploy.** Option A creates a NAT gateway, optional interface endpoints and an `m8i.large` instance, which bill by the hour. Every run bills Amazon Bedrock tokens. Read the Cost estimate section of `README.md` and quote it to the user.
- **Recommend a non-production account**, and run the Clean up section when the test is finished.
- **Check Amazon Bedrock model access first.** Open the model once in the console playground. Check that no service control policy blocks a Region that the inference profile uses.
- **Never put a key on a command line.** For a custom model gateway, the key goes in `/opt/ai-log-analyst/ai-log-analyst.env`.
- **Preview a stack change** with `--no-execute-changeset` before you update an existing stack.
- **Leave mutating commands to the user.** Give the exact `aws cloudformation deploy`, `aws iam put-role-policy`, `aws s3 rm` and `delete-stack` commands, and let the user run them.

## Contribute

- Work on a branch. Do not push to `main`. Open a merge request, and a person approves and merges it.
- Keep ticket IDs and internal links out of commit messages and merge requests.

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as Amazon Bedrock model access, a log account reader role or an SNS subscription.
