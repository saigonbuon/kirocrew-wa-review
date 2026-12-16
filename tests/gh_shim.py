"""Fake GitHub CLI for tests. Logs every argv as one JSON line; never touches the network."""
import json
import os
import sys

argv = sys.argv[1:]
log = os.environ["WA_REVIEW_GH_LOG"]
with open(log, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\n")
if argv[:2] == ["issue", "create"]:
    with open(log, encoding="utf-8") as fh:
        n = sum(1 for line in fh if '"create"' in line and '"issue"' in line)
    repo = argv[argv.index("--repo") + 1]
    print(f"https://github.com/{repo}/issues/{100 + n}")
