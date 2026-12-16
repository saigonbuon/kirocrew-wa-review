"""Redaction for text that leaves the review folder (GitHub issues, shared reports)."""
from __future__ import annotations

import re

RULES = (
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[redacted-access-key]"),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[redacted-token]"),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "[redacted-private-key]"),
    ("arn", re.compile(r"\barn:(aws[a-z-]*):([a-z0-9-]+):([a-z0-9-]*):(\d{12}):([^\s\"'<>,)]+)"), None),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[redacted-email]"),
    ("account-id", re.compile(r"(?<![\d.])\d{12}(?![\d.])"), "[account]"),
    ("ipv4", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), "[ip]"),
)
KEEP_IPS = {"0.0.0.0", "127.0.0.1"}


def _arn(match: re.Match) -> str:
    partition, service, region, _account, resource = match.groups()
    tail = resource.split("/")[-1].split(":")[-1]
    kind = re.split(r"[/:]", resource)[0]
    short = f"{kind}/{tail}" if kind != tail else tail
    return f"arn:{partition}:{service}:{region}:[account]:{short}"


def redact(text: str, account_ids: bool = True) -> tuple[str, dict]:
    counts: dict = {}
    for name, pattern, repl in RULES:
        if name in ("account-id", "arn") and not account_ids:
            continue
        if name == "ipv4":
            def sub(m):
                return m.group(0) if m.group(0) in KEEP_IPS else "[ip]"
            text, n = pattern.subn(sub, text)
        elif name == "arn":
            text, n = pattern.subn(_arn, text)
        else:
            text, n = pattern.subn(repl, text)
        if n:
            counts[name] = counts.get(name, 0) + n
    return text, counts
