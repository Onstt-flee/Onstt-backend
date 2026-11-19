"""Regression checks for the single-audit protected HTTP smoke."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "evaluation/feedback/single_audit_smoke_v0.1.admin-http.result.json"


class FeedbackSingleAuditAdminHttpResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads(RESULT.read_text())

    def test_access_control_and_fail_closed_states_pass(self):
        result = self.result
        self.assertEqual(result["scope"], "single_audit_isolated_smoke")
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(result["http"]["unauthenticated_audit_list_status"], 401)
        self.assertEqual(result["http"]["authenticated_audit_list_status"], 200)
        self.assertEqual(result["http"]["authenticated_detail_status"], 200)
        self.assertEqual(result["http"]["succeeded_job_retry_status"], 409)
        self.assertEqual(result["http"]["model_stopped_readiness_status"], 503)
        self.assertEqual(result["http"]["disabled_health_status"], 503)

    def test_projections_do_not_expose_source_content(self):
        projections = self.result["projections"]
        self.assertEqual(projections["audit_list_count"], 1)
        self.assertFalse(projections["audit_list_contains_content_keys"])
        self.assertFalse(projections["health_contains_request_content"])
        self.assertFalse(projections["detail_contains_source_text"])

    def test_database_is_immutable_and_result_is_not_quality_approval(self):
        result = self.result
        self.assertTrue(result["database_unchanged"])
        self.assertEqual(
            result["database_sha256_before"], result["database_sha256_after"]
        )
        self.assertFalse(result["quality_claim_allowed"])
        self.assertIn("not a language-quality", result["limitations"])


if __name__ == "__main__":
    unittest.main()
