"""IaC evidence collector: detects IaC in a repository and runs Checkov offline.

Never calls AWS and never sends anything to the Prisma Cloud platform: Checkov runs
with --skip-download and without an API key. CDK apps are scanned as cdk.out
templates only when cdk.out already exists; this collector does not run `cdk synth`,
because synth executes the repository's own code.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from common import Ledger, evidence_dir, now_iso, write_json

SKIP_DIRS = {".git", "node_modules", ".terraform", "cdk.out", ".venv", "venv", "__pycache__", "dist", "build"}
TIMEOUT_S = 900

# Checkov ID prefix -> pillar. Checkov has no Well-Architected mapping, so this is the
# app's own coarse mapping; the evaluation step refines it per check.
DEFAULT_PILLAR = "security"
CHECK_HINTS = {
    "backup": "reliability", "multi_az": "reliability", "deletion_protection": "reliability",
    "versioning": "reliability", "point_in_time": "reliability", "replica": "reliability",
    "logging": "operationalExcellence", "monitoring": "operationalExcellence", "tracing": "operationalExcellence",
    "x-ray": "operationalExcellence", "retention": "costOptimization", "lifecycle": "costOptimization",
}


def detect(repo: Path) -> dict:
    found = {"terraform": 0, "cloudformation": 0, "cdk": False, "cdkOut": False, "kubernetes": 0, "dockerfile": 0}
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            low = name.lower()
            path = Path(root) / name
            if low.endswith(".tf"):
                found["terraform"] += 1
            elif low == "cdk.json":
                found["cdk"] = True
            elif low == "dockerfile" or low.endswith(".dockerfile"):
                found["dockerfile"] += 1
            elif low.endswith((".yaml", ".yml", ".json", ".template")):
                head = _head(path)
                if "AWSTemplateFormatVersion" in head or "AWS::" in head:
                    found["cloudformation"] += 1
                elif "apiVersion:" in head and "kind:" in head:
                    found["kubernetes"] += 1
    found["cdkOut"] = (repo / "cdk.out").is_dir()
    return found


def _head(path: Path, size: int = 4096) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            return fh.read(size)
    except OSError:
        return ""


def checkov_command() -> list[str]:
    override = os.environ.get("WA_REVIEW_CHECKOV_CMD")
    if override:
        return json.loads(override)
    uv_py = Path(os.environ.get("APPDATA", "")) / "uv" / "tools" / "checkov" / "Scripts" / "python.exe"
    if uv_py.is_file():
        return [str(uv_py), "-m", "checkov.main"]
    uv_py_posix = Path.home() / ".local" / "share" / "uv" / "tools" / "checkov" / "bin" / "python"
    if uv_py_posix.is_file():
        return [str(uv_py_posix), "-m", "checkov.main"]
    found = shutil.which("checkov")
    if found:
        return [found]
    raise FileNotFoundError("checkov not found: install it with `uv tool install checkov`")


def frameworks(found: dict) -> list[str]:
    out = []
    if found["terraform"]:
        out.append("terraform")
    if found["cloudformation"] or found["cdkOut"]:
        out.append("cloudformation")
    if found["kubernetes"]:
        out.append("kubernetes")
    if found["dockerfile"]:
        out.append("dockerfile")
    return out


def pillar_for(check_id: str, name: str) -> str:
    low = name.lower()
    for hint, pillar in CHECK_HINTS.items():
        if hint in low:
            return pillar
    return DEFAULT_PILLAR


def scan(review_id: str, repo: Path) -> dict:
    repo = repo.resolve()
    out_dir = evidence_dir(review_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(review_id)
    found = detect(repo)
    write_json(out_dir / "iac-detect.json", {"repo": str(repo), "detectedAt": now_iso(), **found})
    ledger.add({"id": "iac-detect", "file": "evidence/iac-detect.json", "source": "wa-review",
                "command": "detect IaC files", "pillars": [], "status": "ok"})

    fw = frameworks(found)
    summary = {"frameworks": fw, "failed": 0, "passed": 0, "byPillar": {}, "note": None}
    if not fw:
        summary["note"] = "No Terraform, CloudFormation, cdk.out, Kubernetes or Dockerfile found."
        if found["cdk"] and not found["cdkOut"]:
            summary["note"] = "CDK app found without cdk.out. Run `cdk synth` yourself, then review again."
        return summary

    raw_path = out_dir / "iac-checkov.raw.json"
    rows, passed, proc, started, reports = run_checkov(repo, fw, raw_path)
    summary["passed"] = passed
    for row in rows:
        summary["byPillar"][row["pillar"]] = summary["byPillar"].get(row["pillar"], 0) + 1
    summary["failed"] = len(rows)
    write_json(out_dir / "iac-checkov.json", {
        "startedAt": started, "exitCode": proc.returncode, "frameworks": fw,
        "summary": summary, "failed": rows,
        "stderrTail": proc.stderr.strip()[-1500:] if proc.returncode not in (0, 1) else None,
    })
    ledger.add({"id": "iac-checkov", "file": "evidence/iac-checkov.json", "source": "checkov",
                "command": "checkov -d <repo> --framework " + " ".join(fw), "pillars": sorted(summary["byPillar"]),
                "status": "ok" if reports else "error", "failed": len(rows), "passed": summary["passed"]})
    return summary


def run_checkov(repo: Path, fw: list[str], raw_path: Path):
    """Run Checkov offline on repo for the given frameworks. Returns (failed rows, passed count, proc, start, reports)."""
    argv = [*checkov_command(), "-d", str(repo), "--framework", *fw, "--output", "json",
            "--skip-download", "--soft-fail", "--compact"]
    env = {k: v for k, v in os.environ.items() if k not in ("BC_API_KEY", "PRISMA_API_URL")}
    env.update({"PYTHONIOENCODING": "utf-8", "LOG_LEVEL": "ERROR"})
    started = now_iso()
    proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=TIMEOUT_S, env=env, cwd=str(repo))
    raw_path.write_text(proc.stdout, encoding="utf-8")
    reports = _parse(proc.stdout)
    rows, passed = [], 0
    for rep in reports:
        res = rep.get("results", {})
        passed += len(res.get("passed_checks", []))
        for chk in res.get("failed_checks", []):
            rows.append({
                "checkId": chk.get("check_id"), "name": chk.get("check_name"),
                "framework": rep.get("check_type"), "file": chk.get("file_path"),
                "lines": chk.get("file_line_range"), "resource": chk.get("resource"),
                "severity": chk.get("severity"), "pillar": pillar_for(chk.get("check_id", ""), chk.get("check_name", "")),
                "guideline": chk.get("guideline"),
            })
    return rows, passed, proc, started, reports


def _parse(stdout: str) -> list[dict]:
    text = stdout.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        starts = [i for i in (text.find("["), text.find("{")) if i != -1]
        if not starts:
            return []
        try:
            data = json.loads(text[min(starts):])
        except json.JSONDecodeError:
            return []
    if isinstance(data, dict):
        return [data] if "results" in data else []
    return [d for d in data if isinstance(d, dict) and "results" in d]


if __name__ == "__main__":
    print(json.dumps(scan(sys.argv[1], Path(sys.argv[2])), indent=2))
