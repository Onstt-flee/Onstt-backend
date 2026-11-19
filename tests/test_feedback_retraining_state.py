import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine

import models
from scripts.check_feedback_retraining_state import (
    ADAPTER_FILES,
    ARTIFACTS,
    inspect_database,
    inspect_state,
)

ROOT = Path(__file__).resolve().parents[1]


def ready_admission():
    return {
        "status": "ready",
        "eligible_distinct_judgment_count": 100,
        "minimum_distinct_judgments": 100,
        "candidate_set_sha256": "a" * 64,
    }


class FeedbackRetrainingStateTests(unittest.TestCase):
    def test_actual_shape_not_ready_is_read_only_and_creates_no_run_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            database = directory / "source.sqlite3"
            engine = create_engine(f"sqlite:///{database}")
            models.Base.metadata.create_all(engine)
            engine.dispose()
            run_root = directory / "missing-run-root"
            before = database.read_bytes()
            result = inspect_database(database, run_root)
            self.assertEqual(result["stage"], "awaiting_admission")
            self.assertEqual(result["next_action"], "accumulate_distinct_eligible_disagreements")
            self.assertEqual(result["admission"]["eligible_distinct_judgment_count"], 0)
            self.assertFalse(result["run_root_exists"])
            self.assertFalse(run_root.exists())
            self.assertEqual(database.read_bytes(), before)

    def test_ready_pipeline_reports_each_manual_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch("scripts.check_feedback_retraining_state.training_admission", return_value=ready_admission()):
                self.assertEqual(inspect_state(None, root)["stage"], "ready_to_materialize")
                for key in ("feedback_jsonl", "feedback_manifest"):
                    (root / ARTIFACTS[key]).write_text("{}\n", encoding="utf-8")
                self.assertEqual(inspect_state(None, root)["stage"], "ready_to_mix_anchors")
                for key in ("mixture_jsonl", "mixture_manifest"):
                    (root / ARTIFACTS[key]).write_text("{}\n", encoding="utf-8")
                self.assertEqual(inspect_state(None, root)["stage"], "ready_to_prepare_plan")
                (root / ARTIFACTS["plan"]).write_text("{}\n", encoding="utf-8")
                self.assertEqual(inspect_state(None, root)["stage"], "ready_for_manual_training")
                adapter = root / "adapter"
                adapter.mkdir()
                for name in ADAPTER_FILES:
                    (adapter / name).write_text("{}\n", encoding="utf-8")
                self.assertEqual(inspect_state(None, root)["stage"], "ready_to_bind_candidate")
                (root / ARTIFACTS["bound_protocol"]).write_text("{}\n", encoding="utf-8")
                self.assertEqual(inspect_state(None, root)["stage"], "ready_for_single_use_holdout")
                (root / ARTIFACTS["claim"]).write_text("{}\n", encoding="utf-8")
                state = inspect_state(None, root)
                self.assertEqual(state["stage"], "holdout_claimed_incomplete")
                self.assertEqual(state["next_action"], "investigate_claim_do_not_rerun")

    def test_failed_consumption_is_never_reported_as_rerunnable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for key in (
                "feedback_jsonl", "feedback_manifest", "mixture_jsonl",
                "mixture_manifest", "plan", "bound_protocol", "claim",
            ):
                (root / ARTIFACTS[key]).write_text("{}\n", encoding="utf-8")
            adapter = root / "adapter"
            adapter.mkdir()
            for name in ADAPTER_FILES:
                (adapter / name).write_text("{}\n", encoding="utf-8")
            (root / ARTIFACTS["receipt"]).write_text(
                json.dumps({"status": "consumed_failed"}), encoding="utf-8"
            )
            with patch("scripts.check_feedback_retraining_state.training_admission", return_value=ready_admission()):
                result = inspect_state(None, root)
            self.assertEqual(result["stage"], "holdout_consumed_failed")
            self.assertEqual(result["next_action"], "investigate_failure_do_not_rerun")
            self.assertFalse(result["automatic_holdout_execution_allowed"])

    def test_out_of_order_artifact_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ARTIFACTS["plan"]).write_text("{}\n", encoding="utf-8")
            with patch("scripts.check_feedback_retraining_state.training_admission", return_value={
                "status": "not_ready", "eligible_distinct_judgment_count": 0,
                "minimum_distinct_judgments": 100, "candidate_set_sha256": "b" * 64,
            }):
                with self.assertRaisesRegex(ValueError, "admission is not ready"):
                    inspect_state(None, root)

    def test_direct_script_help_resolves_project_modules(self):
        script = ROOT / "scripts/check_feedback_retraining_state.py"
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                [sys.executable, str(script), "--help"],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--run-root", completed.stdout)


if __name__ == "__main__":
    unittest.main()
