import json
from pathlib import Path
import tempfile
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models
from scripts.materialize_feedback_training_jsonl import materialize
from training.judgment.train_lora import load_chatml


class FeedbackTrainingMaterializerTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        session = models.Session(topic="feedback-materializer-test")
        self.db.add(session)
        self.db.flush()
        self.session_id = session.id

    def tearDown(self):
        self.db.close()

    def _add_disagreement(self, number: int) -> None:
        text = f"例文{number:03d}を行きます。"
        corrected = f"例文{number:03d}に行きます。"
        utterance = models.Utterance(session_id=self.session_id, stt_text=text)
        self.db.add(utterance)
        self.db.flush()
        judgment = models.JudgmentResult(
            utterance_id=utterance.id,
            decision="acceptable",
            corrected_text=text,
            edits="[]",
            error_types="[]",
            reason_ko="문법적으로 허용된다고 판단했습니다.",
            classification_review_required=False,
            strategy="d_only",
            model_name="judgment-v02d",
            adapter_name="v0.2-d",
            selection_reason="test",
            contract_version="judgment-v0.2",
            learner_level="N5",
        )
        self.db.add(judgment)
        self.db.flush()
        start = text.index("を")
        edit = {
            "start": start,
            "end": start + 1,
            "source": "を",
            "replacement": "に",
            "error_type": "particle_misuse",
        }
        self.db.add(models.FeedbackAudit(
            judgment_id=judgment.id,
            verdict="disagree",
            issue_codes=json.dumps(["false_negative"]),
            recommended_judgment=json.dumps({
                "decision": "needs_correction",
                "corrected_text": corrected,
                "error_types": ["particle_misuse"],
                "reason_ko": "이동 목적지에는 조사 に를 사용합니다.",
            }),
            recommended_edits=json.dumps([edit]),
            review_reason_ko="목적지 조사 오류를 놓쳤습니다.",
            feedback_model="feedback-qwen3-8b-v08",
            feedback_adapter="feedback-verifier-v0.8",
            feedback_model_hash="f" * 64,
            contract_version="feedback-v0.1",
            provenance_snapshot=json.dumps({"runtime": "gpu_bf16"}),
            latency_ms=10.0,
        ))

    def test_not_ready_creates_no_output_or_parent_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "missing-parent" / "training.jsonl"
            manifest = Path(directory) / "missing-parent" / "training.manifest.json"
            result = materialize(self.db, output, manifest)
            self.assertEqual(result["admission_status"], "not_ready")
            self.assertEqual(result["eligible_distinct_judgment_count"], 0)
            self.assertFalse(result["materialized"])
            self.assertFalse(result["output_created"])
            self.assertFalse(output.exists())
            self.assertFalse(manifest.exists())
            self.assertFalse(output.parent.exists())

    def test_ready_materializes_exactly_100_contract_valid_rows(self):
        for number in range(100):
            self._add_disagreement(number)
        self.db.commit()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "training.jsonl"
            manifest = Path(directory) / "training.manifest.json"
            result = materialize(
                self.db, output, manifest, source_database_sha256="a" * 64
            )
            self.assertEqual(result["admission_status"], "ready")
            self.assertTrue(result["materialized"])
            self.assertEqual(result["record_count"], 100)
            self.assertTrue(output.is_file())
            self.assertTrue(manifest.is_file())
            self.assertEqual(len(load_chatml(output)), 100)
            metadata = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(metadata["dataset_kind"], "feedback_model_reviewed")
            self.assertEqual(metadata["record_count"], 100)
            self.assertEqual(metadata["source_database_sha256"], "a" * 64)
            self.assertEqual(len(metadata["records"]), 100)
            self.assertFalse(metadata["contains_request_content"])
            self.assertFalse(metadata["contains_user_ids"])
            rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
            inputs = {row["messages"][1]["content"] for row in rows}
            self.assertEqual(len(inputs), 100)
            self.assertTrue(result["requires_new_holdout_before_training"])
            self.assertFalse(result["automatic_training_allowed"])

    def test_existing_output_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "training.jsonl"
            manifest = Path(directory) / "training.manifest.json"
            output.write_text("sentinel", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                materialize(self.db, output, manifest)
            self.assertEqual(output.read_text(encoding="utf-8"), "sentinel")

    def test_direct_script_help_resolves_project_modules(self):
        import subprocess
        import sys

        script = Path(__file__).resolve().parents[1] / "scripts" / "materialize_feedback_training_jsonl.py"
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                [sys.executable, str(script), "--help"],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--database", completed.stdout)
        self.assertIn("--output", completed.stdout)
        self.assertIn("--manifest-output", completed.stdout)


if __name__ == "__main__":
    unittest.main()
