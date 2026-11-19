import json
import unittest
from pathlib import Path


RESULT = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "evaluation/feedback/dual_model_lifecycle_v0.1.result.json"
    ).read_text(encoding="utf-8")
)


class FeedbackDualModelLifecycleResultTests(unittest.TestCase):
    def test_final_lifecycle_passed_after_recorded_fail_closed_attempt(self):
        self.assertTrue(RESULT["passed"])
        self.assertFalse(RESULT["initial_attempt"]["passed"])
        self.assertTrue(RESULT["initial_attempt"]["rollback_completed"])
        self.assertTrue(RESULT["managed_start"]["preflight_passed"])

    def test_start_kept_worker_and_all_feature_flags_disabled(self):
        start = RESULT["managed_start"]
        self.assertEqual(start["worker_service"], "inactive")
        self.assertFalse(start["judgment_enabled"])
        self.assertFalse(start["judgment_shadow_enabled"])
        self.assertFalse(start["feedback_audit_enabled"])

    def test_stop_left_no_services_ports_or_database_mutation(self):
        stop = RESULT["managed_stop"]
        service_names = (
            "judgment_model_service", "feedback_model_service",
            "api_service", "worker_service",
        )
        self.assertTrue(all(stop[name] == "inactive" for name in service_names))
        self.assertEqual(stop["stop_errors"], [])
        self.assertTrue(stop["ports_1234_1235_8001_empty"])
        self.assertTrue(RESULT["database_unchanged"])

    def test_result_is_content_free_and_not_quality_evidence(self):
        self.assertFalse(RESULT["contains_request_content"])
        self.assertFalse(RESULT["quality_claim_allowed"])
        self.assertFalse(RESULT["authorizes_learner_exposure"])


if __name__ == "__main__":
    unittest.main()
