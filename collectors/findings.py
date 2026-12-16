"""Ingest the evaluation output (aws-well-architected-review.json) into review.json.

Checks, each reported in checks.json:
  - the required top-level keys of the upstream output schema are present;
  - every enum value (severity, status, risk, effort, quadrant, provenance) is valid;
  - every cited best practice ID exists in the live AWS docs index (lenses without an
    index are reported as unverified, not as errors);
  - every finding cites at least one evidence item whose file exists in the review
    folder or the repository;
  - the per-severity counts add up to the number of findings.
"""
from __future__ import annotations

import re
from pathlib import Path

import corpus
from common import evidence_dir, now_iso, read_json, review_dir, write_json

UPSTREAM_JSON = "aws-well-architected-review.json"
UPSTREAM_REPORT = "aws-well-architected-review-report.md"
REQUIRED = ("schema_version", "workload", "review_mode", "pillars", "coverage_audit", "ledger", "findings",
            "remediation_plan")
SEVERITY = ("Critical", "High", "Medium", "Low")
STATUS = ("Implemented", "Partially Implemented", "Not Implemented", "Not Applicable", "Cannot Determine")
EFFORT = ("Low", "Medium", "High")
QUADRANT = ("Do First", "Plan", "Delegate", "Defer")
PROVENANCE = ("Verified live", "Observed in code/IaC", "User stated", "Not observed within declared scope",
              "Cannot determine")
BP_ID = re.compile(r"^[A-Za-z]{2,10}[0-9]{2}-[Bb][Pp][0-9]{2}$")
PLAN_KEYS = ("quick_wins", "foundation", "strategic", "delegate", "deferred")
RISK_CLASS = {"Critical": "HRI", "High": "HRI", "Medium": "MRI", "Low": "LRI"}


def _resolve(file: str, roots: list[Path]) -> Path | None:
    if not file:
        return None
    raw = Path(file.split("#")[0])
    candidates = [raw] if raw.is_absolute() else [r / raw for r in roots]
    for cand in candidates:
        try:
            real = cand.resolve()
        except OSError:
            continue
        if real.is_file() and any(_within(real, r) for r in roots):
            return real
    return None


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root.resolve())
        return True
    except ValueError:
        return False


def ingest(review_id: str, repo: Path | None) -> dict:
    rdir = review_dir(review_id)
    src = read_json(rdir / UPSTREAM_JSON)
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(src, dict):
        return {"ok": False, "errors": [f"{UPSTREAM_JSON} missing or not valid JSON"], "warnings": []}
    for key in REQUIRED:
        if key not in src:
            errors.append(f"missing top-level key: {key}")

    req = read_json(rdir / "request.json", {}) or {}
    index, unindexed = corpus.index_for(req.get("lenses", []))
    if unindexed:
        warnings.append("lenses without a BP index, IDs unverified: " + ", ".join(unindexed))
    roots = [rdir] + ([repo] if repo and repo.is_dir() else [])
    ledger_ids = {r.get("id") for r in (read_json(evidence_dir(review_id) / "_ledger.json", {}) or {}).get("evidence", [])}

    findings = []
    for i, f in enumerate(src.get("findings") or []):
        fid = f.get("finding_id") or f"#{i + 1}"
        for key in ("finding_id", "severity", "title", "recommendation"):
            if not f.get(key):
                errors.append(f"{fid}: missing {key}")
        if f.get("severity") not in SEVERITY:
            errors.append(f"{fid}: severity {f.get('severity')!r} not in {SEVERITY}")
        if f.get("effort") and f["effort"] not in EFFORT:
            errors.append(f"{fid}: effort {f['effort']!r} not in {EFFORT}")
        if f.get("quadrant") and f["quadrant"] not in QUADRANT:
            errors.append(f"{fid}: quadrant {f['quadrant']!r} not in {QUADRANT}")
        bps = []
        for bp in f.get("bp_ids") or []:
            up = str(bp).upper()
            if not BP_ID.match(up):
                errors.append(f"{fid}: {bp!r} is not a BP ID")
            elif up in index:
                bps.append({"id": up, "title": index[up]["title"], "url": index[up]["url"], "lens": index[up]["lens"]})
            elif unindexed and not up.startswith(("OPS", "SEC", "REL", "PERF", "COST", "SUS", "FND")):
                bps.append({"id": up, "title": None, "url": None, "lens": None, "unverified": True})
            else:
                errors.append(f"{fid}: {up} is not in the live Well-Architected index")
        if not f.get("bp_ids") and not f.get("review_integrity"):
            errors.append(f"{fid}: cites no best practice")
        evidence = []
        for ev in f.get("evidence") or []:
            if ev.get("provenance") not in PROVENANCE:
                errors.append(f"{fid}: provenance {ev.get('provenance')!r} not in {PROVENANCE}")
            hit = _resolve(str(ev.get("file") or ""), roots)
            if hit and ev.get("line") is not None:
                try:
                    n_lines = len(hit.read_text(encoding="utf-8", errors="ignore").splitlines())
                    if not 1 <= int(ev["line"]) <= n_lines:
                        errors.append(f"{fid}: {ev.get('file')}:{ev['line']} is past the end of the file ({n_lines} lines)")
                except (OSError, ValueError, TypeError):
                    errors.append(f"{fid}: evidence line {ev.get('line')!r} is not a line number")
            evidence.append({**ev, "exists": hit is not None,
                             "ledgerId": Path(str(ev.get("file") or "")).stem if hit and hit.parent.name == "evidence" else None})
        if not any(e["exists"] for e in evidence):
            errors.append(f"{fid}: no evidence item points to an existing file in the review folder or repository")
        findings.append({
            "id": fid, "severity": f.get("severity"), "risk": RISK_CLASS.get(f.get("severity"), "LRI"),
            "pillar": f.get("pillar"), "lens": f.get("lens"), "title": f.get("title"),
            "description": f.get("description"), "impact": f.get("impact"), "bpTextCited": f.get("bp_text_cited"),
            "recommendation": f.get("recommendation"), "effort": f.get("effort"), "quadrant": f.get("quadrant"),
            "awsServices": f.get("aws_services") or [], "bestPractices": bps, "evidence": evidence,
            "reviewIntegrity": bool(f.get("review_integrity")),
        })

    for row in src.get("ledger") or []:
        if row.get("status") not in STATUS:
            errors.append(f"ledger {row.get('bp_id')}: status {row.get('status')!r} not in {STATUS}")
        if row.get("risk_level") and row["risk_level"] not in SEVERITY:
            errors.append(f"ledger {row.get('bp_id')}: risk {row['risk_level']!r} not in {SEVERITY}")
        up = str(row.get("bp_id", "")).upper()
        if up and up not in index and up.startswith(("OPS", "SEC", "REL", "PERF", "COST", "SUS", "FND")):
            errors.append(f"ledger {up}: not in the live Well-Architected index")

    plan = src.get("remediation_plan") or {}
    known = {f["id"] for f in findings}
    for key in PLAN_KEYS:
        for item in plan.get(key) or []:
            for ref in item.get("finding_ids") or []:
                if ref not in known:
                    errors.append(f"remediation_plan.{key}: unknown finding {ref}")

    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in SEVERITY}
    counts["HRI"] = counts["Critical"] + counts["High"]
    counts["MRI"] = counts["Medium"]
    if sum(counts[s] for s in SEVERITY) != len(findings):
        errors.append("severity counts do not add up to the number of findings")
    status_counts = {s: sum(1 for r in src.get("ledger") or [] if r.get("status") == s) for s in STATUS}

    result = {"ok": not errors, "checkedAt": now_iso(), "errors": errors, "warnings": warnings,
              "findings": len(findings), "counts": counts, "ledgerRows": len(src.get("ledger") or []),
              "evidenceFilesUnused": sorted(ledger_ids - {e.get("ledgerId") for f in findings for e in f["evidence"]} - {None})}
    write_json(rdir / "checks.json", result)
    if errors:
        return result

    review = read_json(rdir / "review.json", {}) or {}
    review.update({
        "schemaVersion": "0.3", "evaluatedAt": now_iso(), "reviewMode": src.get("review_mode"),
        "upstream": {"json": UPSTREAM_JSON, "report": UPSTREAM_REPORT if (rdir / UPSTREAM_REPORT).is_file() else None,
                     "skillVersion": src.get("skill_version"), "runId": src.get("run_id"), "corpus": src.get("corpus")},
        "scorecard": src.get("pillars") or [], "coverageAudit": src.get("coverage_audit") or {},
        "statusCounts": status_counts, "findings": findings, "counts": counts,
        "remediationPlan": {k: plan.get(k) or [] for k in PLAN_KEYS},
        "ledgerSummary": [{k: r.get(k) for k in ("bp_id", "pillar", "question_id", "status", "risk_level")}
                          for r in src.get("ledger") or []],
    })
    write_json(rdir / "review.json", review)
    return result
