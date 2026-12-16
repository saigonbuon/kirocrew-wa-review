"""Drift collector: how well does the repository describe what runs in the account?

Read-only. For CloudFormation it lists each stack's resources and its last drift status
(it never starts drift detection, which is a write). For Terraform it reads resource
addresses from .tf files and from a local terraform.tfstate if one is in the repo
(addresses only; attribute values, which can hold secrets, are not copied). Remote
state is not read.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import aws_readonly
from common import Ledger, evidence_dir, now_iso, read_json, write_json
from iac_scan import SKIP_DIRS

MAX_STACKS = 25
TF_RESOURCE = re.compile(r'^\s*resource\s+"([A-Za-z0-9_]+)"\s+"([A-Za-z0-9_-]+)"', re.M)
CFN_YAML_RES = re.compile(r"^  ([A-Za-z0-9]+):\s*$\n(?:^    .*$\n)*?^    Type:\s*['\"]?(AWS::[A-Za-z0-9:]+|Custom::[A-Za-z0-9]+)", re.M)

# Account inventory evidence -> (CloudFormation type, Terraform type), for the count comparison.
INVENTORY = {
    "aws-ec2-describe-instances": ("AWS::EC2::Instance", "aws_instance"),
    "aws-rds-describe-db-instances": ("AWS::RDS::DBInstance", "aws_db_instance"),
    "aws-lambda-list-functions": ("AWS::Lambda::Function", "aws_lambda_function"),
    "aws-s3api-list-buckets": ("AWS::S3::Bucket", "aws_s3_bucket"),
    "aws-dynamodb-list-tables": ("AWS::DynamoDB::Table", "aws_dynamodb_table"),
    "aws-elbv2-describe-load-balancers": ("AWS::ElasticLoadBalancingV2::LoadBalancer", "aws_lb"),
}


def cfn_templates(repo: Path) -> dict[str, set[tuple[str, str]]]:
    out: dict = {}
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS or d == "cdk.out"]
        for name in files:
            path = Path(root) / name
            low = name.lower()
            if not low.endswith((".yaml", ".yml", ".json", ".template")):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if "AWS::" not in text[:20000]:
                continue
            res: set = set()
            is_json = low.endswith(".json") or (low.endswith(".template") and text.lstrip().startswith("{"))
            if is_json:
                try:
                    data = json.loads(text)
                    for lid, body in (data.get("Resources") or {}).items():
                        if isinstance(body, dict) and body.get("Type"):
                            res.add((lid, body["Type"]))
                except (json.JSONDecodeError, AttributeError):
                    pass
            else:
                block = text.split("\nResources:", 1)[-1] if "\nResources:" in text else ""
                res.update(CFN_YAML_RES.findall("\n" + block))
            if res:
                out[str(path.relative_to(repo))] = res
    return out


def tf_addresses(repo: Path) -> tuple[set[str], set[str], list[str]]:
    declared, state, state_files = set(), set(), []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = Path(root) / name
            if name.endswith(".tf"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                declared.update(f"{t}.{n}" for t, n in TF_RESOURCE.findall(text))
            elif name == "terraform.tfstate":
                data = read_json(path, {}) or {}
                state_files.append(str(path.relative_to(repo)))
                for r in data.get("resources", []):
                    if r.get("mode") == "managed":
                        state.add(f"{r.get('type')}.{r.get('name')}")
    return declared, state, state_files


def _count(body) -> int:
    if not isinstance(body, dict):
        return 0
    if "Reservations" in body:
        return sum(len(r.get("Instances", [])) for r in body["Reservations"])
    for key in ("DBInstances", "Functions", "Buckets", "TableNames", "LoadBalancers"):
        if key in body:
            return len(body[key])
    return 0


def collect(review_id: str, repo: Path, profile: str | None, region: str | None) -> dict:
    out_dir = evidence_dir(review_id)
    ledger = Ledger(review_id)
    repo = repo.resolve()
    templates = cfn_templates(repo)
    declared, state, state_files = tf_addresses(repo)
    result: dict = {"collectedAt": now_iso(), "cfnTemplates": {k: len(v) for k, v in templates.items()},
                    "terraform": {"declared": len(declared), "stateFiles": state_files, "inState": len(state),
                                  "declaredNotInState": sorted(declared - state) if state_files else None,
                                  "inStateNotDeclared": sorted(state - declared) if state_files else None,
                                  "note": None if state_files else "No local terraform.tfstate; remote state was not read."},
                    "stacks": [], "inventory": []}

    stacks_ev = read_json(out_dir / "aws-cloudformation-list-stacks.json", {}) or {}
    summaries = ((stacks_ev.get("response") or {}).get("StackSummaries") or [])[:MAX_STACKS]
    if profile and summaries:
        base = aws_readonly.aws_command()
        for s in summaries:
            name = s.get("StackName")
            if not name:
                continue
            entry = {"stack": name, "status": s.get("StackStatus"), "driftStatus": (s.get("DriftInformation") or {}).get("StackDriftStatus")}
            aws_readonly.check_operation("cloudformation", "list-stack-resources")
            proc = aws_readonly.run_aws([*base, "cloudformation", "list-stack-resources", "--stack-name", name,
                                         "--max-items", "1000", "--profile", profile, "--region", region, "--output", "json"])
            try:
                body = json.loads(proc.stdout) if proc.returncode == 0 and proc.stdout.strip() else {}
            except json.JSONDecodeError:
                body = {}
            live = {(r.get("LogicalResourceId"), r.get("ResourceType")) for r in body.get("StackResourceSummaries", [])}
            entry["resources"] = len(live)
            entry["error"] = None if proc.returncode == 0 else proc.stderr.strip()[-300:]
            best, score = None, 0.0
            for path, res in templates.items():
                union = live | res
                j = len(live & res) / len(union) if union else 0.0
                if j > score:
                    best, score = path, j
            if best and score >= 0.5:
                res = templates[best]
                entry.update({"repoTemplate": best, "match": round(score, 2),
                              "onlyInStack": sorted(f"{a} ({b})" for a, b in live - res),
                              "onlyInRepo": sorted(f"{a} ({b})" for a, b in res - live)})
            else:
                entry.update({"repoTemplate": None, "match": round(score, 2)})
            result["stacks"].append(entry)

    cfn_types = [t for res in templates.values() for _, t in res]
    tf_types = [a.split(".")[0] for a in declared]
    for ev_id, (cfn_t, tf_t) in INVENTORY.items():
        ev = read_json(out_dir / f"{ev_id}.json")
        if not ev or ev.get("exitCode") != 0:
            continue
        in_account = _count(ev.get("response"))
        in_repo = cfn_types.count(cfn_t) + tf_types.count(tf_t)
        result["inventory"].append({"type": cfn_t, "inAccount": in_account, "declaredInRepo": in_repo,
                                    "possiblyUnmanaged": max(in_account - in_repo, 0)})

    unmapped = [s["stack"] for s in result["stacks"] if not s.get("repoTemplate")]
    result["summary"] = {"stacks": len(result["stacks"]), "stacksMapped": len(result["stacks"]) - len(unmapped),
                         "stacksWithoutTemplate": unmapped,
                         "stacksDrifted": [s["stack"] for s in result["stacks"] if s.get("driftStatus") == "DRIFTED"]}
    size = write_json(out_dir / "drift.json", result)
    ledger.add({"id": "drift", "file": "evidence/drift.json", "source": "wa-review",
                "command": "map repository IaC to stacks and account inventory", "pillars": ["operationalExcellence", "reliability"],
                "status": "ok", "bytes": size})
    return result["summary"]
