"""Regression checks for the real single-audit isolated smoke result."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "evaluation/feedback/single_audit_smoke_v0.1.result.json"


class FeedbackSingleAuditSmokeResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads(RESULT.read_text())

    def test_one_job_and_one_audit_succeeded(self):
        self.assertTrue(self.result["passed"])
        self.assertEqual(self.result["job_delta"], 1)
        self.assertEqual(self.result["audit_delta"], 1)
        self.assertEqual(self.result["job_status"], "succeeded")
        self.assertEqual(self.result["job_attempts"], 1)
        self.assertIn(self.result["verdict"], {"agree", "disagree", "unreviewable"})
        self.assertGreater(self.result["latency_ms"], 0)

    def test_source_and_judgment_are_immutable(self):
        self.assertTrue(self.result["source_database_unchanged"])
        self.assertEqual(
            self.result["source_database_sha256_before"],
            self.result["source_database_sha256_after"],
        )
        self.assertTrue(self.result["judgments_unchanged"])
        self.assertEqual(
            self.result["judgment_snapshot_before_sha256"],
            self.result["judgment_snapshot_after_sha256"],
        )

    def test_summary_is_content_free_and_not_an_approval(self):
        self.assertFalse(self.result["contains_request_content"])
