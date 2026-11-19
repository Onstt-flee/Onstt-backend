import json
import tempfile
import unittest
from pathlib import Path

from scripts.admit_feedback_bounded_batch import admission
from tests.test_feedback_actual_shadow import build_source


class FeedbackBoundedBatchAdmissionTests(unittest.TestCase):
    def test_insufficient_sample_fails_closed_without_inference(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.sqlite3"
            build_source(source, 4)
            result = admission(source, sample_size=5)
        self.assertTrue(result["passed"])
        self.assertFalse(result["admitted"])
        self.assertEqual(result["reason"], "insufficient_eligible_judgments")
        self.assertEqual(result["eligible_count"], 4)
        self.assertFalse(result["lifecycle_started"])
        self.assertEqual(result["model_inference_count"], 0)
        self.assertTrue(result["source_database_unchanged"])
        self.assertIsNone(result["selection_sha256"])

    def test_exact_sample_is_admitted_without_exposing_content(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.sqlite3"
            build_source(source, 5)
            first = admission(source, sample_size=5)
            second = admission(source, sample_size=5)
        self.assertTrue(first["admitted"])
        self.assertEqual(first["eligible_count"], 5)
        self.assertEqual(first["selection_sha256"], second["selection_sha256"])
        serialized = json.dumps(first, ensure_ascii=False)
        self.assertNotIn("今日は公園に行きます", serialized)
        self.assertFalse(first["contains_request_content"])

    def test_rejects_unbounded_or_invalid_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.sqlite3"
            build_source(source, 1)
            for size in (0, 11):
                with self.subTest(size=size):
                    with self.assertRaisesRegex(ValueError, "between 1 and 10"):
                        admission(source, sample_size=size)


if __name__ == "__main__":
    unittest.main()
