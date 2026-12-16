"""Fetch the aws-well-architected-review skill from Agent Toolkit for AWS, pinned to one commit.

Each file is checked against its git blob SHA-1 at that commit, so a changed or
tampered file is refused instead of silently changing how reviews are judged.
"""
from __future__ import annotations

import hashlib
import urllib.request

from common import DATA_HOME, now_iso, write_json

REPO = "aws/agent-toolkit-for-aws"
COMMIT = "c31bf85f757e2a561446d639cc8c6cecc3883c4a"  # 2026-11-27
PREFIX = "skills/core-skills/aws-well-architected-review"
FILES = {
    "SKILL.md": "f70fc68b5359b68970775f53aaca67b41cde62b1",
    "assets/output-schema.json": "b0022fe5dd467bc6d123be05830ac5cd89d95d54",
    "assets/report-template.md": "a0dd8b24ee249fe7de051009fbe7d7170704529e",
    "references/bounded-execution.md": "91bc1cf6350666e86dd731cac2aaccd24979c693",
    "references/discovery-procedure.md": "1f19c24eba0ab3e9d3cd0a53cececa190dd98e9d",
    "references/evaluation-procedure.md": "8df12f1bbc62fe09657df48d046e3fcb164e8a17",
    "references/guardrails.md": "906c37895defb482084fc537a7415952cca12d03",
    "references/lens-guidance.md": "3a4902aaed41ef3c7980cb382905f573dab33f1a",
    "references/phase-live-inventory.md": "5be7d45fb2eaa47295a62651f9f72d245e7987fd",
    "references/review-modes.md": "ad37d6cd361149351ab433c6a8e69af211a70745",
    "references/risk-assessment.md": "f8809be52221291101a458e7da3af60503ec12fe",
    "references/security-considerations.md": "656a3bbced82623d8be98ecee351072d157f48cd",
    "references/structured-output.md": "e0bf348751d0570a09a6a51c2af2062f44c29499",
}


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - git object id, not security


def skill_dir():
    return DATA_HOME / "upstream" / COMMIT[:12] / "aws-well-architected-review"


def ensure(timeout: int = 30) -> dict:
    """Download missing files, verify every file, and return a manifest."""
    root = skill_dir()
    checked = []
    for rel, want in FILES.items():
        path = root / rel
        data = path.read_bytes() if path.is_file() else None
        if data is None or blob_sha(data) != want:
            url = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/{PREFIX}/{rel}"
            with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - fixed https host
                data = resp.read()
            got = blob_sha(data)
            if got != want:
                raise ValueError(f"{rel}: blob sha {got} does not match pinned {want}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        checked.append({"file": rel, "bytes": len(data), "blobSha": want})
    manifest = {"repo": REPO, "commit": COMMIT, "path": str(root), "verifiedAt": now_iso(), "files": checked}
    write_json(root / "_pinned.json", manifest)
    return manifest
