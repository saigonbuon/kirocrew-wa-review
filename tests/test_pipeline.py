"""Tests for the steps after evidence collection. Offline: AWS and GitHub CLIs are shims,
and the best practice index is seeded from a fixture.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
import zipfile
from pathlib import Path

from test_collectors import FIXTURE, RID, ROOT, Base

FIX = ROOT / "tests" / "fixtures"
GH_SHIM = ROOT / "tests" / "gh_shim.py"


class Pipeline(Base):
    def setUp(self):
        super().setUp()
        corpus_dir = self.tmp / "data" / "corpus"
        corpus_dir.mkdir(parents=True)
        idx = json.loads((FIX / "corpus-framework.json").read_text(encoding="utf-8"))
        import time
        idx["fetchedEpoch"] = time.time()
        (corpus_dir / "framework.json").write_text(json.dumps(idx), encoding="utf-8")
        self.gh_log = self.tmp / "gh-calls.jsonl"
        os.environ["WA_REVIEW_GH_CMD"] = json.dumps([sys.executable, str(GH_SHIM)])
        os.environ["WA_REVIEW_GH_LOG"] = str(self.gh_log)

    @property
    def rdir(self) -> Path:
        return self.tmp / "data" / "reviews" / RID

    def evaluated(self, mutate=None, **req) -> int:
        self.assertEqual(self.init(**req), 0)
        ev = self.rdir / "evidence"
        ev.mkdir(parents=True, exist_ok=True)
        (ev / "iac-checkov.json").write_text("{}", encoding="utf-8")
        data = json.loads((FIX / "evaluation.json").read_text(encoding="utf-8"))
        if mutate:
            mutate(data)
        (self.rdir / "aws-well-architected-review.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.run.main(["summarize", "--id", RID]), 0)
        return self.run.main(["ingest", "--id", RID])

    def gh_calls(self):
        return [json.loads(x) for x in self.gh_log.read_text(encoding="utf-8").splitlines()] if self.gh_log.exists() else []

    # ---- ingest -------------------------------------------------------------------

    def test_ingest_accepts_valid_output(self):
        self.assertEqual(self.evaluated(aws=None), 0)
        review = json.loads((self.rdir / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(len(review["findings"]), 2)
        self.assertEqual(review["counts"]["HRI"], 1)
        self.assertEqual(review["counts"]["MRI"], 1)
        self.assertEqual(review["findings"][0]["bestPractices"][0]["title"], "Control traffic flow within your network layers")
        self.assertEqual(review["statusCounts"]["Not Implemented"], 3)

    def test_ingest_rejects_invented_bp_id(self):
        self.assertEqual(self.evaluated(lambda d: d["findings"][0].update(bp_ids=["SEC99-BP99"]), aws=None), 2)
        checks = json.loads((self.rdir / "checks.json").read_text(encoding="utf-8"))
        self.assertTrue(any("SEC99-BP99" in e for e in checks["errors"]))

    def test_ingest_rejects_missing_evidence_file(self):
        def mutate(d):
            d["findings"][1]["evidence"] = [{"provenance": "Verified live", "file": "evidence/does-not-exist.json"}]
        self.assertEqual(self.evaluated(mutate, aws=None), 2)

    def test_ingest_rejects_line_past_end_of_file(self):
        self.assertEqual(self.evaluated(lambda d: d["findings"][1]["evidence"][0].update(line=999), aws=None), 2)

    def test_ingest_rejects_bad_enum_and_unknown_plan_ref(self):
        def mutate(d):
            d["findings"][0]["severity"] = "Severe"
            d["remediation_plan"]["strategic"] = [{"finding_ids": ["F-404"], "action": "x"}]
        self.assertEqual(self.evaluated(mutate, aws=None), 2)
        errors = json.loads((self.rdir / "checks.json").read_text(encoding="utf-8"))["errors"]
        self.assertTrue(any("Severe" in e for e in errors))
        self.assertTrue(any("F-404" in e for e in errors))

    def test_evidence_outside_review_and_repo_refused(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("x\n", encoding="utf-8")
        self.assertEqual(self.evaluated(lambda d: d["findings"][1].update(
            evidence=[{"provenance": "Verified live", "file": str(outside)}]), aws=None), 2)

    # ---- render ---------------------------------------------------------------------

    def test_render_md_html_docx(self):
        self.assertEqual(self.evaluated(aws=None), 0)
        self.assertEqual(self.run.main(["render", "--id", RID]), 0)
        rep = self.rdir / "report"
        md = (rep / "report.md").read_text(encoding="utf-8")
        self.assertIn("# Well-Architected Review: fixture", md)
        self.assertIn("F-001: SSH is open to the internet", md)
        self.assertIn("SEC05-BP02", md)
        self.assertNotIn("ops@example.com", md)  # emails are always removed
        html = (rep / "report.html").read_text(encoding="utf-8")
        self.assertTrue(html.startswith("<!doctype html>"))
        self.assertNotIn("<script", html.lower())
        with zipfile.ZipFile(rep / "report.docx") as z:
            self.assertIsNone(z.testzip())
            doc = z.read("word/document.xml").decode("utf-8")
        self.assertIn("SSH is open to the internet", doc)
        self.assertIn("Times New Roman", doc)
        state = json.loads((self.rdir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "done")

    def test_render_redact_accounts(self):
        self.assertEqual(self.evaluated(aws=None), 0)
        self.assertEqual(self.run.main(["render", "--id", RID, "--redact-accounts"]), 0)
        md = (self.rdir / "report" / "report.md").read_text(encoding="utf-8")
        self.assertNotIn("111122223333", md)
        self.assertIn("arn:aws:iam::[account]:role/ops-admin", md)

    # ---- GitHub queue -----------------------------------------------------------------

    def test_github_draft_approve_post_close(self):
        self.assertEqual(self.evaluated(aws=None, github={"repo": "octo/demo", "mode": "draft"}), 0)
        self.assertEqual(self.run.main(["github", "--id", RID, "draft"]), 0)
        queue = json.loads((self.rdir / "github" / "queue.json").read_text(encoding="utf-8"))
        self.assertEqual(len(queue["items"]), 2)
        body = queue["items"][0]["body"]
        self.assertNotIn("111122223333", body)
        self.assertNotIn("ops@example.com", body)
        self.assertIn("SEC05-BP02", body)
        # Nothing is posted before approval, and direct posting is refused in draft mode.
        self.assertEqual(self.run.main(["github", "--id", RID, "post"]), 0)
        self.assertEqual([c for c in self.gh_calls() if c[:2] == ["issue", "create"]], [])
        self.assertEqual(self.run.main(["github", "--id", RID, "post", "--direct"]), 2)
        self.assertEqual(self.run.main(["github", "--id", RID, "approve", "--n", "1"]), 0)
        self.assertEqual(self.run.main(["github", "--id", RID, "post"]), 0)
        self.assertEqual(self.run.main(["github", "--id", RID, "post"]), 0)  # idempotent
        creates = [c for c in self.gh_calls() if c[:2] == ["issue", "create"]]
        self.assertEqual(len(creates), 1)
        self.assertEqual(creates[0][creates[0].index("--repo") + 1], "octo/demo")
        self.assertEqual(self.run.main(["github", "--id", RID, "close-all"]), 0)
        closes = [c for c in self.gh_calls() if c[:2] == ["issue", "close"]]
        self.assertEqual(len(closes), 1)
        queue = json.loads((self.rdir / "github" / "queue.json").read_text(encoding="utf-8"))
        self.assertEqual([i["state"] for i in queue["items"]], ["closed", "draft"])

    def test_github_direct_mode_posts_all(self):
        self.assertEqual(self.evaluated(aws=None, github={"repo": "octo/demo", "mode": "direct"}), 0)
        self.run.main(["github", "--id", RID, "draft"])
        self.assertEqual(self.run.main(["github", "--id", RID, "post", "--direct"]), 0)
        self.assertEqual(len([c for c in self.gh_calls() if c[:2] == ["issue", "create"]]), 2)

    def test_init_rejects_bad_github_repo(self):
        self.assertEqual(self.init(github={"repo": "not a repo"}), 2)

    # ---- drift and app scan -------------------------------------------------------------

    def test_drift_maps_stack_and_flags_unmanaged(self):
        self.assertEqual(self.init(), 0)
        self.assertEqual(self.run.main(["preflight", "--id", RID]), 0)
        self.assertEqual(self.run.main(["collect", "--id", RID]), 0)
        self.assertEqual(self.run.main(["drift", "--id", RID]), 0)
        d = json.loads((self.rdir / "evidence" / "drift.json").read_text(encoding="utf-8"))
        stacks = {s["stack"]: s for s in d["stacks"]}
        self.assertEqual(stacks["fixture-stack"]["repoTemplate"], "template.yaml")
        self.assertEqual(stacks["fixture-stack"]["onlyInStack"], ["Alarm (AWS::CloudWatch::Alarm)"])
        self.assertIsNone(stacks["console-made"]["repoTemplate"])
        self.assertEqual(d["summary"]["stacksDrifted"], ["fixture-stack"])
        lam = next(i for i in d["inventory"] if i["type"] == "AWS::Lambda::Function")
        self.assertEqual((lam["inAccount"], lam["declaredInRepo"], lam["possiblyUnmanaged"]), (3, 1, 2))
        for argv in self.calls():
            import aws_readonly
            aws_readonly.check_operation(argv[0], argv[1])

    def test_app_scan_heuristics(self):
        self.assertEqual(self.init(aws=None, repo=str(FIX / "app-basic")), 0)
        self.assertEqual(self.run.main(["app", "--id", RID, "--no-secrets"]), 0)
        a = json.loads((self.rdir / "evidence" / "app-scan.json").read_text(encoding="utf-8"))
        rules = {r["id"]: r for r in a["rules"]}
        self.assertEqual(rules["http-no-timeout"]["samples"], ["app.py:11"])  # line 18 has timeout=
        self.assertEqual(rules["swallowed-exception"]["samples"], ["app.py:13"])
        self.assertEqual(rules["print-logging"]["count"], 1)
        self.assertEqual(rules["hardcoded-region"]["count"], 1)
        self.assertEqual(rules["python-boto3"]["samples"], ["app.py"])
        self.assertEqual(a["manifestsWithoutLock"], ["package.json"])
        self.assertEqual(a["unpinnedRequirements"], [{"file": "requirements.txt", "unpinned": 1}])
        self.assertEqual(a["languages"], {"Python": 1})
        self.assertEqual(self.calls(), [])

    # ---- upstream pinning ---------------------------------------------------------------

    def test_upstream_refuses_modified_file(self):
        import upstream
        root = upstream.skill_dir()
        for rel in upstream.FILES:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(b"tampered")
        original = upstream.urllib.request.urlopen

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"still tampered"
        upstream.urllib.request.urlopen = lambda *a, **k: Resp()
        try:
            with self.assertRaises(ValueError):
                upstream.ensure()
        finally:
            upstream.urllib.request.urlopen = original

    def test_blob_sha_matches_git(self):
        import upstream
        self.assertEqual(upstream.blob_sha(b"hello\n"), "ce013625030ba8dba906f756967f9e9ca394464a")


class Redaction(unittest.TestCase):
    def test_rules(self):
        sys.path.insert(0, str(ROOT / "collectors"))
        from redact import redact
        text = ("key AKIAABCDEFGHIJKLMNOP, mail a.b@example.org, acct 123456789012, "
                "arn:aws:lambda:ap-southeast-1:123456789012:function:billing-api, ip 10.1.2.3, open 0.0.0.0")
        out, counts = redact(text)
        for leaked in ("AKIAABCDEFGHIJKLMNOP", "a.b@example.org", "123456789012", "10.1.2.3"):
            self.assertNotIn(leaked, out)
        self.assertIn("arn:aws:lambda:ap-southeast-1:[account]:function/billing-api", out)
        self.assertIn("0.0.0.0", out)
        self.assertEqual(counts["account-id"], 1)
        kept, _ = redact("acct 123456789012", account_ids=False)
        self.assertIn("123456789012", kept)


if __name__ == "__main__":
    unittest.main()
