<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# Guidance for SAP log ingestion to AWS services: skill

> **Purpose.** Written for an **AI agent**. If you are reading it yourself, start with [`README.md`](README.md). Load this file so that the agent can route a request about SAP log ingestion to the right solution, and can prepare the public tree of this repository.
>
> **Order of authority.** (1) The README of the solution folder. (2) The parameter reference in that solution. (3) [`README.md`](README.md) in this folder. (4) This file. Where a higher source and this file disagree, the higher source wins.
>
> **If you cannot read a source,** say so in the hand-back and name what you were unable to check. Never build a command or a parameter from memory.

## How to use this skill

Match the request, then read the section that the table names.

| The user asks | Go to |
|---------------|-------|
| "Which solution do we need" | [Choose a solution](#choose-a-solution) |
| "How the solutions fit together" | [What it is](#what-it-is) |
| "Deploy one of them" | The README of that solution folder, then its `SKILLS.md` if present |
| "Publish a new version" | [Publish a new version](#publish-a-new-version) |
| "Add a new solution to this repository" | [Add a component](#add-a-component) |
| "The public tree is wrong" | [Troubleshoot](#troubleshoot) |

Five rules always apply:

1. **Ground the request first.** Read the solution README before you answer.
2. **Check the fit before you recommend a solution.** Say when none of the five fits.
3. **Never invent a parameter or a command.** Read the solution folder.
4. **Do not repeat solution rules here.** Each solution folder has its own `AGENTS.md` and `SKILLS.md`. Route to them.
5. **The user runs every step that publishes.** You prepare the tree and the scan results.

## What it is

This repository is a guidance package. It holds the root files only: the overview, the license and the contribution files. Each of the five solutions is kept in its own repository. A publishing script combines them into one public repository, one folder per solution. See [`README.md`](README.md) for the list.

The five solutions form a path for SAP log data, from SAP RISE to AI analysis:

| Stage | Solution folder | Reads from | Writes to |
|-------|-----------------|------------|-----------|
| 1. Receive (optional) | `aws-sap-logserv-forwarder` | Amazon SQS messages with SAP RISE LogServ S3 event notifications, and the S3 objects that they name | A destination Amazon S3 bucket |
| 2. Ingest | `aws-sap-logserv-cloudwatch-ingestion` | Amazon S3: the SAP LogServ bucket, or the destination bucket of stage 1 | Amazon CloudWatch Logs |
| 3. Collect | `aws-sap-log-analyst-toolkit` | SAP, database and operating system logs on hosts | Amazon CloudWatch Logs |
| 4. Analyze | `aws-sap-ai-log-analyst` | Amazon CloudWatch Logs, and a model in Amazon Bedrock | Reports and a log data lake in Amazon S3 |
| 5. Query | `aws-sap-ai-log-analyst-mcp-server` | The log data lake in Amazon S3 | Answers to an AI assistant, read-only |

Stages 1 and 2 serve SAP RISE customers whose logs arrive from SAP. Stage 1 is optional. The ingestion connector can read the SAP LogServ bucket directly.

Stage 3 serves hosts that the customer runs. It also holds the batch script that runs the analyst on a schedule. Stages 4 and 5 read what the earlier stages produced. Verify the exact inputs in each solution README before you rely on this table.

## Constraints that bite

- **The public tree is not this repository.** A file that you see in a solution folder on GitHub is not in this repository. Change it in the component repository.
- **A pinned commit decides the published content.** Merging a fix in a component does not publish it. The `ref` in the manifest must change.
- **Two root files never ship.** They are the manifest and the assemble script.
- **The component `LICENSE` and `.holmes/` are dropped.** A link to them from a component file breaks in the public tree.

## Choose a solution

| If the user needs | Use |
|-------------------|-----|
| To move SAP RISE LogServ files from SQS notifications to a bucket in their account | `aws-sap-logserv-forwarder` |
| To write LogServ files from Amazon S3 into CloudWatch Logs | `aws-sap-logserv-cloudwatch-ingestion` |
| To send SAP, database and operating system logs from their own hosts to CloudWatch Logs | `aws-sap-log-analyst-toolkit` |
| AI analysis of SAP logs in CloudWatch Logs | `aws-sap-ai-log-analyst` |
| An AI assistant that asks questions about the analysis results | `aws-sap-ai-log-analyst-mcp-server` |

If the need is none of these, say so. Do not stretch a solution to fit.

## Publish a new version

Read this section only for the maintainer task. The steps that change the public repository belong to the user.

1. **Find the commit.** In the component repository, confirm that the change is merged and get its full commit hash.
2. **Edit the manifest.** In `components.json`, change the `ref` of that component. Keep the full hash. Leave other entries alone.
3. **Open a merge request** with the `ref` change. A person approves and merges it.
4. **Assemble the tree.** The user runs `./assemble-publish-tree.sh <empty-output-dir>` from a clean checkout of `main`. The script needs SSH access to the component repositories and a POSIX shell with `git`, `tar`, `sed` and `python3`.
5. **Read the script output.** It prints one line per component with the first seven characters of the pinned commit. Confirm that each line shows the commit that you expect.
6. **Scan the output.** Run `python scripts/sanitization_scan.py <output-folder>` and the Holmes scan on the output folder. The sanitization scan must exit with code 0 and print `Findings: 0`. The Holmes scan must return zero findings.
7. **Check the tree.** Confirm that the output holds `LICENSE` at the root and one folder per component. Confirm that it holds no `components.json`, no `assemble-publish-tree.sh`, no component `LICENSE` and no `.holmes` folder.
8. **Sync to GitHub.** The user does this step, with a tree check. Do not do it for the user.

What the script does with the files:

| Source | Result in the public tree |
|--------|---------------------------|
| Root files at `HEAD` | Copied to the root |
| `components.json`, `assemble-publish-tree.sh` | Removed from the output |
| Each component at its `ref` | Copied to the component folder |
| Component `LICENSE`, component `.holmes/` | Removed from the output |
| Component `AGENTS.md`, component `SKILLS.md` | Copied to the component folder, not to the root |

## Add a component

1. Confirm that the component repository has a `README.md`, a `LICENSE` and the copyright header in every source file.
2. Add an entry to `components.json` with `folder`, `gitlab` and `ref`.
3. Add a bullet to `README.md` that links to `<folder>/README.md`.
4. Run the validation in [`AGENTS.md`](AGENTS.md) and hand back the scan results.

The `folder` value, the link in `README.md` and the stage table in this file must match.

## Hand back

Deliver all items:

1. **The result**: the diff of `components.json` or `README.md`, with the checks that ran.
2. **The commit** that each changed `ref` points to.
3. **The residual manual steps**: the merge, the assemble run if you could not run it, and the sync to GitHub.
4. **The assumptions** you made, for example that a component README is current.
5. **What cannot be observed here**, such as the state of the public repository.

## Troubleshoot

| Symptom | Ask for | Likely cause, most likely first |
|---------|---------|---------------------------------|
| The script stops with "output folder is not empty" | The path of the output folder | The folder holds files from an earlier run |
| The script fails on a `git clone` | The error text | No SSH access to that component, or the project path in the manifest is wrong |
| The script fails on `git archive` for a component | The `ref` value | The commit is not in the component repository |
| A root file change is missing in the output | `git status` and `git log -1` | The change is not committed. The script reads `HEAD` |
| A link in the public README is broken | The folder names in the output | The `folder` value in the manifest differs from the link in `README.md` |
| A link inside a component file is broken | The link target | The target is the component `LICENSE` or `.holmes`, which the script drops |
| A component fix is not on GitHub | The `ref` in the manifest | The `ref` still points to the older commit |

The user runs every command and pastes the result.

## Quick-reference facts

| Fact | Value |
|------|-------|
| Number of components in the manifest | 5 |
| Files dropped from each component | `LICENSE`, `.holmes` |
| Root files excluded from the public tree | `components.json`, `assemble-publish-tree.sh` |
| Script usage | `./assemble-publish-tree.sh <empty-output-dir>` |
| Script options | None. It takes the output folder only |
| License | MIT-0, in the root `LICENSE` |
| Security reports | See [`SECURITY.md`](SECURITY.md) |

## Authoritative references

- This repository: [`README.md`](README.md), [`AGENTS.md`](AGENTS.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), [`SECURITY.md`](SECURITY.md)
- AWS vulnerability reporting: https://aws.amazon.com/security/vulnerability-reporting/

## Revision history

| Date | Change |
|------|--------|
| 2026-11-25 | First version. |
