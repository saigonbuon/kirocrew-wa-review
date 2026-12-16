"""M2 tests. Run: python -m unittest discover -s tests -v

No test reaches AWS: the AWS CLI is replaced by tests/aws_shim.py, and the IaC test
also points AWS_PROFILE at a profile that does not exist.
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "tests" / "aws_shim.py"
FIXTURE = ROOT / "tests" / "fixtures" / "iac-basic"
sys.path.insert(0, str(ROOT / "collectors"))

RID = "wr-20261216-120000"


class Base(unittest.TestCase):
    def setUp(self):
        scratch = os.environ.get("KIROCREW_SCRATCH") or tempfile.gettempdir()
        self.tmp = Path(tempfile.mkdtemp(dir=scratch, prefix="wa-review-test-"))
        self.log = self.tmp / "aws-calls.jsonl"
        self.env_before = dict(os.environ)
        os.environ.update({
            "WA_REVIEW_DATA": str(self.tmp / "data"),
            "WA_REVIEW_AWS_CMD": json.dumps([sys.executable, str(SHIM)]),
            "WA_REVIEW_SHIM_LOG": str(self.log),
            "AWS_PROFILE": "wa-review-test-profile-that-does-not-exist",
            "AWS_EC2_METADATA_DISABLED": "true",
        })
        # Modules bind DATA_HOME at import time, so reload all of them, dependencies first.
        for mod in ("common", "redact", "corpus", "upstream", "aws_readonly", "iac_scan", "app_scan", "drift",
                    "findings", "render", "github", "run"):
            if mod in sys.modules:
                importlib.reload(sys.modules[mod])
            else:
                importlib.import_module(mod)
        import run
        self.run = run

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env_before)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line]

    def init(self, **over) -> int:
        req = {"id": RID, "workload": "fixture", "mode": "quick",
               "aws": {"profile": "fixture", "region": "ap-southeast-1", "expectedAccountId": "111122223333"},
               "repo": str(FIXTURE), "pillars": [], "lenses": []}
        req.update(over)
        path = self.tmp / "request.json"
        path.write_text(json.dumps(req), encoding="utf-8")
        return self.run.main(["init", "--request", str(path)])


class ReadOnlyGate(Base):
    def test_every_call_passes_gate(self):
        import aws_readonly
        for call in aws_readonly.CALLS:
            aws_readonly.check_operation(call.service, call.operation)

    def test_writes_and_secret_reads_refused(self):
        import aws_readonly
        for svc, op in [("s3api", "put-object"), ("iam", "create-user"), ("ec2", "terminate-instances"),
                        ("secretsmanager", "get-secret-value"), ("ssm", "get-parameter"),
                        ("s3api", "get-object"), ("ecr", "get-login-password"), ("lambda", "get-function"),
                        ("wellarchitected", "create-workload"), ("ec2", "get-password-data")]:
            with self.assertRaises(aws_readonly.NotReadOnly, msg=f"{svc} {op}"):
                aws_readonly.check_operation(svc, op)

    def test_paginated_set_is_subset_of_calls(self):
        import aws_readonly
        names = {(c.service, c.operation) for c in aws_readonly.CALLS}
        self.assertTrue(aws_readonly.PAGINATED <= names)


class Preflight(Base):
    def test_account_mismatch_stops_and_collect_refuses(self):
        self.assertEqual(self.init(), 0)
        os.environ["WA_REVIEW_SHIM_ACCOUNT"] = "999988887777"
        self.assertEqual(self.run.main(["preflight", "--id", RID]), 2)
        state = json.loads((self.tmp / "data" / "reviews" / RID / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "preflight-failed")
        self.assertEqual(self.run.main(["collect", "--id", RID]), 2)
        self.assertEqual([c[:2] for c in self.calls()], [["sts", "get-caller-identity"]])

    def test_invalid_review_id_refused(self):
        self.assertEqual(self.init(id="../escape"), 2)


class Collect(Base):
    def test_collect_quick_is_read_only_and_scoped(self):
        import aws_readonly
        self.assertEqual(self.init(), 0)
        self.assertEqual(self.run.main(["preflight", "--id", RID]), 0)
        self.assertEqual(self.run.main(["collect", "--id", RID]), 0)
        calls = self.calls()[1:]  # first is sts
        quick = [c for c in aws_readonly.CALLS if c.quick and not c.optional_cost]
        self.assertEqual(len(calls), len(quick))
        for argv in calls:
            aws_readonly.check_operation(argv[0], argv[1])
            self.assertEqual(argv[argv.index("--profile") + 1], "fixture")
            self.assertIn("--region", argv)
            if "--max-items" in argv:
                self.assertIn((argv[0], argv[1]), aws_readonly.PAGINATED)
        ops = {(a[0], a[1]) for a in calls}
        self.assertNotIn(("ce", "get-cost-and-usage"), ops)
        self.assertNotIn(("support", "describe-trusted-advisor-checks"), ops)
        ledger = json.loads((self.tmp / "data" / "reviews" / RID / "evidence" / "_ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(sum(1 for r in ledger["evidence"] if r["source"] == "aws-cli"), len(quick) + 1)

    def test_full_mode_records_trusted_advisor_error(self):
        self.assertEqual(self.init(mode="full"), 0)
        self.run.main(["preflight", "--id", RID])
        self.assertEqual(self.run.main(["collect", "--id", RID]), 0)
        ledger = json.loads((self.tmp / "data" / "reviews" / RID / "evidence" / "_ledger.json").read_text(encoding="utf-8"))
        ta = next(r for r in ledger["evidence"] if r["id"] == "aws-support-describe-trusted-advisor-checks")
        self.assertEqual(ta["status"], "error")
        self.assertEqual(ta["errorCode"], "SubscriptionRequiredException")


@unittest.skipUnless(os.environ.get("WA_REVIEW_RUN_CHECKOV") == "1", "set WA_REVIEW_RUN_CHECKOV=1 to run Checkov")
class IacScan(Base):
    def test_iac_scan_makes_no_aws_calls(self):
        self.assertEqual(self.init(aws=None), 0)
        self.assertEqual(self.run.main(["iac", "--id", RID]), 0)
        self.assertEqual(self.calls(), [])
        out = json.loads((self.tmp / "data" / "reviews" / RID / "evidence" / "iac-checkov.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(out["frameworks"]), ["cloudformation", "terraform"])
        self.assertGreater(out["summary"]["failed"], 0)
        self.assertGreater(out["summary"]["passed"], 0)
        ids = {r["checkId"] for r in out["failed"]}
        self.assertIn("CKV_AWS_24", ids)  # SSH open to 0.0.0.0/0
        self.assertEqual(self.run.main(["summarize", "--id", RID]), 0)
        review = json.loads((self.tmp / "data" / "reviews" / RID / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(review["findings"], [])
        self.assertGreater(review["coverage"]["security"]["iacFailed"], 0)
        print("\nIAC_COUNTS", json.dumps({"failed": out["summary"]["failed"], "passed": out["summary"]["passed"],
                                         "byPillar": out["summary"]["byPillar"]}))


if __name__ == "__main__":
    unittest.main()
