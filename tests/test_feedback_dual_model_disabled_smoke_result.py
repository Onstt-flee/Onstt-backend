"""Regression checks for the content-free dual-model disabled smoke result."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "evaluation/feedback/dual_model_disabled_smoke_v0.1.result.json"


class FeedbackDualModelDisabledSmokeResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads(RESULT.read_text())

    def test_result_passes_without_quality_or_exposure_claims(self):
        self.assertTrue(self.result["passed"])
        self.assertFalse(self.result["contains_request_content"])
        self.assertFalse(self.result["authorizes_learner_exposure"])
        self.assertFalse(self.result["authorizes_production_promotion"])
        self.assertIn("no language-quality claim", self.result["limitations"])

    def test_models_and_disabled_http_contract_are_recorded(self):
        self.assertTrue(self.result["models"]["both_aliases_ready"])
        self.assertEqual(self.result["models"]["kv_cache_bytes_each"], 2 * 1024**3)
        self.assertEqual(self.result["models"]["max_sequences_each"], 1)
        self.assertEqual(self.result["http"]["openapi_status"], 200)
        self.assertEqual(self.result["http"]["judgment_ready_status"], 200)
        self.assertEqual(self.result["http"]["feedback_unauthorized_status"], 401)
        self.assertEqual(self.result["http"]["feedback_disabled_health_status"], 503)
        self.assertEqual(self.result["http"]["feedback_disabled_ready_status"], 503)

    def test_smoke_is_read_only_and_restores_safe_state(self):
        database = self.result["database"]
        self.assertEqual(database["sha256_before"], database["sha256_after"])
        self.assertTrue(database["byte_identical"])
        self.assertTrue(database["row_counts_identical"])
        self.assertEqual(database["feedback_audit_jobs"], 0)
        self.assertEqual(database["feedback_audits"], 0)
        self.assertTrue(self.result["worker"]["disabled_fail_closed"])
        self.assertEqual(self.result["service_state_after"], "inactive")
        self.assertFalse(self.result["feature_flags_after"]["judgment_enabled"])
        self.assertFalse(self.result["feature_flags_after"]["feedback_audit_enabled"])
