"""Live index of Well-Architected best practice IDs, read from the AWS docs tables of contents.

The index is used only to check that a finding cites a best practice that exists. It is
cached for 7 days under <data home>/corpus/.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request

from common import DATA_HOME, now_iso, read_json, write_json

DOCS = "https://docs.aws.amazon.com/wellarchitected/latest/{slug}/toc-contents.json"
BP_TITLE = re.compile(r"^\s*([A-Z]{2,10}\d{2}-BP\d{2})\b[\s:.-]*(.*)$")
MAX_AGE_S = 7 * 24 * 3600

# Lens name (as shown in the Lens Catalog) -> docs guide slug. Only guides whose table of
# contents carries BP IDs can verify a lens finding (measured 2026-12-16).
LENSES = {
    "Well-Architected Framework": "framework",
    "Generative AI": "generative-ai-lens",
    "Machine Learning": "machine-learning-lens",
    "Responsible AI": "responsible-ai-lens",
}


def _walk(nodes, base: str, out: dict) -> None:
    for node in nodes or []:
        title = str(node.get("title", ""))
        m = BP_TITLE.match(title)
        if m and m.group(1) not in out:
            href = node.get("href", "")
            out[m.group(1)] = {"title": m.group(2).strip() or title, "url": base + href if href else None}
        _walk(node.get("contents"), base, out)


def fetch(slug: str, timeout: int = 30) -> dict:
    url = DOCS.format(slug=slug)
    req = urllib.request.Request(url, headers={"User-Agent": "wa-review"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https host
        data = json.loads(resp.read().decode("utf-8"))
    ids: dict = {}
    _walk(data.get("contents"), url.rsplit("/", 1)[0] + "/", ids)
    return {"slug": slug, "source": url, "retrievedAt": now_iso(), "fetchedEpoch": time.time(), "bpTotal": len(ids), "bps": ids}


def load(slug: str, refresh: bool = False) -> dict:
    path = DATA_HOME / "corpus" / f"{slug}.json"
    cached = read_json(path)
    if cached and not refresh and time.time() - cached.get("fetchedEpoch", 0) < MAX_AGE_S:
        return cached
    try:
        fresh = fetch(slug)
    except Exception as exc:  # noqa: BLE001 - offline use falls back to the cache
        if cached:
            cached["stale"] = f"refresh failed: {type(exc).__name__}"
            return cached
        raise
    write_json(path, fresh)
    return fresh


def index_for(lenses: list[str]) -> tuple[dict, list[str]]:
    """BP ID -> {title, url, lens} for the Framework plus every indexed lens; and the lenses with no index."""
    merged: dict = {}
    unindexed = []
    for lens in ["Well-Architected Framework", *lenses]:
        slug = LENSES.get(lens)
        if not slug:
            unindexed.append(lens)
            continue
        for bp, info in load(slug)["bps"].items():
            merged.setdefault(bp.upper(), {**info, "lens": lens})
    return merged, unindexed
