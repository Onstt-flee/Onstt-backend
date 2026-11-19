import json
import unittest
from pathlib import Path


RESULT = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "evaluation/feedback/bounded_shadow_v0.1.result.json"
    ).read_text(encoding="utf-8")
)


class FeedbackBoundedShadowResultTests(unittest.TestCase):
    def test_recorded_run_is_fixed_and_complete(self):
        self.assertTrue(RESULT["passed"])
        self.assertEqual(RESULT["case_count"], 2)
        self.assertEqual(
            RESULT["verdict_counts"], {"disagree": 1, "unreviewable": 1}
        )
        self.assertEqual(RESULT["audit_count"], 2)

    def test_recorded_run_preserves_safety_boundaries(self):
        self.assertFalse(RESULT["worker_started"])
        self.assertTrue(RESULT["feature_flags_remained_disabled"])
        self.assertTrue(RESULT["all_services_stopped"])
        self.assertTrue(RESULT["staging_database_unchanged"])
        self.assertFalse(RESULT["contains_request_content"])
        self.assertFalse(RESULT["quality_claim_allowed"])
        self.assertFalse(RESULT["authorizes_learner_exposure"])


if __name__ == "__main__":
    unittest.main()
