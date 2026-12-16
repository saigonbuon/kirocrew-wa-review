"""Application code collector. Offline: reads files, runs no code from the repository.

- Language census by file extension.
- Checkov `secrets` framework for hard-coded credentials (values are masked by Checkov
  and are not copied into the evidence).
- Line-level heuristics for resilience and operability, each with file:line. These are
  leads for the evaluator, not findings: each is matched by a regular expression and
  can be a false positive.
- Dependency manifests and whether each has a lock file.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import iac_scan
from common import Ledger, evidence_dir, now_iso, write_json

LANG = {".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".jsx": "JavaScript",
        ".ts": "TypeScript", ".tsx": "TypeScript", ".java": "Java", ".kt": "Kotlin", ".go": "Go", ".cs": "C#",
        ".rb": "Ruby", ".php": "PHP", ".rs": "Rust", ".scala": "Scala"}
MAX_FILE_BYTES = 1_000_000
MAX_SAMPLES = 40
TEST_PATH = re.compile(r"(^|[\\/])(tests?|__tests__|spec|specs)([\\/]|$)|(_test|\.test|\.spec)\.[a-z]+$", re.I)

# id, pillar, languages, line pattern, "unless the same line matches", description
RULES = (
    ("http-no-timeout", "reliability", {"Python"}, re.compile(r"\brequests\.(get|post|put|patch|delete|head|request)\("),
     re.compile(r"timeout\s*="), "HTTP call without an explicit timeout"),
    ("urlopen-no-timeout", "reliability", {"Python"}, re.compile(r"\burlopen\("), re.compile(r"timeout\s*="),
     "urllib urlopen without a timeout"),
    ("fetch-no-abort", "reliability", {"JavaScript", "TypeScript"}, re.compile(r"\bfetch\("),
     re.compile(r"signal\s*:|AbortSignal"), "fetch() without an abort signal or timeout"),
    ("swallowed-exception", "operationalExcellence", {"Python"}, re.compile(r"^\s*except(\s+(Exception|BaseException))?\s*:\s*(pass)?\s*$"),
     None, "Broad except that may hide errors"),
    ("empty-catch", "operationalExcellence", {"JavaScript", "TypeScript", "Java", "C#"}, re.compile(r"catch\s*(\([^)]*\))?\s*\{\s*\}"),
     None, "Empty catch block"),
    ("print-logging", "operationalExcellence", {"Python"}, re.compile(r"^\s*print\("), None,
     "print() used instead of structured logging"),
    ("console-logging", "operationalExcellence", {"JavaScript", "TypeScript"}, re.compile(r"\bconsole\.(log|error|warn)\("), None,
     "console logging instead of structured logging"),
    ("hardcoded-region", "reliability", set(LANG.values()),
     re.compile(r"['\"](us|eu|ap|sa|ca|me|af|il|mx)-(north|south|east|west|central|northeast|southeast|northwest|southwest)-\d['\"]"),
     None, "Hard-coded AWS Region"),
    ("verify-false", "security", {"Python"}, re.compile(r"verify\s*=\s*False"), None, "TLS verification disabled"),
    ("wildcard-iam", "security", set(LANG.values()), re.compile(r"['\"]Action['\"]\s*:\s*['\"]\*['\"]|actions\s*:\s*\[\s*['\"]\*['\"]"),
     None, "IAM policy statement with Action \"*\""),
)
SDK_RETRY = (
    ("python-boto3", {"Python"}, re.compile(r"\bboto3\.(client|resource)\("), re.compile(r"retries|Config\("),
     "boto3 clients created without a retry Config in the same file"),
    ("js-aws-sdk-v3", {"JavaScript", "TypeScript"}, re.compile(r"new\s+\w+Client\("), re.compile(r"maxAttempts|retryStrategy"),
     "AWS SDK v3 clients created without maxAttempts or retryStrategy in the same file"),
)
MANIFESTS = {
    "package.json": ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "npm-shrinkwrap.json"),
    "pyproject.toml": ("poetry.lock", "uv.lock", "pdm.lock", "Pipfile.lock", "requirements.txt"),
    "Pipfile": ("Pipfile.lock",),
    "go.mod": ("go.sum",),
    "Cargo.toml": ("Cargo.lock",),
    "Gemfile": ("Gemfile.lock",),
    "composer.json": ("composer.lock",),
}


def scan(review_id: str, repo: Path, run_secrets: bool = True) -> dict:
    repo = repo.resolve()
    out_dir = evidence_dir(review_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    languages: dict = {}
    hits: dict = {r[0]: [] for r in RULES}
    hit_counts: dict = {r[0]: 0 for r in RULES}
    sdk: dict = {r[0]: [] for r in SDK_RETRY}
    manifests, unpinned = [], []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in iac_scan.SKIP_DIRS]
        names = set(files)
        rel_root = Path(root).relative_to(repo)
        for man, locks in MANIFESTS.items():
            if man in names:
                manifests.append({"file": str(rel_root / man), "lockFile": next((lk for lk in locks if lk in names), None)})
        if "requirements.txt" in names:
            try:
                reqs = (Path(root) / "requirements.txt").read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                reqs = []
            loose = [ln.strip() for ln in reqs if ln.strip() and not ln.lstrip().startswith(("#", "-")) and "==" not in ln]
            if loose:
                unpinned.append({"file": str(rel_root / "requirements.txt"), "unpinned": len(loose)})
        for name in files:
            lang = LANG.get(Path(name).suffix.lower())
            if not lang:
                continue
            path = Path(root) / name
            rel = str(path.relative_to(repo))
            languages[lang] = languages.get(lang, 0) + 1
            if TEST_PATH.search(rel):
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            lines = text.splitlines()
            for rid, _pillar, langs, pat, unless, _desc in RULES:
                if lang not in langs:
                    continue
                for no, line in enumerate(lines, 1):
                    if pat.search(line) and not (unless and unless.search(line)):
                        hit_counts[rid] += 1
                        if len(hits[rid]) < MAX_SAMPLES:
                            hits[rid].append(f"{rel}:{no}")
            for rid, langs, pat, ok, _desc in SDK_RETRY:
                if lang in langs and pat.search(text) and not ok.search(text):
                    sdk[rid].append(rel)

    rules = [{"id": rid, "pillar": pillar, "description": desc, "count": hit_counts[rid], "samples": hits[rid]}
             for rid, pillar, _l, _p, _u, desc in RULES if hit_counts[rid]]
    rules += [{"id": rid, "pillar": "reliability", "description": desc, "count": len(sdk[rid]), "samples": sdk[rid][:MAX_SAMPLES]}
              for rid, _l, _p, _o, desc in SDK_RETRY if sdk[rid]]
    result = {"collectedAt": now_iso(), "languages": dict(sorted(languages.items(), key=lambda kv: -kv[1])),
              "rules": rules, "manifests": manifests, "manifestsWithoutLock": [m["file"] for m in manifests if not m["lockFile"]],
              "unpinnedRequirements": unpinned, "secrets": None,
              "note": "Heuristics are regular-expression leads with file:line. Confirm each before citing it as a finding."}

    ledger = Ledger(review_id)
    if run_secrets:
        rows, passed, proc, _started, reports = iac_scan.run_checkov(repo, ["secrets"], out_dir / "app-secrets.raw.json")
        result["secrets"] = {"failed": len(rows), "status": "ok" if reports or proc.returncode in (0, 1) else "error",
                             "findings": [{"checkId": r["checkId"], "name": r["name"], "file": r["file"], "lines": r["lines"]} for r in rows]}
        # The raw Checkov output can hold partly masked secret strings; keep only the summary.
        (out_dir / "app-secrets.raw.json").unlink(missing_ok=True)
    size = write_json(out_dir / "app-scan.json", result)
    pillars = sorted({r[1] for r in RULES} | {"reliability"})
    ledger.add({"id": "app-scan", "file": "evidence/app-scan.json", "source": "wa-review+checkov-secrets",
                "command": "application code heuristics and secrets scan", "pillars": pillars, "status": "ok", "bytes": size})
    return {"languages": result["languages"], "rules": {r["id"]: r["count"] for r in rules},
            "secrets": (result["secrets"] or {}).get("failed"), "manifestsWithoutLock": len(result["manifestsWithoutLock"])}
