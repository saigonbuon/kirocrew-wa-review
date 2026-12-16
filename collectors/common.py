"""Shared helpers: review folder layout, atomic JSON writes, index and state updates.

Standard library only, so the collectors run with any Python 3.10+ the gateway host has.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_HOME = Path(os.environ.get("WA_REVIEW_DATA", Path.home() / ".kiro" / "crew" / "workspace" / "wa-review"))
REVIEW_ID = re.compile(r"^wr-\d{8}-\d{6}$")
PILLARS = (
    "operationalExcellence",
    "security",
    "reliability",
    "performanceEfficiency",
    "costOptimization",
    "sustainability",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def reviews_dir() -> Path:
    return DATA_HOME / "reviews"


def review_dir(review_id: str) -> Path:
    if not REVIEW_ID.match(review_id):
        raise ValueError(f"invalid review id: {review_id!r}")
    return reviews_dir() / review_id


def evidence_dir(review_id: str) -> Path:
    return review_dir(review_id) / "evidence"


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, data: Any) -> int:
    """Write JSON atomically (temp file + replace). Returns the byte count."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False, default=str).encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return len(payload)


def update_state(review_id: str, **fields: Any) -> dict:
    """Merge fields into state.json and mirror the summary into _index.json."""
    path = review_dir(review_id) / "state.json"
    state = read_json(path, {}) or {}
    state.update(fields)
    state["id"] = review_id
    state["updatedAt"] = now_iso()
    write_json(path, state)

    index_path = reviews_dir() / "_index.json"
    index = read_json(index_path, {}) or {}
    rows = [r for r in index.get("reviews", []) if r.get("id") != review_id]
    old = next((r for r in index.get("reviews", []) if r.get("id") == review_id), {})
    summary = {**old}
    for key in ("workload", "accountId", "repo", "mode", "status", "counts", "createdAt"):
        if key in state:
            summary[key] = state[key]
    summary["id"] = review_id
    rows.append(summary)
    write_json(index_path, {"reviews": rows})
    return state


class Ledger:
    """evidence/_ledger.json: one row per evidence file, so findings can cite it."""

    def __init__(self, review_id: str):
        self.path = evidence_dir(review_id) / "_ledger.json"
        self.rows: list[dict] = (read_json(self.path, {}) or {}).get("evidence", [])

    def add(self, row: dict) -> None:
        self.rows = [r for r in self.rows if r.get("id") != row["id"]]
        self.rows.append(row)
        write_json(self.path, {"evidence": self.rows})
