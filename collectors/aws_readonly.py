"""Read-only AWS evidence collector.

Every call comes from the fixed CALLS table below, never from the request or from a
repository, and passes the read-only gate in check_operation() before it runs.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

from common import Ledger, evidence_dir, now_iso, write_json

READ_ONLY = re.compile(r"^(describe|list|get|batch-get|lookup)-[a-z0-9-]+$|^generate-credential-report$")

# Read-shaped names that return secret material or object data. Never allowed.
DENY = frozenset({
    "get-secret-value", "batch-get-secret-value",
    "get-parameter", "get-parameters", "get-parameters-by-path",
    "get-object", "get-object-torrent",
    "get-login-password", "get-authorization-token",
    "get-session-token", "get-federation-token",
    "get-function", "get-layer-version",
    "get-password-data", "get-console-output", "get-console-screenshot",
    "get-key-pair",
})


class NotReadOnly(ValueError):
    pass


def check_operation(service: str, operation: str) -> None:
    if operation in DENY:
        raise NotReadOnly(f"{service} {operation} returns secret or data content")
    if not READ_ONLY.match(operation):
        raise NotReadOnly(f"{service} {operation} is not a read-only operation")


@dataclass(frozen=True)
class Call:
    service: str
    operation: str
    pillars: tuple[str, ...]
    args: tuple[str, ...] = ()
    global_region: str | None = None  # IAM, CloudFront, Trusted Advisor answer from us-east-1
    quick: bool = True
    optional_cost: bool = False  # Cost Explorer charges USD 0.01 per request

    @property
    def id(self) -> str:
        return f"aws-{self.service}-{self.operation}"


SEC, REL, OPS, PERF, COST, SUS = (
    "security", "reliability", "operationalExcellence",
    "performanceEfficiency", "costOptimization", "sustainability",
)

CALLS: tuple[Call, ...] = (
    # Security
    Call("iam", "get-account-summary", (SEC,), global_region="us-east-1"),
    Call("iam", "get-account-password-policy", (SEC,), global_region="us-east-1"),
    Call("iam", "generate-credential-report", (SEC,), global_region="us-east-1"),
    Call("iam", "get-credential-report", (SEC,), global_region="us-east-1"),
    Call("accessanalyzer", "list-analyzers", (SEC,)),
    Call("guardduty", "list-detectors", (SEC,)),
    Call("securityhub", "describe-hub", (SEC,)),
    Call("cloudtrail", "describe-trails", (SEC, OPS)),
    Call("config", "describe-configuration-recorder-status", (SEC, OPS)),
    Call("ec2", "get-ebs-encryption-by-default", (SEC,)),
    Call("ec2", "describe-security-groups", (SEC,)),
    Call("s3api", "list-buckets", (SEC, REL)),
    Call("kms", "list-keys", (SEC,)),
    # Reliability
    Call("backup", "list-backup-plans", (REL,)),
    Call("rds", "describe-db-instances", (REL, SEC, PERF)),
    Call("autoscaling", "describe-auto-scaling-groups", (REL, PERF)),
    Call("elbv2", "describe-load-balancers", (REL, PERF)),
    Call("dynamodb", "list-tables", (REL,)),
    # Operational excellence
    Call("cloudwatch", "describe-alarms", (OPS, REL)),
    Call("cloudformation", "list-stacks", (OPS,), args=(
        "--stack-status-filter", "CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE", "IMPORT_COMPLETE")),
    Call("logs", "describe-log-groups", (OPS, COST)),
    Call("ssm", "describe-instance-information", (OPS, SEC)),
    # Performance, cost, sustainability
    Call("ec2", "describe-instances", (PERF, COST, SUS, REL)),
    Call("lambda", "list-functions", (PERF, COST, SUS)),
    Call("cloudfront", "list-distributions", (PERF, SEC), global_region="us-east-1"),
    Call("compute-optimizer", "get-enrollment-status", (COST, PERF, SUS)),
    Call("ec2", "describe-volumes", (COST, SUS)),
    Call("ec2", "describe-addresses", (COST,)),
    Call("support", "describe-trusted-advisor-checks", (COST, SEC, REL, PERF), args=("--language", "en"),
         global_region="us-east-1", quick=False),
    Call("ce", "get-cost-and-usage", (COST,), optional_cost=True),
)

MAX_ITEMS = "500"

# Operations with a paginator in botocore (measured from paginators-1.json in AWS CLI
# 2.32.8). --max-items is rejected on the others.
PAGINATED = frozenset({
    ("accessanalyzer", "list-analyzers"), ("guardduty", "list-detectors"),
    ("ec2", "describe-security-groups"), ("s3api", "list-buckets"), ("kms", "list-keys"),
    ("backup", "list-backup-plans"), ("rds", "describe-db-instances"),
    ("autoscaling", "describe-auto-scaling-groups"), ("elbv2", "describe-load-balancers"),
    ("dynamodb", "list-tables"), ("cloudwatch", "describe-alarms"),
    ("cloudformation", "list-stacks"), ("logs", "describe-log-groups"),
    ("ssm", "describe-instance-information"), ("ec2", "describe-instances"),
    ("lambda", "list-functions"), ("cloudfront", "list-distributions"),
    ("ec2", "describe-volumes"),
})
TIMEOUT_S = 120


@dataclass
class Result:
    ran: int = 0
    ok: int = 0
    failed: int = 0
    skipped: list[str] = field(default_factory=list)


def aws_command() -> list[str]:
    """The AWS CLI to run. Tests set WA_REVIEW_AWS_CMD to a JSON list (a logging shim)."""
    override = os.environ.get("WA_REVIEW_AWS_CMD")
    if override:
        return json.loads(override)
    found = shutil.which("aws")
    if not found:
        raise FileNotFoundError("aws CLI not found on PATH")
    return [found]


def _cost_args() -> tuple[str, ...]:
    from datetime import date, timedelta
    end = date.today().replace(day=1)
    start = (end - timedelta(days=1)).replace(day=1)
    return ("--time-period", f"Start={start.isoformat()},End={end.isoformat()}",
            "--granularity", "MONTHLY", "--metrics", "UnblendedCost",
            "--group-by", "Type=DIMENSION,Key=SERVICE")


def run_aws(argv: list[str]) -> subprocess.CompletedProcess:
    env = {**os.environ, "AWS_PAGER": "", "AWS_CLI_AUTO_PROMPT": "off"}
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=TIMEOUT_S, env=env)


def collect(review_id: str, profile: str, region: str, mode: str = "quick", include_cost: bool = False) -> Result:
    out_dir = evidence_dir(review_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(review_id)
    base = aws_command()
    result = Result()

    for call in CALLS:
        if mode == "quick" and not call.quick:
            result.skipped.append(f"{call.id}: full mode only")
            continue
        if call.optional_cost and not include_cost:
            result.skipped.append(f"{call.id}: Cost Explorer is opt-in (USD 0.01 per request)")
            continue
        check_operation(call.service, call.operation)
        args = _cost_args() if call.service == "ce" else call.args
        argv = [*base, call.service, call.operation, *args,
                "--profile", profile, "--region", call.global_region or region, "--output", "json"]
        if (call.service, call.operation) in PAGINATED:
            argv += ["--max-items", MAX_ITEMS]
        started = now_iso()
        try:
            proc = run_aws(argv)
            code, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            code, stdout, stderr = -1, "", f"timeout after {TIMEOUT_S}s"
        result.ran += 1
        try:
            body = json.loads(stdout) if stdout.strip() else None
        except json.JSONDecodeError:
            body = None
        status = "ok" if code == 0 else "error"
        result.ok += status == "ok"
        result.failed += status != "ok"
        file_name = f"{call.id}.json"
        size = write_json(out_dir / file_name, {
            "command": " ".join([call.service, call.operation, *args]),
            "region": call.global_region or region,
            "exitCode": code,
            "startedAt": started,
            "response": body,
            "error": stderr.strip()[-2000:] if code != 0 else None,
        })
        ledger.add({
            "id": call.id, "file": f"evidence/{file_name}", "source": "aws-cli",
            "command": f"aws {call.service} {call.operation}", "pillars": list(call.pillars),
            "status": status, "bytes": size, "errorCode": _error_code(stderr) if code != 0 else None,
        })
    return result


def _error_code(stderr: str) -> str | None:
    m = re.search(r"\(([A-Za-z]+(?:Exception|Error|Denied|NotFound|Unauthorized)[A-Za-z]*)\)", stderr)
    if m:
        return m.group(1)
    return "Error" if stderr.strip() else None
