# WA Review for Kiro Crew

WA Review is a [Kiro Crew](https://kiro.dev) app that reviews AWS workloads against the
[AWS Well-Architected Framework](https://docs.aws.amazon.com/wellarchitected/latest/framework/welcome.html)
and its lenses. You point it at a live AWS account, an infrastructure-as-code or
application repository, or both. It collects evidence with read-only API calls and
offline scanners, evaluates the workload with the official AWS review procedure, and
gives you a report and, if you want, GitHub issues. Every finding cites a file you
can open.

Status: **v0.6.0.** Every planned milestone is built and covered by offline tests.
It has not yet been run end to end against a real AWS account. See
[PLAN.md](PLAN.md).

## How a review works

1. **Pre-flight.** `sts get-caller-identity` with your profile. The review stops if
   the profile resolves to an account other than the one you entered.
2. **Evidence.** All steps are offline except the AWS calls, which are read-only:
   - About 28 read-only AWS CLI calls in quick mode (IAM, GuardDuty, Security Hub,
     CloudTrail, Config, EC2, S3, RDS, Backup, CloudWatch, CloudFormation, Lambda,
     Compute Optimizer and more). Full mode adds Trusted Advisor. Cost Explorer is
     opt-in.
   - [Checkov](https://github.com/bridgecrewio/checkov), run offline, on Terraform,
     CloudFormation, `cdk.out`, Kubernetes and Dockerfiles.
   - An application code scan: language census, secrets (Checkov `secrets`),
     missing timeouts and retries, swallowed exceptions, hard-coded Regions,
     dependency manifests without lock files. Each lead comes with `file:line`.
   - A drift check: repository templates matched to CloudFormation stacks, local
     Terraform state, and account resource counts compared with what the
     repository declares.
3. **Evaluation.** The agent follows the
   [aws-well-architected-review](https://github.com/aws/agent-toolkit-for-aws)
   skill from Agent Toolkit for AWS. That skill reads the Framework and lens pages
   live from AWS documentation. The app pins the skill to one commit and checks the
   git hash of each of its 13 files before use.
4. **Checks.** Before the report is written, `ingest` refuses output that cites a
   best practice ID missing from the live AWS docs index, an evidence file that does
   not exist, a line past the end of a file, an invalid severity, status or priority,
   or a remediation item for an unknown finding.
5. **Report.** Markdown, self-contained HTML, Word and PDF (PDF needs Edge or Chrome
   on the gateway host).
6. **GitHub.** Optional. Findings become redacted issue drafts. You approve them on
   the page, or choose "post directly" for that review. "Close all posted" closes
   exactly the issues that review opened.

## What you need

- Kiro Crew 0.14.0 or later.
- Python 3.10 or later and Git on the gateway host.
- AWS CLI v2, with a profile for the account to review. Give the role behind the
  profile the AWS managed policies `ReadOnlyAccess` and `SecurityAudit`.
- Checkov for repository scans: `uv tool install checkov` (or `pipx install checkov`).
- GitHub CLI (`gh`), signed in, for private repositories and for issues.

## Install

```bash
kirocrew app install https://github.com/saigonbuon/kirocrew-wa-review
```

Then open **Apps**, then **Library**, open the WA Review card's menu, choose
**Details**, then **Enable**, and trust the app when asked. Hard-refresh the
dashboard. **WA Review** appears in the sidebar.

## Use

1. Open **WA Review**, then **New review**.
2. Enter a workload name, and an AWS profile with the account ID you expect, a
   repository, or both.
3. Choose pillars, lenses and a mode. Quick mode judges at question level. Full
   mode reads every best practice page and takes about 180 to 240 tool calls for
   all six pillars. Choosing fewer pillars gives a pillar-scoped review.
4. Optionally enter a GitHub repository for issues, then choose **Start review**.

The review runs in a background chat session. Its **Session** tab shows the
conversation. Files are stored in
`~/.kiro/crew/workspace/wa-review/reviews/<review-id>/`, outside the app folder.

## Command line

The deterministic steps are plain commands, usable without the dashboard:

```bash
python collectors/run.py init --request request.json
python collectors/run.py preflight --id wr-20261216-120000
python collectors/run.py collect --id wr-20261216-120000
python collectors/run.py iac --id wr-20261216-120000
python collectors/run.py render --id wr-20261216-120000 --pdf
```

`python collectors/run.py --help` lists every command. Each ends with a
`STATUS: <word> <detail>` line, and exits 0 on success, 2 when the review must stop,
and 1 on an unexpected error.

## Safety

- AWS calls come from a fixed table. Each call passes a read-only check before it
  runs. Reads that return secret values or object data, such as
  `get-secret-value`, `ssm get-parameter` and `s3api get-object`, are refused.
- The drift check never starts CloudFormation drift detection, because that is a
  write.
- Repository content is treated as data. The app never runs the repository's code:
  no installs, builds, `cdk synth` or `terraform init`.
- GitHub issue text is redacted: account IDs, full ARNs, emails, IP addresses and
  keys are removed.
- See [SECURITY.md](SECURITY.md) for how to report a vulnerability.

## Development

```bash
python -m unittest discover -s tests                         # offline, no Checkov
WA_REVIEW_RUN_CHECKOV=1 python -m unittest discover -s tests # also runs Checkov
```

The tests replace the AWS CLI and GitHub CLI with logging shims, so no test reaches
AWS or GitHub.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
