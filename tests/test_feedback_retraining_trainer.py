import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from training.judgment.train_feedback_retraining_plan import validate_plan
from training.judgment.train_lora import load_chatml

ROOT = Path(__file__).resolve().parents[1]
TRAIN = ROOT / "training/judgment/data/reviewed_chatml/pilot_train.chatml.jsonl"
EVAL = ROOT / "training/judgment/data/reviewed_chatml/pilot_dev.chatml.jsonl"
PROTOCOL = ROOT / "evaluation/judgment/holdout_v0.6.protocol.json"
HOLDOUT = ROOT / "evaluation/judgment/holdout_v0.6.jsonl"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_plan(directory: Path, train: Path = TRAIN) -> tuple[Path, Path]:
    model = directory / "model"
    model.mkdir()
    (model / "MODEL_MANIFEST.json").write_text("{}\n", encoding="utf-8")
    adapter = directory / "adapter"
    plan = {
        "schema_version": "feedback-judgment-retraining-plan-v0.1",
        "status": "ready_for_manual_training",
        "experiment_id": "test-feedback-retraining",
        "base_model": {"path": str(model), "manifest_sha256": sha(model / "MODEL_MANIFEST.json")},
        "training": {
            "train_file": str(train), "train_sha256": sha(train),
            "train_count": len(load_chatml(train)),
            "eval_file": str(EVAL), "eval_sha256": sha(EVAL),
            "eval_count": len(load_chatml(EVAL)), "adapter_output": str(adapter),
            "max_length": 768, "num_train_epochs": 3.0, "max_steps": 45,
            "learning_rate": 0.0002, "per_device_train_batch_size": 1,
            "gradient_accumulation_steps": 16, "warmup_steps": 3,
            "weight_decay": 0.01, "lora_r": 16, "lora_alpha": 32,
            "lora_dropout": 0.05, "target_modules": ["q_proj","k_proj","v_proj","o_proj","gate_proj","up_proj","down_proj"],
            "seed": 42,
        },
        "provenance": {},
        "holdout_binding_pending": {"protocol_path": str(PROTOCOL),
            "protocol_sha256": sha(PROTOCOL), "holdout_sha256": sha(HOLDOUT)},
        "manual_training_ack_required": True, "automatic_training_allowed": False,
        "automatic_deployment_allowed": False, "contains_request_content": False,
        "contains_user_ids": False, "model_inference_performed": False,
    }
    path = directory / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path, adapter


class FeedbackRetrainingTrainerTests(unittest.TestCase):
    def test_valid_plan_is_validated_without_training(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan, adapter = write_plan(Path(temporary))
            config, validation = validate_plan(plan)
            self.assertEqual(validation["train_count"], 240)
            self.assertEqual(validation["eval_count"], 60)
            self.assertFalse(validation["automatic_training_allowed"])
            self.assertEqual(Path(config["output_dir"]), adapter)
            self.assertFalse(adapter.exists())

    def test_changed_training_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            copied = directory / "train.jsonl"
            copied.write_bytes(TRAIN.read_bytes())
            plan, adapter = write_plan(directory, copied)
            copied.write_text(copied.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "training JSONL hash"):
                validate_plan(plan)
            self.assertFalse(adapter.exists())

    def test_existing_adapter_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan, adapter = write_plan(Path(temporary))
            adapter.mkdir()
            with self.assertRaises(FileExistsError):
                validate_plan(plan)

    def test_cli_without_manual_ack_does_not_train(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan, adapter = write_plan(Path(temporary))
            script = ROOT / "training/judgment/train_feedback_retraining_plan.py"
            completed = subprocess.run([sys.executable, str(script), "--plan", str(plan)],
                capture_output=True, text=True, check=False)
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("--acknowledge-manual-training", completed.stderr)
            self.assertFalse(adapter.exists())

    def test_cli_validate_only_performs_no_training(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan, adapter = write_plan(Path(temporary))
            script = ROOT / "training/judgment/train_feedback_retraining_plan.py"
            completed = subprocess.run([sys.executable, str(script), "--plan", str(plan), "--validate-only"],
                capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(completed.stdout)["status"], "validated_not_executed")
            self.assertFalse(adapter.exists())


if __name__ == "__main__":
    unittest.main()
