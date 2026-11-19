import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from evaluation.judgment.dataset import load_records
from scripts.bind_feedback_retraining_candidate import bind_candidate
from scripts.execute_feedback_holdout_v0_6_once import execute_once
from tests.test_feedback_candidate_binding import write_adapter
from tests.test_feedback_retraining_trainer import write_plan

ROOT = Path(__file__).resolve().parents[1]
HOLDOUT = ROOT / "evaluation/judgment/holdout_v0.6.jsonl"


def _key(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def perfect_transport():
    expected = {}
    for row in load_records(HOLDOUT):
        gold = row["expected"]
        error_types = []
        for edit in gold["edits"]:
            if edit["error_type"] not in error_types:
                error_types.append(edit["error_type"])
        expected[_key(row["input"])] = {
            "decision": gold["decision"],
            "corrected_text": gold["corrected_text"],
            "error_types": error_types,
            "reason_ko": gold["reason_ko"],
        }
    seen = []

    def transport(**kwargs):
        request = kwargs["request_body"]
        self_input = json.loads(request["messages"][1]["content"])
        assert set(self_input) == {"text", "context", "learner_level"}
        assert "expected" not in request["messages"][1]["content"]
        seen.append(self_input)
        raw = json.dumps(expected[_key(self_input)], ensure_ascii=False)
        return {
            "transport_success": True,
            "http_status": 200,
            "raw_text": raw,
            "raw_response": "{}",
            "usage": None,
            "error": None,
            "latency_ms": 1.0,
        }

    return transport, seen


class FeedbackHoldoutSingleUseExecutionTests(unittest.TestCase):
    def _bound(self, directory: Path):
        plan, adapter = write_plan(directory)
        write_adapter(plan, adapter)
        bound = directory / "bound.json"
        bind_candidate(plan, adapter, bound, alias="candidate-v01")
        return bound, adapter

    def _paths(self, directory: Path):
        return {
            "output_path": directory / "private" / "run.jsonl",
            "claim_path": directory / "private" / "claim.json",
            "result_path": directory / "private" / "result.json",
            "receipt_path": directory / "private" / "receipt.json",
        }

    def test_complete_holdout_is_scored_and_cannot_be_run_twice(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            bound, _ = self._bound(directory)
            paths = self._paths(directory)
            transport, seen = perfect_transport()
            result = execute_once(
                bound_protocol_path=bound,
                endpoint="http://127.0.0.1:1234/v1/chat/completions",
                model="candidate-v01",
                transport=transport,
                **paths,
            )
            self.assertEqual(result["status"], "consumed_success")
            self.assertEqual(result["records"], 120)
            self.assertEqual(result["contract_valid"], 120)
            self.assertTrue(result["eligible"])
            self.assertEqual(len(seen), 120)
            receipt = json.loads(paths["receipt_path"].read_text(encoding="utf-8"))
            self.assertEqual(receipt["holdout_inference_count"], 120)
            self.assertFalse(receipt["automatic_rerun_allowed"])
            with self.assertRaisesRegex(FileExistsError, "single-use artifact"):
                execute_once(
                    bound_protocol_path=bound,
                    endpoint="http://127.0.0.1:1234/v1/chat/completions",
                    model="candidate-v01",
                    transport=transport,
                    **paths,
                )
            self.assertEqual(len(seen), 120)

    def test_scoring_failure_marks_attempt_consumed_and_blocks_rerun(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            bound, _ = self._bound(directory)
            paths = self._paths(directory)
            transport, seen = perfect_transport()

            def broken_score(*args, **kwargs):
                raise RuntimeError("synthetic scoring failure")

            with self.assertRaisesRegex(RuntimeError, "synthetic scoring failure"):
                execute_once(
                    bound_protocol_path=bound,
                    endpoint="http://127.0.0.1:1234/v1/chat/completions",
                    model="candidate-v01",
                    transport=transport,
                    score_function=broken_score,
                    **paths,
                )
            self.assertEqual(len(seen), 120)
            receipt = json.loads(paths["receipt_path"].read_text(encoding="utf-8"))
            self.assertEqual(receipt["status"], "consumed_failed")
            self.assertEqual(receipt["failure_type"], "RuntimeError")
            self.assertFalse(receipt["automatic_rerun_allowed"])
            with self.assertRaises(FileExistsError):
                execute_once(
                    bound_protocol_path=bound,
                    endpoint="http://127.0.0.1:1234/v1/chat/completions",
                    model="candidate-v01",
                    transport=transport,
                    **paths,
                )

    def test_adapter_tamper_is_rejected_before_claim(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            bound, adapter = self._bound(directory)
            paths = self._paths(directory)
            (adapter / "adapter_model.safetensors").write_bytes(b"tampered")
            transport, seen = perfect_transport()
            with self.assertRaisesRegex(ValueError, "adapter file hash mismatch"):
                execute_once(
                    bound_protocol_path=bound,
                    endpoint="http://127.0.0.1:1234/v1/chat/completions",
                    model="candidate-v01",
                    transport=transport,
                    **paths,
                )
            self.assertFalse(paths["claim_path"].exists())
            self.assertEqual(seen, [])

    def test_direct_script_help_resolves_project_modules(self):
        script = ROOT / "scripts/execute_feedback_holdout_v0_6_once.py"
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                [sys.executable, str(script), "--help"],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--acknowledge-single-use-holdout", completed.stdout)


if __name__ == "__main__":
    unittest.main()
