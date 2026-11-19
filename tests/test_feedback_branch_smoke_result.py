import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RESULT_PATH = ROOT / "evaluation/feedback/branch_smoke_v0.1.result.json"
HTTP_RESULT_PATH = ROOT / "evaluation/feedback/branch_smoke_v0.1.admin-http.result.json"


class FeedbackBranchSmokeResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = json.loads(RESULT_PATH.read_text(encoding="utf-8"))
        cls.http_result = json.loads(HTTP_RESULT_PATH.read_text(encoding="utf-8"))

    def test_real_model_exercised_both_nonagree_branches(self) -> None:
        self.assertTrue(self.result["passed"])
        self.assertEqual(self.result["case_count"], 2)
        self.assertEqual(self.result["job_status_counts"], {"succeeded": 2})
        self.assertEqual(
            self.result["verdict_counts"], {"disagree": 1, "unreviewable": 1}
        )

    def test_recommendation_and_monitor_contract(self) -> None:
        self.assertTrue(self.result["disagree_has_recommendation"])
        self.assertFalse(self.result["unreviewable_has_recommendation"])
        self.assertEqual(self.result["monitor_disagreement_count"], 1)
        self.assertEqual(self.result["monitor_unreviewable_count"], 1)

    def test_result_is_content_free_and_not_quality_evidence(self) -> None:
        self.assertFalse(self.result["contains_request_content"])
        self.assertFalse(self.result["quality_claim_allowed"])
        self.assertFalse(self.result["authorizes_learner_exposure"])
        self.assertEqual(
            self.result["scope"], "synthetic_operational_branch_wiring_only"
        )

    def test_admin_http_projection_is_read_only_and_protected(self) -> None:
        self.assertTrue(self.http_result["database_unchanged"])
        self.assertTrue(all(self.http_result["checks"].values()))
        self.assertEqual(
            self.http_result["http"]["unauthenticated_audit_list_status"], 401
        )
        self.assertEqual(
            self.http_result["http"]["model_stopped_readiness_status"], 503
        )
        self.assertEqual(self.http_result["http"]["disabled_health_status"], 503)
        self.assertFalse(self.http_result["quality_claim_allowed"])


if __name__ == "__main__":
    unittest.main()
