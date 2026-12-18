# Handoff notes

Written on 2026-12-18 so that work can continue in a new chat session without the
conversation that built v0.6.0. Read this file and [PLAN.md](../PLAN.md) first.

## State on 2026-12-18

- `main` holds v0.6.0. The code arrived through
  [PR #1](https://github.com/saigonbuon/kirocrew-wa-review/pull/1) (M2) and
  [PR #2](https://github.com/saigonbuon/kirocrew-wa-review/pull/2) (M3 to M6).
- CI runs the offline tests on GitHub Actions, Ubuntu, Python 3.10 and 3.13.
- The app is installed on the author's gateway as version 0.6.0, status disabled.
- No review has run against a real AWS account. No review data exists yet.

## Decisions already made

| Topic | Decision |
|---|---|
| Ownership | Public repository on the personal GitHub account `saigonbuon`. Not a company project. |
| Language | Everything in English: code, docs, reports, issue text. |
| Branding | No company name or logo in the repository or in reports. |
| AWS access | Read-only. The app never writes to an AWS account. |
| Well-Architected optimization | Not the core. It needs Business+ support and an upload to S3, and covers only the Framework lens. A later connector may read existing recommendations. |
| Review procedure | The upstream `aws-well-architected-review` skill, pinned to commit `c31bf85f757e` and hash-checked. |
| Prowler | Deferred. Version 5.55.0 maps only Security and Reliability to Well-Architected, and it needs more RAM than the author's host has free. |
| GitHub issues | Draft queue by default. Direct posting is chosen per review. |

## Open items, in order

1. **Enable the app.** A person must do this: **Apps**, then **Library**, the WA
   Review card's menu, **Details**, **Enable**, and trust the app. The gateway
   refuses to enable a third-party app on an agent's request.
2. **Look at the page.** Only HEAD requests for the page and icon were checked
   (both 200). Nobody has seen the page render yet.
3. **First real review.** Needs an AWS profile whose role has `ReadOnlyAccess` and
   `SecurityAudit`, plus the account ID it should resolve to. Run quick mode on one
   or two pillars first. Record credits used and wall time in
   [PLAN.md](../PLAN.md) section 6.
4. **Measure false positives** of the application scan on a real repository.
5. **Later:** the Prowler collector, and the read-only Well-Architected
   optimization connector.
6. **Git history.** Two things in the history were not rewritten:
   - Commit `d6e3ae2` contains an earlier non-English draft of PLAN.md, replaced
     in `9972ec5`.
   - The merges `2bfe1fb`, `9972ec5` and `e54a181`, and the merge of this fix,
     carry the account's primary email instead of the GitHub noreply address.

   One history rewrite and a force push to `main` fixes both.

## Working rules carried over

- Report numbers from a fresh run, not from notes. Rerun the tests before quoting a
  test count.
- Change code on a branch, open a PR, wait for CI, then merge pinned to the commit
  CI tested: `gh pr merge <n> --squash --match-head-commit <sha>`.
- The repository is public. Before every push, scan the tracked files and the new
  commits for keys, account IDs, emails, machine paths and company names. Values in
  tests must be made up (reserved example domains, sample account IDs).
- Commit as `saigonbuon` with the GitHub noreply address. The clone sets this in
  its local git config, because the machine's global identity is a different
  account.
- Merges done by GitHub do not use that address. Measured on 2026-12-18: a squash
  merge puts the account's primary email in the author field, a rebase merge puts
  it in the committer field, and `gh pr merge --author-email <noreply address>` is
  refused with `Invalid email address`. The fix is the account setting **Keep my
  email addresses private** (GitHub, **Settings**, **Emails**). Until it is on,
  every merge to `main` adds one more commit with that email.
- On a host with little free RAM, use quick mode and run scanners one at a time.
- On Windows the gateway has no in-place app update: uninstall, then install again.
  Review data under `~/.kiro/crew/workspace/wa-review/` is kept.

## Prompt for a new session

```text
Continue work on the WA Review Kiro Crew app in ~/.kiro/crew/workspace/wa-review-app
(GitHub: saigonbuon/kirocrew-wa-review). Read docs/handoff.md and PLAN.md first,
then check that the local clone matches origin/main. Start with open item 3, the
first real review, using the AWS profile and account ID I give you.
```
