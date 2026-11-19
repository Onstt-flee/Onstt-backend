import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FeedbackActualBoundedResultTests(unittest.TestCase):
    def test_recorded_batch_is_complete_private_and_operational_only(self):
        for version, expected in (("v0.1", 5), ("v0.2", 10), ("v0.3", 10), ("v0.4", 7)):
            with self.subTest(version=version):
                manifest = json.loads((ROOT / f"evaluation/feedback/bounded_actual_{version}.inputs.manifest.json").read_text(encoding="utf-8"))
                result = json.loads((ROOT / f"evaluation/feedback/bounded_actual_{version}.result.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["input_count"], expected)
                self.assertEqual(manifest["exact_prior_overlap_count"], 0)
                self.assertEqual(result["inputs_sha256"], manifest["private_inputs_sha256"])
                self.assertEqual(result["judgment"]["contract_valid"], expected)
                self.assertEqual(result["judgment"]["contract_invalid"], 0)
                self.assertEqual(result["feedback"]["audit_count"], expected)
                self.assertEqual(result["feedback"]["job_status_counts"], {"succeeded": expected})
                self.assertTrue(result["integrity"]["judgments_unchanged"])
                self.assertTrue(result["source_integrity"]["database_unchanged"])
                self.assertTrue(result["lifecycle"]["all_services_stopped"])
                self.assertTrue(result["lifecycle"]["feature_flags_remained_disabled"])
                self.assertFalse(result["quality_claim_allowed"])
                self.assertFalse(result["contains_source_text"])
                self.assertFalse(result["contains_user_ids"])
                self.assertEqual(result["feedback"]["verdict_counts"], {"agree": expected})
        self.assertEqual(manifest["excluded_combined_unique_input_count"], 168)


if __name__ == "__main__":
    unittest.main()
