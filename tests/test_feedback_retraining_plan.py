import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
from scripts.mix_feedback_training_anchors import mix_datasets
from scripts.prepare_feedback_retraining_plan import prepare, prepare_ready_plan
from tests.test_feedback_training_anchor_mixer import (
    ANCHORS, ANCHOR_SOURCE, ANCHOR_SOURCE_MANIFEST, write_feedback_pair,
)

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "training/judgment/data/reviewed_chatml/pilot_dev.chatml.jsonl"
EVAL_SOURCE = ROOT / "training/judgment/data/pilot_v0.1.reviewed.jsonl"
EVAL_SOURCE_MANIFEST = ROOT / "training/judgment/data/pilot_v0.1.reviewed.manifest.json"
HOLDOUT = ROOT / "evaluation/judgment/holdout_v0.6.jsonl"
HOLDOUT_MANIFEST = ROOT / "evaluation/judgment/holdout_v0.6.manifest.json"
HOLDOUT_PROTOCOL = ROOT / "evaluation/judgment/holdout_v0.6.protocol.json"


class FeedbackRetrainingPlanTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                               poolclass=StaticPool)
        models.Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()

    def tearDown(self):
        self.db.close()

    def test_not_ready_creates_no_plan_or_parent(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "missing" / "plan.json"
            result = prepare(self.db, output, feedback_jsonl=Path("missing"))
            self.assertEqual(result["status"], "not_ready")
            self.assertFalse(result["plan_created"])
            self.assertFalse(output.exists())
            self.assertFalse(output.parent.exists())

    def _ready_fixture(self, directory: Path):
        feedback, feedback_manifest = write_feedback_pair(directory)
        metadata = json.loads(feedback_manifest.read_text(encoding="utf-8"))
        metadata["admission_candidate_set_sha256"] = "c" * 64
        feedback_manifest.write_text(json.dumps(metadata), encoding="utf-8")
        mixture = directory / "mixture.jsonl"
        mixture_manifest = directory / "mixture.manifest.json"
        mix_datasets(feedback, feedback_manifest, ANCHORS, ANCHOR_SOURCE,
                     ANCHOR_SOURCE_MANIFEST, mixture, mixture_manifest)
        base_model = directory / "model"
        base_model.mkdir()
        (base_model / "MODEL_MANIFEST.json").write_text("{}\n", encoding="utf-8")
        return feedback, feedback_manifest, mixture, mixture_manifest, base_model

    def test_ready_artifacts_create_content_free_manual_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            feedback, feedback_manifest, mixture, mixture_manifest, base_model = self._ready_fixture(directory)
            output = directory / "plan.json"
            result = prepare_ready_plan(
                {"candidate_set_sha256": "c" * 64, "eligible_distinct_judgment_count": 100},
                feedback_jsonl=feedback, feedback_manifest=feedback_manifest,
                mixture_jsonl=mixture, mixture_manifest=mixture_manifest, eval_jsonl=EVAL,
                eval_source=EVAL_SOURCE, eval_source_manifest=EVAL_SOURCE_MANIFEST, holdout=HOLDOUT, holdout_manifest=HOLDOUT_MANIFEST,
                holdout_protocol=HOLDOUT_PROTOCOL, base_model=base_model,
                adapter_output=directory / "adapter", output_plan=output)
            self.assertTrue(result["plan_created"])
            plan = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(plan["status"], "ready_for_manual_training")
            self.assertEqual(plan["training"]["train_count"], 200)
            self.assertTrue(plan["manual_training_ack_required"])
            self.assertFalse(plan["automatic_training_allowed"])
            self.assertFalse(plan["automatic_deployment_allowed"])
            self.assertFalse(plan["model_inference_performed"])
            self.assertFalse(plan["contains_request_content"])
            self.assertFalse(plan["contains_user_ids"])
            serialized = output.read_text(encoding="utf-8")
            self.assertNotIn("例文500", serialized)

    def test_tampered_holdout_protocol_is_rejected_without_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            feedback, feedback_manifest, mixture, mixture_manifest, base_model = self._ready_fixture(directory)
            protocol = directory / "protocol.json"
            metadata = json.loads(HOLDOUT_PROTOCOL.read_text(encoding="utf-8"))
            metadata["holdout"]["sha256"] = "0" * 64
            protocol.write_text(json.dumps(metadata), encoding="utf-8")
            output = directory / "plan.json"
            with self.assertRaisesRegex(ValueError, "protocol hash"):
                prepare_ready_plan(
                    {"candidate_set_sha256": "c" * 64, "eligible_distinct_judgment_count": 100},
                    feedback_jsonl=feedback, feedback_manifest=feedback_manifest,
                    mixture_jsonl=mixture, mixture_manifest=mixture_manifest, eval_jsonl=EVAL,
                    eval_source=EVAL_SOURCE, eval_source_manifest=EVAL_SOURCE_MANIFEST,
                    holdout=HOLDOUT, holdout_manifest=HOLDOUT_MANIFEST,
                    holdout_protocol=protocol, base_model=base_model,
                    adapter_output=directory / "adapter", output_plan=output)
            self.assertFalse(output.exists())

    def test_direct_script_help_resolves_project_modules(self):
        script = ROOT / "scripts/prepare_feedback_retraining_plan.py"
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run([sys.executable, str(script), "--help"], cwd=directory,
                                       capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--output-plan", completed.stdout)


if __name__ == "__main__":
    unittest.main()
