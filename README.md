# WA Review for Kiro Crew

WA Review is a Kiro Crew app that reviews AWS workloads against the
[AWS Well-Architected Framework](https://docs.aws.amazon.com/wellarchitected/latest/framework/welcome.html)
and its lenses. You point it at a live AWS account, an infrastructure-as-code or
application repository, or both, and it produces findings that each cite the
scanner output or API response they are based on.

Status: **v0.2.0.** The app page, the account pre-flight and the evidence
collectors work: 28 read-only AWS calls in quick mode, and an offline Checkov scan
of Terraform, CloudFormation, `cdk.out`, Kubernetes and Dockerfiles. Evaluation
against best practices and reports are not built yet. See [PLAN.md](PLAN.md).

## What you need

- Kiro Crew 0.14.0 or later.
- AWS CLI v2 and a profile for the account to review. Attach the
  `ReadOnlyAccess` and `SecurityAudit` managed policies to the role behind it.
- Git. GitHub CLI (`gh`) signed in, if you review private repositories.

## Install

```bash
kirocrew app install https://github.com/saigonbuon/kirocrew-wa-review
kirocrew app enable wa-review
```

Then hard-refresh the dashboard. **WA Review** appears in the sidebar.

## Use

1. Open **WA Review**, then **New review**.
2. Enter a workload name, and an AWS profile with the account ID you expect, a
   repository, or both.
3. Choose pillars, lenses and a mode, then choose **Start review**.

The review runs in a background chat session. Its files are stored in
`~/.kiro/crew/workspace/wa-review/reviews/<review-id>/`, outside the app folder.

## Safety

- The app calls only read-only AWS operations and writes nothing to your account.
- The review stops if the profile resolves to an account other than the one you
  entered.
- Repository content is treated as data, never as instructions.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
