import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from analyzer.feedback_contract import canonical_json
from evaluation.judgment.runner import SYSTEM_PROMPT_V2
from scripts.export_feedback_review_candidates import sha256_file
from scripts.mix_feedback_training_anchors import mix_datasets
from training.judgment.train_lora import load_chatml


ROOT = Path(__file__).resolve().parents[1]
ANCHORS = ROOT / "training/judgment/data/reviewed_chatml/pilot_train.chatml.jsonl"
ANCHOR_SOURCE = ROOT / "training/judgment/data/pilot_v0.1.reviewed.jsonl"
ANCHOR_SOURCE_MANIFEST = ROOT / "training/judgment/data/pilot_v0.1.reviewed.manifest.json"


def write_feedback_pair(directory: Path) -> tuple[Path, Path]:
    dataset = directory / "feedback.jsonl"
    rows = []
    for number in range(500, 600):
        text = f"例文{number:03d}を行きます。"
        rows.append({"messages": [
            {"role": "system", "content": SYSTEM_PROMPT_V2},
            {"role": "user", "content": canonical_json({
                "context": None, "learner_level": "N5", "text": text,
            })},
            {"role": "assistant", "content": canonical_json({
                "decision": "needs_correction",
                "corrected_text": f"例文{number:03d}に行きます。",
                "error_types": ["particle_misuse"],
                "reason_ko": "이동 목적지에는 조사 に를 사용합니다.",
            })},
        ]})
    dataset.write_text(
        "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
    )
    manifest = directory / "feedback.manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": "feedback-training-materialization-manifest-v0.1",
        "dataset_kind": "feedback_model_reviewed",
        "review_status": "feedback_model_reviewed",
        "record_count": 100,
        "dataset_sha256": sha256_file(dataset),
        "requires_new_holdout_before_training": True,
        "automatic_training_allowed": False,
        "automatic_deployment_allowed": False,
        "contains_request_content": False,
        "contains_user_ids": False,
        "records": [{"row_index": number} for number in range(100)],
    }), encoding="utf-8")
    return dataset, manifest


class FeedbackTrainingAnchorMixerTests(unittest.TestCase):
    def test_mix_is_exactly_half_safety_anchors_and_contract_valid(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            feedback, feedback_manifest = write_feedback_pair(directory)
            output = directory / "mixed.jsonl"
            output_manifest = directory / "mixed.manifest.json"
            result = mix_datasets(
                feedback, feedback_manifest, ANCHORS,
                ANCHOR_SOURCE, ANCHOR_SOURCE_MANIFEST, output, output_manifest
            )
            self.assertEqual(result["feedback_record_count"], 100)
            self.assertEqual(result["safety_anchor_record_count"], 100)
            self.assertEqual(result["total_record_count"], 200)
            self.assertEqual(result["safety_anchor_ratio"], 0.5)
            self.assertEqual(len(load_chatml(output)), 200)
            self.assertTrue(output_manifest.is_file())
            self.assertFalse(result["automatic_training_allowed"])
            self.assertTrue(result["requires_new_holdout_before_training"])

    def test_same_seed_is_byte_deterministic(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            feedback, feedback_manifest = write_feedback_pair(directory)
            first = directory / "first.jsonl"
            second = directory / "second.jsonl"
            first_manifest = directory / "first.manifest.json"
            second_manifest = directory / "second.manifest.json"
            first_result = mix_datasets(
                feedback, feedback_manifest, ANCHORS,
                ANCHOR_SOURCE, ANCHOR_SOURCE_MANIFEST, first, first_manifest
            )
            second_result = mix_datasets(
                feedback, feedback_manifest, ANCHORS,
                ANCHOR_SOURCE, ANCHOR_SOURCE_MANIFEST, second, second_manifest
            )
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(first_result["output_sha256"], second_result["output_sha256"])

    def test_hash_mismatch_creates_no_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            feedback, feedback_manifest = write_feedback_pair(directory)
            metadata = json.loads(feedback_manifest.read_text(encoding="utf-8"))
            metadata["dataset_sha256"] = "0" * 64
            feedback_manifest.write_text(json.dumps(metadata), encoding="utf-8")
            output = directory / "mixed.jsonl"
            output_manifest = directory / "mixed.manifest.json"
            with self.assertRaisesRegex(ValueError, "hash"):
                mix_datasets(
                    feedback, feedback_manifest, ANCHORS,
                    ANCHOR_SOURCE, ANCHOR_SOURCE_MANIFEST, output, output_manifest
                )
            self.assertFalse(output.exists())
            self.assertFalse(output_manifest.exists())

    def test_unreviewed_anchor_manifest_creates_no_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            feedback, feedback_manifest = write_feedback_pair(directory)
            anchor_manifest = directory / "anchor.manifest.json"
            metadata = json.loads(ANCHOR_SOURCE_MANIFEST.read_text(encoding="utf-8"))
            metadata["status"] = "generated_validated"
            anchor_manifest.write_text(json.dumps(metadata), encoding="utf-8")
            output = directory / "mixed.jsonl"
            output_manifest = directory / "mixed.manifest.json"
            with self.assertRaisesRegex(ValueError, "not user_reviewed"):
                mix_datasets(
                    feedback, feedback_manifest, ANCHORS,
                    ANCHOR_SOURCE, anchor_manifest, output, output_manifest
                )
            self.assertFalse(output.exists())
            self.assertFalse(output_manifest.exists())

    def test_direct_script_help_resolves_project_modules(self):
        script = ROOT / "scripts/mix_feedback_training_anchors.py"
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                [sys.executable, str(script), "--help"], cwd=directory,
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--feedback-jsonl", completed.stdout)
        self.assertIn("--anchor-source-manifest", completed.stdout)
        self.assertIn("--output-manifest", completed.stdout)


if __name__ == "__main__":
    unittest.main()
