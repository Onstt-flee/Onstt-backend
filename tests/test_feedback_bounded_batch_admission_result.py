import json
import unittest
from pathlib import Path


RESULT = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "evaluation/feedback/bounded_batch_admission_v0.1.result.json"
    ).read_text(encoding="utf-8")
)


class FeedbackBoundedBatchAdmissionResultTests(unittest.TestCase):
    def test_real_database_is_not_admitted_with_only_one_eligible_row(self):
        self.assertTrue(RESULT["passed"])
        self.assertFalse(RESULT["admitted"])
        self.assertEqual(RESULT["required_count"], 5)
        self.assertEqual(RESULT["eligible_count"], 1)
        self.assertEqual(RESULT["reason"], "insufficient_eligible_judgments")
        self.assertIsNone(RESULT["selection_sha256"])

    def test_rejection_did_not_start_or_mutate_anything(self):
        self.assertFalse(RESULT["lifecycle_started"])
        self.assertEqual(RESULT["model_inference_count"], 0)
        self.assertTrue(RESULT["source_database_unchanged"])
        self.assertFalse(RESULT["contains_request_content"])
        self.assertFalse(RESULT["quality_claim_allowed"])
        self.assertFalse(RESULT["authorizes_learner_exposure"])


if __name__ == "__main__":
    unittest.main()
