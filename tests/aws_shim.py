"""Fake AWS CLI for tests. Logs every argv as one JSON line, never touches the network.

WA_REVIEW_SHIM_LOG   path of the log file (required)
WA_REVIEW_SHIM_ACCOUNT  account returned by sts get-caller-identity (default 111122223333)
"""
import json
import os
import sys

argv = sys.argv[1:]
with open(os.environ["WA_REVIEW_SHIM_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\n")

if argv[:2] == ["sts", "get-caller-identity"]:
    acct = os.environ.get("WA_REVIEW_SHIM_ACCOUNT", "111122223333")
    print(json.dumps({"UserId": "AIDAFIXTURE", "Account": acct, "Arn": f"arn:aws:iam::{acct}:user/fixture"}))
    sys.exit(0)
if argv[:2] == ["support", "describe-trusted-advisor-checks"]:
    print("An error occurred (SubscriptionRequiredException) when calling the DescribeTrustedAdvisorChecks operation", file=sys.stderr)
    sys.exit(254)
print(json.dumps({"fixture": True, "service": argv[0], "operation": argv[1]}))
