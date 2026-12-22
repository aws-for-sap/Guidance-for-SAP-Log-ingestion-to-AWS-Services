<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# Windows print and WWI document: component reference

This folder contains the AWS CloudFormation template that creates the AWS Systems Manager (SSM) Command document `AILogAnalyst-DeployCWAgentConfig-Windows`. The document configures the Amazon CloudWatch agent on Windows print servers and SAP EHS Windows Wordprocessor Integration (WWI) hosts. It does not install the agent.

For prerequisites, deployment, parameters, the log groups, verification and roll back, see the [repository README](../../README.md). The section [Roll back](../../README.md#roll-back) lists every change that the document makes on a host.

## Script steps

The document runs one Windows PowerShell script as `SYSTEM`, with a timeout of 600 seconds. The script runs the following steps:

1. It reports the agent configurations that are already on the host, before it changes anything.
2. It secures `C:\ProgramData\AILogAnalyst` and installs up to two collectors as scheduled tasks: printer status and, for WWI, the request-trace harvester.
3. It writes an agent configuration for the Windows event channels and the collector output, and adds it beside existing configurations. If `LogsTargetRoleArn` is set, the `logs` section carries `credentials` with `role_arn`.
4. It checks the result. If the apply fails, it withdraws only its own configuration. In `replace` mode, it restores the backup.

## Generated template and source

SSM limits the content of a document to 64 KB, and the commented source is about 117 KB. So the template exists in two forms:

| File | Use |
|---|---|
| `ai-log-analyst-cw-agent-ssm-windows.yaml` | Generated from the source. Deploy this file. Never edit it by hand |
| `source/ai-log-analyst-cw-agent-ssm-windows.src.yaml` | The commented source. Read and edit this file. Never deploy it |
| `source/build-windows-template.py`, `source/windows_template_common.py` | The build and its shared helpers |
| `source/strip-ps-comments.ps1` | The comment stripper that the build calls. It uses the PowerShell tokenizer |
| `source/check-ps-equivalence.ps1` | The independent check that the stripped script is equivalent to the source |
| `source/requirements.txt` | The build dependency, PyYAML 6.0.3, pinned by version and by the SHA-256 hash of each of its files |

The build removes comments, indentation and blank lines from the embedded PowerShell, and shortens the parameter descriptions. It uses the PowerShell tokenizer, with no text patterns, and changes nothing else. Before it writes the file, it proves two things. The stripped script is token-for-token equivalent to the source, and the result fits with at least 2,048 bytes to spare.

## Rebuild the template

You need Windows with Windows PowerShell 5.1 and Python 3. Run the following commands from this folder:

```powershell
pip install --require-hashes -r source/requirements.txt
python source/build-windows-template.py            # rebuild the deployable template from the source
python source/build-windows-template.py --check    # confirm that the deployable template matches the source
```

The header of the deployable template records the SHA-256 hash of its source. Run `--check` before a merge request. It fails if the source changed without a rebuild, or if someone edited the deployable template by hand.
