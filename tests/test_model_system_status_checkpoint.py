import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
STATUS = ROOT / "docs/MODEL_SYSTEM_STATUS_2026-10-22.md"


class ModelSystemStatusCheckpointTests(unittest.TestCase):
    def test_model_policy_and_admission_match_current_status(self):
        text = STATUS.read_text(encoding="utf-8")
        policy = json.loads(
            (ROOT / "evaluation/feedback/model_policy_v0.1.result.json").read_text(encoding="utf-8")
        )
        admission = json.loads(
            (ROOT / "evaluation/feedback/training_admission_v0.1.result.json").read_text(encoding="utf-8")
        )
        self.assertIsNone(policy["production_model"])
        self.assertFalse(policy["learner_exposure_allowed"])
        self.assertEqual(policy["shadow_model_alias"], "feedback-qwen3-8b-v08-stage2-recovery-style")
        self.assertEqual(admission["status"], "not_ready")
        self.assertEqual(admission["eligible_distinct_judgment_count"], 0)
        self.assertEqual(admission["minimum_distinct_judgments"], 100)
        self.assertIn("현재 적격 판단: 0/100", text)
        self.assertIn("실제 추론 0회", text)
        self.assertIn("운영 승인 모델 없음", text)

    def test_bounded_actual_totals_match_checkpoint(self):
        text = STATUS.read_text(encoding="utf-8")
        total = contract = audits = agrees = 0
        for version in ("v0.1", "v0.2", "v0.3", "v0.4"):
            result = json.loads(
                (ROOT / f"evaluation/feedback/bounded_actual_{version}.result.json").read_text(encoding="utf-8")
            )
            total += result["input_count"]
            contract += result["judgment"]["contract_valid"]
            audits += result["feedback"]["audit_count"]
            agrees += result["feedback"]["verdict_counts"].get("agree", 0)
        self.assertEqual((total, contract, audits, agrees), (32, 32, 32, 32))
        self.assertIn("| 합계 | 32 | 32/32 | 32/32 | agree 32 |", text)
        self.assertIn("사람 또는 일본어 전문가 인증", text)


if __name__ == "__main__":
    unittest.main()
