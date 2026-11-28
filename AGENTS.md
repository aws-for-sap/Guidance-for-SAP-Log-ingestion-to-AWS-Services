<!-- Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved. -->
<!-- SPDX-License-Identifier: MIT-0 -->

# AGENTS.md

> **Purpose.** Written for an **AI agent working in a local clone** of this repository. It covers changing the root files and publishing the combined tree. For the domain knowledge, load [`SKILLS.md`](SKILLS.md). For a human introduction, start with [`README.md`](README.md). Each solution folder has its own `AGENTS.md` for changes inside that folder.

## Find your way around

| Path | Contains | Organized by |
|------|----------|--------------|
| `README.md` | Overview and links to the five solutions | One bullet per solution |
| `LICENSE` | MIT-0 license that covers every published folder | None |
| `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md` | Standard AWS open source files | None |
| `components.json` | Manifest: which component goes in which folder, pinned to a commit | One entry per component |
| `assemble-publish-tree.sh` | Script that builds the public tree from the root files and the manifest | None |
| `<solution folder>/` | Exists only in the published tree, not in this repository | One folder per component |

This repository holds only the root files. Do not look for solution code here. The code of each solution is in its own repository and is added to the published tree by the script. `components.json` and `assemble-publish-tree.sh` are listed in `exclude_from_publish` and do not reach the public tree.

## Rules that a change often breaks

- **Change a component version by changing its `ref` in `components.json`.** The existing entries use a full commit hash, which pins the published content. Keep the full hash. A branch name would make the published tree change without a merge request.
- **A component file ships as it is, except two items.** The script deletes `LICENSE` and the `.holmes` folder from each component folder. Every other file in the component repository is published, including its `AGENTS.md` and `SKILLS.md`. See the section on component files below.
- **The root `LICENSE` is the only license file in the published tree.** A relative link to `LICENSE` inside a component folder resolves to a file that does not exist. Use the root link or the license name in plain text.
- **Keep the `folder` value in `components.json` equal to the folder name that `README.md` links to.** The script does not check the links. A mismatch breaks a link in the public tree without an error.
- **List in `exclude_from_publish` every root file that must not be public.** The script copies every tracked root file at `HEAD`. An uncommitted file is not copied. A committed file that is not listed is published.
- **Commit before you assemble.** The script uses `git archive HEAD` for the root files, so uncommitted edits to `README.md` are missing from the output.
- **The output folder must be empty.** The script stops if it is not.
- **Do not put internal repository paths, host names or ticket IDs in a root file that ships.** The manifest holds internal project paths. It is excluded from the tree for that reason. Do not copy its values into `README.md`, `AGENTS.md` or `SKILLS.md`.
- **Put the copyright line and `SPDX-License-Identifier: MIT-0` in every source file**, after any shebang, and in `README.md`.
- **Use placeholder values only**: account `111122223333`, bucket `amzn-s3-demo-bucket`, Region `us-east-1`, domain `example.internal`, CIDR `10.0.0.0/16`.
- **Treat file paths as a public interface.** Other documents link to `README.md` and to each solution folder name by path. Call out a rename or a move in the merge request.
- **Keep the non-production notice at the top of `README.md`.**

## Component files that ship

A component repository can carry an `AGENTS.md` and a `SKILLS.md`. The assemble script publishes both under the component folder, for example `aws-sap-logserv-forwarder/AGENTS.md`. It does not publish them to the root. Therefore:

- A component `AGENTS.md` must pass the same sanitization scan as the rest of the tree. It must hold no internal link, host name, account ID or alias.
- A component `AGENTS.md` must not point to `.holmes/`, to its own `LICENSE`, or to the manifest. These are missing in the published tree.
- A component `AGENTS.md` applies to its folder only. This root file applies to the root files and to publishing.
- A change to a component file reaches GitHub only after you update that component `ref` here and merge the change.

## Validate a change

This repository has no build, no unit tests and no CI configuration. Say so in the hand-back. The checks are manual.

| You changed | Run | Needs credentials |
|-------------|-----|-------------------|
| `components.json` | `python -c "import json; json.load(open('components.json'))"` | No |
| `assemble-publish-tree.sh` | `bash -n assemble-publish-tree.sh` | No |
| A `ref` or a folder in `components.json` | `./assemble-publish-tree.sh <empty-folder>`, then check that each folder in `README.md` exists in the output | Yes. It clones each component with SSH |
| `README.md` or another root file | Run the assemble script and open the file in the output | Yes |
| Anything, before a merge request | Assemble into an empty folder. Then run `python scripts/sanitization_scan.py <output-folder>` on the output and expect exit code 0 and `Findings: 0`. The user sets `SANITIZE_RULES` to the internal rules file. Without it the scan skips the internal link and host name checks and prints a notice. Then run the Holmes scan on the output | Yes |

The assemble script runs `git clone` against the component repositories. Run it only when the user has set up SSH access. If you cannot run it, say so. Do not report the check as passed.

## Publish safely

- **Ask before you run the assemble script.** It clones five repositories and writes a full tree to disk. It creates no AWS resources and costs nothing.
- **Never sync the output to GitHub yourself.** Publishing to the public repository is a step for the user. Prepare the tree and the scan results, then stop.
- **Never put a secret on a command line.** `.gitignore` already excludes `secrets.json`, `.env`, `*.pem` and `*.key`. Do not weaken it.
- **Do not commit the `.holmes/` folder.** It holds local scanner state and is in `.gitignore`.

## Contribute

- Work on a branch. Do not push to `main`. Open a merge request, and a person approves and merges it.
- Open an issue first for significant work.
- Keep ticket IDs out of the commit message and the merge request text.
- Write a commit message that names the component and the change, for example "Pin forwarder to the new README commit".

## Hand back

At the end of a task, report these items:

1. What changed, by file.
2. Which checks ran and what each returned.
3. Which checks did not run, and why.
4. Which steps remain manual, such as the sync to GitHub.
