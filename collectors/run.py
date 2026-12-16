"""WA Review command line: the steps the wa-review skill runs, as deterministic commands.

    python run.py init      --request request.json
    python run.py preflight --id <review-id>
    python run.py collect   --id <review-id> [--include-cost]
    python run.py iac       --id <review-id> [--repo PATH]
    python run.py summarize --id <review-id>

Each command prints one line `STATUS: <word> <detail>` last, and exits 0 on success,
2 when the review must stop (wrong account, invalid input), 1 on an unexpected error.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import aws_readonly  # noqa: E402
import iac_scan  # noqa: E402
from common import PILLARS, Ledger, evidence_dir, now_iso, read_json, review_dir, update_state, write_json  # noqa: E402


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
    repo = args.repo or req.get("repo")
    if not repo:
        return status("skipped", "no repo in request")
    path = Path(repo)
    if not path.is_dir():
        path = review_dir(args.id) / "repo"
    if not path.is_dir():
        return status("stop", "repository folder not found; clone it into <review>/repo first", 2)
    update_state(args.id, status="collecting", step="collect-iac", message="Scanning IaC with Checkov (offline).")
    summary = iac_scan.scan(args.id, path)
    update_state(args.id, step="collect-iac",
                 message=f"IaC: {summary['failed']} failed checks, {summary['passed']} passed. {summary['note'] or ''}".strip())
    return status("ok", f"frameworks={','.join(summary['frameworks']) or '-'} failed={summary['failed']} passed={summary['passed']}")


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
    review = {
        "schemaVersion": "0.2",
        "id": args.id, "workload": req.get("workload"), "mode": req.get("mode", "quick"),
        "lenses": ["Well-Architected Framework", *req.get("lenses", [])],
        "pillars": selected, "generatedAt": now_iso(),
        "evidence": ledger, "coverage": {p: by_pillar[p] for p in selected},
        "findings": [], "counts": {"HRI": 0, "MRI": 0},
        "notAssessed": [p for p in selected if by_pillar[p]["evidence"] == 0],
    }
    size = write_json(review_dir(args.id) / "review.json", review)
    update_state(args.id, status="done", step="summarize", counts=review["counts"],
                 reportPath=str(review_dir(args.id) / "review.json"),
                 message=f"Evidence collected: {len(ledger)} files. Evaluation arrives in v0.3.0.")
    return status("ok", f"evidence={len(ledger)} bytes={size} notAssessed={len(review['notAssessed'])}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wa-review")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("--request", required=True); p.set_defaults(fn=cmd_init)
    p = sub.add_parser("preflight"); p.add_argument("--id", required=True); p.set_defaults(fn=cmd_preflight)
    p = sub.add_parser("collect"); p.add_argument("--id", required=True)
    p.add_argument("--include-cost", action="store_true"); p.set_defaults(fn=cmd_collect)
    p = sub.add_parser("iac"); p.add_argument("--id", required=True); p.add_argument("--repo"); p.set_defaults(fn=cmd_iac)
    p = sub.add_parser("summarize"); p.add_argument("--id", required=True); p.set_defaults(fn=cmd_summarize)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception as exc:  # noqa: BLE001
        return status("error", f"{type(exc).__name__}: {exc}", 1)


if __name__ == "__main__":
    sys.exit(main())
