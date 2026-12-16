"""WA Review command line: the steps the wa-review skill runs, as deterministic commands.

    python run.py init        --request request.json
    python run.py preflight   --id <review-id>
    python run.py repo        --id <review-id>          clone a GitHub URL, record the commit SHA
    python run.py collect     --id <review-id> [--include-cost]
    python run.py iac         --id <review-id> [--repo PATH]
    python run.py app         --id <review-id>          application code scan
    python run.py drift       --id <review-id>          repository vs account
    python run.py summarize   --id <review-id>          evidence inventory into review.json
    python run.py fetch-skill                           pinned upstream review skill, hash-checked
    python run.py ingest      --id <review-id>          validate and merge the evaluation JSON
    python run.py render      --id <review-id> [--pdf] [--redact-accounts]
    python run.py github      --id <review-id> draft|approve|post|close-all [...]

Each command prints one line `STATUS: <word> <detail>` last, and exits 0 on success,
2 when the review must stop (wrong account, invalid input, failed check), 1 on an
unexpected error.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app_scan  # noqa: E402
import aws_readonly  # noqa: E402
import drift  # noqa: E402
import findings  # noqa: E402
import github  # noqa: E402
import iac_scan  # noqa: E402
import render  # noqa: E402
import upstream  # noqa: E402
from common import PILLARS, Ledger, evidence_dir, now_iso, read_json, review_dir, update_state, write_json  # noqa: E402

GITHUB_URL = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?(\.git)?/?$")


def status(word: str, detail: str = "", code: int = 0) -> int:
    print(f"STATUS: {word} {detail}".rstrip())
    return code


def load_request(review_id: str) -> dict:
    req = read_json(review_dir(review_id) / "request.json")
    if not req:
        raise SystemExit(status("invalid", f"no request.json for {review_id}", 2))
    return req


def cmd_init(args) -> int:
    req = json.loads(Path(args.request).read_text(encoding="utf-8")) if args.request != "-" else json.load(sys.stdin)
    rid = req.get("id", "")
    try:
        d = review_dir(rid)
    except ValueError as exc:
        return status("invalid", str(exc), 2)
    aws = req.get("aws")
    if aws and not str(aws.get("expectedAccountId", "")).isdigit():
        return status("invalid", "aws.expectedAccountId must be 12 digits", 2)
    if not aws and not req.get("repo"):
        return status("invalid", "request needs aws, repo, or both", 2)
    unknown = [p for p in req.get("pillars", []) if p not in PILLARS]
    if unknown:
        return status("invalid", f"unknown pillars: {unknown}", 2)
    gh = req.get("github")
    if gh:
        if not github.REPO.match(str(gh.get("repo", ""))):
            return status("invalid", "github.repo must be owner/name", 2)
        if gh.get("mode", "draft") not in ("draft", "direct"):
            return status("invalid", "github.mode must be draft or direct", 2)
    repo = req.get("repo")
    if repo and not (GITHUB_URL.match(repo) or Path(repo).is_dir()):
        return status("invalid", "repo must be https://github.com/owner/name or an existing local folder", 2)
    evidence_dir(rid).mkdir(parents=True, exist_ok=True)
    write_json(d / "request.json", req)
    update_state(rid, workload=req.get("workload"), mode=req.get("mode", "quick"), repo=req.get("repo"),
                 status="started", step="init", message="Review created.", createdAt=now_iso())
    return status("ok", str(d))


def cmd_preflight(args) -> int:
    req = load_request(args.id)
    aws = req.get("aws")
    if not aws:
        update_state(args.id, step="preflight", message="No AWS account in this review; preflight skipped.")
        return status("skipped", "no aws in request")
    argv = [*aws_readonly.aws_command(), "sts", "get-caller-identity",
            "--profile", aws["profile"], "--region", aws["region"], "--output", "json"]
    proc = aws_readonly.run_aws(argv)
    body = None
    try:
        body = json.loads(proc.stdout) if proc.stdout.strip() else None
    except json.JSONDecodeError:
        pass
    write_json(evidence_dir(args.id) / "sts-get-caller-identity.json",
               {"exitCode": proc.returncode, "response": body, "error": proc.stderr.strip()[-1000:] or None})
    Ledger(args.id).add({"id": "sts-get-caller-identity", "file": "evidence/sts-get-caller-identity.json",
                         "source": "aws-cli", "command": "aws sts get-caller-identity", "pillars": [],
                         "status": "ok" if proc.returncode == 0 else "error"})
    if proc.returncode != 0 or not body:
        msg = "Could not read the caller identity for profile " + aws["profile"] + "."
        update_state(args.id, status="preflight-failed", step="preflight", message=msg)
        return status("stop", "sts call failed", 2)
    if body.get("Account") != aws["expectedAccountId"]:
        msg = (f"Profile {aws['profile']} resolves to account {body.get('Account')}, "
               f"not the expected {aws['expectedAccountId']}. Review stopped.")
        update_state(args.id, status="preflight-failed", step="preflight", message=msg)
        return status("stop", "account mismatch", 2)
    update_state(args.id, accountId=body["Account"], callerArn=body.get("Arn"), step="preflight",
                 message="Account confirmed.")
    return status("ok", body["Account"])


def cmd_collect(args) -> int:
    req = load_request(args.id)
    aws = req.get("aws")
    state = read_json(review_dir(args.id) / "state.json", {}) or {}
    if not aws:
        return status("skipped", "no aws in request")
    if state.get("accountId") != aws["expectedAccountId"]:
        return status("stop", "preflight has not confirmed the account", 2)
    update_state(args.id, status="collecting", step="collect-aws", message="Reading the account (read-only).")
    res = aws_readonly.collect(args.id, aws["profile"], aws["region"], req.get("mode", "quick"), args.include_cost)
    update_state(args.id, step="collect-aws",
                 message=f"AWS calls: {res.ok} ok, {res.failed} failed, {len(res.skipped)} skipped.")
    return status("ok", f"ran={res.ran} ok={res.ok} failed={res.failed} skipped={len(res.skipped)}")


def cmd_iac(args) -> int:
    req = load_request(args.id)
    path = Path(args.repo).resolve() if args.repo else repo_path(args.id, req)
    if not req.get("repo") and not args.repo:
        return status("skipped", "no repo in request")
    if not path or not path.is_dir():
        return status("stop", "repository folder not found; run `repo` first", 2)
    update_state(args.id, status="collecting", step="collect-iac", message="Scanning IaC with Checkov (offline).")
    summary = iac_scan.scan(args.id, path)
    update_state(args.id, step="collect-iac",
                 message=f"IaC: {summary['failed']} failed checks, {summary['passed']} passed. {summary['note'] or ''}".strip())
    return status("ok", f"frameworks={','.join(summary['frameworks']) or '-'} failed={summary['failed']} passed={summary['passed']}")


def repo_path(review_id: str, req: dict) -> Path | None:
    repo = req.get("repo")
    if not repo:
        return None
    if Path(repo).is_dir():
        return Path(repo).resolve()
    cloned = review_dir(review_id) / "repo"
    return cloned if cloned.is_dir() else None


def cmd_repo(args) -> int:
    req = load_request(args.id)
    repo = req.get("repo")
    if not repo:
        return status("skipped", "no repo in request")
    path = Path(repo)
    if not path.is_dir():
        path = review_dir(args.id) / "repo"
        if not path.is_dir():
            update_state(args.id, step="repo", message="Cloning the repository.")
            proc = subprocess.run(["git", "-c", "protocol.file.allow=never", "clone", "--filter=blob:none", "--depth", "1",
                                   "--no-recurse-submodules", repo, str(path)], capture_output=True, text=True, timeout=600)
            if proc.returncode != 0:
                proc = subprocess.run(["gh", "repo", "clone", repo, str(path), "--", "--depth", "1"],
                                      capture_output=True, text=True, timeout=600)
            if proc.returncode != 0:
                update_state(args.id, status="failed", step="repo", message="Could not clone the repository.")
                return status("stop", "clone failed: " + proc.stderr.strip()[-200:], 2)
    sha = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    update_state(args.id, repoPath=str(path), repoSha=sha or None, step="repo", message="Repository ready.")
    return status("ok", f"{path} {sha[:12]}".strip())


def cmd_app(args) -> int:
    req = load_request(args.id)
    path = repo_path(args.id, req)
    if not path:
        return status("skipped", "no repository")
    update_state(args.id, status="collecting", step="collect-app", message="Scanning application code (offline).")
    res = app_scan.scan(args.id, path, run_secrets=not args.no_secrets)
    langs = ",".join(f"{k}:{v}" for k, v in list(res["languages"].items())[:4]) or "-"
    return status("ok", f"languages={langs} rules={sum(res['rules'].values())} secrets={res['secrets']}")


def cmd_drift(args) -> int:
    req = load_request(args.id)
    path = repo_path(args.id, req)
    aws = req.get("aws")
    if not path or not aws:
        return status("skipped", "drift needs both a repository and an AWS account")
    state = read_json(review_dir(args.id) / "state.json", {}) or {}
    if state.get("accountId") != aws["expectedAccountId"]:
        return status("stop", "preflight has not confirmed the account", 2)
    update_state(args.id, status="collecting", step="collect-drift", message="Comparing the repository with the account.")
    res = drift.collect(args.id, path, aws["profile"], aws["region"])
    return status("ok", f"stacks={res['stacks']} mapped={res['stacksMapped']} drifted={len(res['stacksDrifted'])}")


def cmd_fetch_skill(args) -> int:
    man = upstream.ensure()
    return status("ok", f"{man['path']} commit={man['commit'][:12]} files={len(man['files'])}")


def cmd_ingest(args) -> int:
    req = load_request(args.id)
    res = findings.ingest(args.id, repo_path(args.id, req))
    if not res["ok"]:
        update_state(args.id, step="ingest", message=f"Evaluation output failed {len(res['errors'])} checks; see checks.json.")
        for err in res["errors"][:20]:
            print("ERROR:", err)
        return status("stop", f"errors={len(res['errors'])}", 2)
    for w in res["warnings"]:
        print("WARNING:", w)
    update_state(args.id, status="evaluating", step="ingest", counts=res["counts"],
                 message=f"{res['findings']} findings checked: {res['counts']['HRI']} high risk, {res['counts']['MRI']} medium risk.")
    return status("ok", f"findings={res['findings']} HRI={res['counts']['HRI']} MRI={res['counts']['MRI']} ledger={res['ledgerRows']}")


def cmd_render(args) -> int:
    formats = ("md", "html", "docx") + (("pdf",) if args.pdf else ())
    res = render.render(args.id, formats, redact_accounts=args.redact_accounts)
    for note in res["notes"]:
        print("NOTE:", note)
    review = read_json(review_dir(args.id) / "review.json", {}) or {}
    update_state(args.id, status="done", step="render", reportPath=res["written"].get("html"), reports=res["written"],
                 counts=review.get("counts") or {"HRI": 0, "MRI": 0},
                 message="Report ready." if review.get("evaluatedAt") else "Evidence-only report ready (not evaluated).")
    return status("ok", " ".join(f"{k}={Path(v).name}" for k, v in res["written"].items()))


def cmd_github(args) -> int:
    req = load_request(args.id)
    if args.action == "draft":
        res = github.cmd_draft(args.id)
        return status("ok", f"drafts added={res['added']} total={res['total']}")
    if args.action == "approve":
        nums = None if args.all else [int(x) for x in (args.n or "").split(",") if x.strip()]
        res = github.cmd_approve(args.id, nums)
        return status("ok", f"approved={res['approved']}")
    repo = args.repo or (req.get("github") or {}).get("repo")
    if args.action == "post":
        if not repo:
            return status("stop", "no target repository: set github.repo in the request or pass --repo", 2)
        try:
            res = github.cmd_post(args.id, repo, direct=args.direct)
        except PermissionError as exc:
            return status("stop", str(exc), 2)
        update_state(args.id, step="github", message=f"GitHub: {res['posted']} issues created in {repo}.")
        return status("ok" if not res["failed"] else "partial", f"posted={res['posted']} failed={len(res['failed'])}")
    res = github.cmd_close_all(args.id)
    update_state(args.id, step="github", message=f"GitHub: {res['closed']} issues closed.")
    return status("ok" if not res["failed"] else "partial", f"closed={res['closed']} failed={len(res['failed'])}")


def cmd_summarize(args) -> int:
    """Write review.json with the evidence inventory. Findings are added by the evaluation step (M3)."""
    req = load_request(args.id)
    ledger = Ledger(args.id).rows
    by_pillar = {p: {"evidence": 0, "aws": 0, "iacFailed": 0} for p in PILLARS}
    for row in ledger:
        for p in row.get("pillars", []):
            if p in by_pillar:
                by_pillar[p]["evidence"] += 1
                by_pillar[p]["aws"] += row.get("source") == "aws-cli" and row.get("status") == "ok"
    iac = read_json(evidence_dir(args.id) / "iac-checkov.json", {}) or {}
    for p, n in (iac.get("summary", {}).get("byPillar", {}) or {}).items():
        if p in by_pillar:
            by_pillar[p]["iacFailed"] = n
    selected = req.get("pillars") or list(PILLARS)
    previous = read_json(review_dir(args.id) / "review.json", {}) or {}
    review = {
        **previous,
        "schemaVersion": previous.get("schemaVersion", "0.2"),
        "id": args.id, "workload": req.get("workload"), "mode": req.get("mode", "quick"),
        "lenses": ["Well-Architected Framework", *req.get("lenses", [])],
        "pillars": selected, "generatedAt": now_iso(),
        "evidence": ledger, "coverage": {p: by_pillar[p] for p in selected},
        "findings": previous.get("findings", []), "counts": previous.get("counts", {"HRI": 0, "MRI": 0}),
        "notAssessed": [p for p in selected if by_pillar[p]["evidence"] == 0],
    }
    size = write_json(review_dir(args.id) / "review.json", review)
    update_state(args.id, status="collected", step="summarize", counts=review["counts"],
                 message=f"Evidence collected: {len(ledger)} files. Next: evaluation.")
    return status("ok", f"evidence={len(ledger)} bytes={size} notAssessed={len(review['notAssessed'])}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wa-review")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, with_id=True):
        p = sub.add_parser(name)
        if with_id:
            p.add_argument("--id", required=True)
        p.set_defaults(fn=fn)
        return p

    add("init", cmd_init, with_id=False).add_argument("--request", required=True)
    add("preflight", cmd_preflight)
    add("repo", cmd_repo)
    add("collect", cmd_collect).add_argument("--include-cost", action="store_true")
    add("iac", cmd_iac).add_argument("--repo")
    add("app", cmd_app).add_argument("--no-secrets", action="store_true")
    add("drift", cmd_drift)
    add("summarize", cmd_summarize)
    add("fetch-skill", cmd_fetch_skill, with_id=False)
    add("ingest", cmd_ingest)
    p = add("render", cmd_render)
    p.add_argument("--pdf", action="store_true")
    p.add_argument("--redact-accounts", action="store_true")
    p = add("github", cmd_github)
    p.add_argument("action", choices=["draft", "approve", "post", "close-all"])
    p.add_argument("--n", help="comma-separated draft numbers for approve")
    p.add_argument("--all", action="store_true", help="approve every draft")
    p.add_argument("--repo", help="owner/name; defaults to github.repo in the request")
    p.add_argument("--direct", action="store_true", help="post drafts without approval (request must allow it)")
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception as exc:  # noqa: BLE001
        return status("error", f"{type(exc).__name__}: {exc}", 1)


if __name__ == "__main__":
    sys.exit(main())
