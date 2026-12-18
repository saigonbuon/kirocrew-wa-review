# Plan: WA Review, a Kiro Crew app

Status on 2026-12-16: milestones M0 to M6 are built. A run against a real AWS account
is still to do. Decisions and open items for the next session are in
[docs/handoff.md](docs/handoff.md).

## 1. Goal

A standalone, public Kiro Crew app that:

1. Reads a live AWS account through a chosen AWS profile, read-only.
2. Reads a repository: a GitHub URL or a local folder.
3. Reviews IaC repositories, application repositories, and the repository against
   the account (drift).
4. Uses the six Well-Architected pillars plus any lens from the Lens Catalog.
5. Delivers a page in Kiro Crew, Markdown, HTML, Word and PDF reports, and GitHub
   issues in two modes: a draft queue that needs approval, or direct posting.

Out of scope: any write to AWS. The app creates no Well-Architected Tool workload,
uploads nothing to S3, and does no automatic remediation.

## 2. Research findings

### 2.1 AWS Well-Architected optimization

AWS announced this AI service from AWS Support on 2026-12-02. It analyses AWS
environments continuously and reviews IaC templates.
([What is Well-Architected optimization](https://docs.aws.amazon.com/wellarchitected/latest/userguide/optimization.html))

- Available only with Business+, Enterprise On-Ramp, Enterprise or Unified
  Operations support.
- IaC review through `StartAgentRecommendationGeneration --types ARCHITECTURE`:
  Framework lens only, four pillars, five reviews a day per profile, and the
  template must be in S3 in the profile's Region.
  ([Conducting architecture reviews](https://docs.aws.amazon.com/wellarchitected/latest/userguide/optimization-architecture-reviews.html))
- AWS CLI 2.32.8 does not have the command yet.

Decision: this service is not the core of the app. Many accounts lack the support
plan. It needs an upload to S3, which is a write. It supports only the Framework
lens. It stays a possible later connector that only reads existing recommendations.

### 2.2 The review procedure: `aws-well-architected-review`

- Source: [Agent Toolkit for AWS](https://github.com/aws/agent-toolkit-for-aws),
  Apache-2.0.
- Reads the Framework and lenses live from AWS docs. It offers full, quick,
  pillar-scoped and lens modes, an evidence ledger, an Eisenhower remediation plan
  and a JSON output schema.
- It is a procedure only, with no runnable code. So the app supplies the evidence,
  the checks, the reports and the UI.
- The app pins it to commit `c31bf85f757e` and checks the git blob hash of each of
  its 13 files.

### 2.3 Evidence tools

| Tool | Use in the app | License |
|---|---|---|
| AWS CLI, read-only | account evidence, 30 fixed calls | n/a |
| [Checkov](https://github.com/bridgecrewio/checkov) | IaC and secrets, offline | Apache-2.0 |
| [Prowler](https://github.com/prowler-cloud/prowler) | not used yet: version 5.55.0 maps only Security and Reliability to Well-Architected | Apache-2.0 |
| [WA IaC Analyzer](https://github.com/aws-samples/well-architected-iac-analyzer) | not used: needs its own deployed stack, security fixes only | MIT-0 |

### 2.4 Best practice ID index

The app reads `toc-contents.json` of each AWS docs guide. Measured on 2026-12-16:

- Framework: 261 best practice IDs. COST 33, FND 45, OPS 28, PERF 26, REL 63,
  SEC 52, SUS 14.
- Generative AI lens: 51. Machine Learning lens: 105. Responsible AI lens: 98.
- The other lens guides checked (Serverless, Container Build, SaaS, Data Analytics,
  Financial Services, DevOps, IoT, Healthcare, Migration, SAP, Government) carry no
  IDs in their table of contents. Their finding IDs are reported as unverified.

## 3. Architecture

```
app.json              manifest
ui/index.mjs          page: Reviews, New review, Review detail (Findings, Report, GitHub, Session)
skills/wa-review/     the procedure the review session follows
collectors/
  run.py              command line for every deterministic step
  aws_readonly.py     fixed read-only AWS calls, allowlist and denylist
  iac_scan.py         Checkov offline
  app_scan.py         application code heuristics and secrets
  drift.py            repository vs CloudFormation, Terraform state, account inventory
  corpus.py           live best practice ID index
  upstream.py         pinned upstream skill, hash-checked
  findings.py         checks on the evaluation output, merge into review.json
  render.py           Markdown, HTML, Word, PDF
  github.py           issue drafts, approval, posting, bulk close
  redact.py           account IDs, ARNs, emails, IPs, keys
tests/                offline tests with AWS CLI and GitHub CLI shims
```

Review data lives in `~/.kiro/crew/workspace/wa-review/reviews/<review-id>/`.

## 4. Safety

- AWS: operation names must match a read-only pattern, and a denylist refuses reads
  that return secret values or object data. `--profile` and `--region` are always
  passed. Credential files are never read.
- Repository: treated as untrusted data and never executed.
- Findings: every finding must cite an existing evidence file or repository line,
  and a best practice ID that exists in the live index.
- GitHub: off unless a target repository is set. Drafts need approval unless the
  review was started with "post directly". Issue text is redacted.

## 5. Milestones

| Milestone | Content | How it was checked |
|---|---|---|
| M0 done | Measure the environment | [docs/env.md](docs/env.md) |
| M1 done | Manifest, page, skill, install | asset HEAD requests return 200 |
| M2 done | AWS collector, IaC scan, review.json | AWS shim log is empty during the IaC scan; 25 failed and 17 passed Checkov checks on the fixture, matched by an independent count |
| M3 done | Evaluation with the pinned skill, ingest checks, Markdown and HTML | tests reject invented IDs, missing evidence, lines past the end of a file and invalid enums |
| M4 done | Drift, application scan, Word, PDF | drift test maps a stack and flags 2 possibly unmanaged functions; PDF of 3 pages printed in 2 seconds |
| M5 done | GitHub draft queue, direct mode, bulk close | GitHub shim: nothing posted before approval, posting is idempotent, close-all closes only what was posted |
| M6 done | README, license, security policy, CI, PII scan, public | scans of every tracked file and of the full git history |
| Next | Real-account run; measure credits per quick and full review | needs a read-only profile |
| Later | Prowler collector; Well-Architected optimization connector | needs more RAM; needs a Business+ account |

## 6. Risks and unknowns

- Credits per review are not measured yet. A full review reads 200 or more pages.
- The application heuristics are regular expressions and produce false positives.
  The skill tells the evaluator to open each line before citing it.
- Accounts on Basic or Developer support get `SubscriptionRequiredException` from
  Trusted Advisor. This is recorded as evidence, not retried.
- Drift matching uses logical IDs and resource types. A renamed logical ID shows as
  one resource only in the stack and one only in the repository.
