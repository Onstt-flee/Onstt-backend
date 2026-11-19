import json
from pathlib import Path
import tempfile
import unittest

from scripts.export_feedback_review_candidates import export


ROOT = Path(__file__).resolve().parents[1]


class FeedbackReviewCandidateTests(unittest.TestCase):
    def test_recorded_projection_is_content_free_and_not_training_approved(self):
        result = json.loads(
            (ROOT / "evaluation/feedback/review_candidates_v0.1.result.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(result["review_alert_count"], 3)
        self.assertEqual(result["training_candidate_count"], 0)
        self.assertEqual(result["excluded_group_counts"]["emerging"], 2)
        self.assertEqual(result["excluded_group_counts"]["unreviewable"], 1)
        self.assertFalse(result["automatic_training_allowed"])
        self.assertFalse(result["automatic_deployment_allowed"])
        self.assertFalse(result["quality_claim_allowed"])
        self.assertFalse(result["learner_exposure_allowed"])
        self.assertTrue(result["source_database_unchanged"])
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("text", serialized.lower())
        keys = set()
        pending = [result]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                keys.update(value)
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
        self.assertNotIn("user_id", keys)
        self.assertNotIn("stt_text", keys)
        self.assertNotIn("corrected_text", keys)

    def test_export_refuses_to_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result.json"
            output.write_text("{}", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                export(Path(directory) / "missing.db", output)

    def test_recorded_http_smoke_is_authenticated_content_free_and_fail_closed(self):
        result = json.loads(
            (ROOT / "evaluation/feedback/review_candidates_v0.1.admin-http.result.json")
            .read_text(encoding="utf-8")
        )
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(result["http"]["unauthenticated_audit_list_status"], 401)
        self.assertEqual(result["http"]["authenticated_candidate_list_status"], 200)
        self.assertEqual(result["http"]["authenticated_training_readiness_status"], 200)
        self.assertEqual(result["http"]["disabled_health_status"], 503)
        self.assertEqual(result["projections"]["candidate_review_alert_count"], 3)
        self.assertEqual(result["projections"]["candidate_training_candidate_count"], 0)
        self.assertFalse(result["projections"]["candidate_contains_content_keys"])
        self.assertEqual(result["projections"]["training_admission_status"], "not_ready")
        self.assertFalse(result["projections"]["training_dataset_generation_allowed"])
        self.assertTrue(result["database_unchanged"])
        self.assertFalse(result["quality_claim_allowed"])

    def test_recorded_training_admission_is_not_ready_and_content_free(self):
        result = json.loads(
            (ROOT / "evaluation/feedback/training_admission_v0.1.result.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(result["status"], "not_ready")
        self.assertEqual(result["eligible_distinct_judgment_count"], 0)
        self.assertEqual(result["minimum_distinct_judgments"], 100)
        self.assertFalse(result["dataset_generation_allowed"])
        self.assertFalse(result["automatic_training_allowed"])
        self.assertFalse(result["automatic_deployment_allowed"])
        self.assertTrue(result["requires_new_holdout_before_training"])
        self.assertTrue(result["source_database_unchanged"])
        self.assertFalse(result["contains_request_content"])
        self.assertFalse(result["contains_user_ids"])


if __name__ == "__main__":
    unittest.main()
