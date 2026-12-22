# Contributing Guidelines

Thank you for your interest in contributing to our project. Whether it's a bug report, new feature, correction, or additional
documentation, we greatly value feedback and contributions from our community.

Please read through this document before submitting any issues or pull requests to ensure we have all the necessary
information to effectively respond to your bug report or contribution.


## Reporting Bugs/Feature Requests

We welcome you to use the GitHub issue tracker to report bugs or suggest features.

When filing an issue, please check existing open, or recently closed, issues to make sure somebody else hasn't already
reported the issue. Please try to include as much information as you can. Details like these are incredibly useful:

* A reproducible test case or series of steps
* The version of our code being used
* Any modifications you've made relevant to the bug
* Anything unusual about your environment or deployment


## Contributing via Pull Requests
Contributions via pull requests are much appreciated. Before sending us a pull request, please ensure that:

1. You are working against the latest source on the *main* branch.
2. You check existing open, and recently merged, pull requests to make sure someone else hasn't addressed the problem already.
3. You open an issue to discuss any significant work - we would hate for your time to be wasted.

To send us a pull request, please:

1. Fork the repository.
2. Modify the source; please focus on the specific change you are contributing. If you also reformat all the code, it will be hard for us to focus on your change.
3. Ensure local tests pass.
4. Commit to your fork using clear commit messages.
5. Send us a pull request, answering any default questions in the pull request interface.
6. Pay attention to any automated CI failures reported in the pull request, and stay involved in the conversation.

GitHub provides additional document on [forking a repository](https://help.github.com/articles/fork-a-repo/) and
[creating a pull request](https://help.github.com/articles/creating-a-pull-request/).


## Rules for changes in this repository

This repository has one folder for each component, and root files that describe all of them. Each component folder can have its own `AGENTS.md` with rules for that component. Read it before you change anything in that folder.

For every change, follow these rules:

* Keep the folder names that the root `README.md` links to. If you rename or move a folder, say so in the pull request.
* Use the root `LICENSE` as the only license file. Do not add a `LICENSE` file inside a component folder.
* Add the MIT-0 license header to each new source file, after any shebang. The header is the Amazon copyright line and `SPDX-License-Identifier: MIT-0`.
* Use placeholder values only: the example account IDs in the table in `README.md`, bucket `amzn-s3-demo-bucket`, Region `us-east-1`, domain `example.internal`, and CIDR `10.0.0.0/16`.
* Each component uses its own example VPC range (`10.20.0.0/16`, `10.30.0.0/16`, `10.31.0.0/16`), so that the examples do not overlap when you deploy several components in one account.
* Keep the non-production notice at the top of the root `README.md`.
* Do not commit secrets. The `.gitignore` file excludes `secrets.json`, `.env`, `*.pem`, and `*.key`. Do not weaken it.
* Write a commit message that names the component and the change, for example "Update forwarder README".

The root files have no build, unit tests, or CI configuration. If you change a Markdown file, open each relative link and confirm that the target exists.


## Finding contributions to work on
Looking at the existing issues is a great way to find something to contribute on. As our projects, by default, use the default GitHub issue labels (enhancement/bug/duplicate/help wanted/invalid/question/wontfix), looking at any 'help wanted' issues is a great place to start.


## Code of Conduct
This project has adopted the [Amazon Open Source Code of Conduct](https://aws.github.io/code-of-conduct).
For more information see the [Code of Conduct FAQ](https://aws.github.io/code-of-conduct-faq) or contact
opensource-codeofconduct@amazon.com with any additional questions or comments.


## Security issue notifications
If you discover a potential security issue in this project we ask that you notify AWS/Amazon Security via our [vulnerability reporting page](http://aws.amazon.com/security/vulnerability-reporting/). Please do **not** create a public github issue.


## Licensing

See the [LICENSE](LICENSE) file for our project's licensing. We will ask you to confirm the licensing of your contribution.
