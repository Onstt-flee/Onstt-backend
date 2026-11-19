import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.check_feedback_actual_input_availability import check_availability
from tests import test_feedback_actual_bounded_batch as bounded_helpers

ROOT = Path(__file__).resolve().parents[1]


def write_snapshot(path: Path, texts: list[str]):
    rows = [
        {
            "id": f"S-{index}",
            "input": {"text": text, "context": None, "learner_level": "N5"},
            "stratum": "test",
        }
        for index, text in enumerate(texts, 1)
    ]
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
    )
    manifest = path.with_suffix(".manifest.json")
    manifest.write_text(json.dumps({
        "input_count": len(rows),
        "private_inputs_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }), encoding="utf-8")
    return manifest


class FeedbackActualInputAvailabilityTests(unittest.TestCase):
    def test_read_only_count_excludes_authenticated_snapshots_without_content(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.db"
            bounded_helpers.FeedbackActualBoundedBatchTests()._source(source)
            prior = root / "prior.jsonl"
            prior_manifest = write_snapshot(prior, ["発話8です。"])
            additional = root / "additional.jsonl"
            additional_manifest = write_snapshot(additional, ["発話7です。"])
            before = source.read_bytes()
            result = check_availability(
                source, prior, prior_manifest,
                additional_exclusions=((additional, additional_manifest),),
            )
            self.assertEqual(result["status"], "ready")
            self.assertEqual(result["available_unique_input_count"], 6)
            self.assertEqual(result["next_bounded_batch_size"], 6)
            self.assertEqual(result["excluded_combined_unique_input_count"], 2)
            self.assertFalse(result["snapshot_created"])
            self.assertEqual(result["model_inference_count"], 0)
            self.assertFalse(result["contains_source_text"])
            self.assertNotIn("発話", json.dumps(result, ensure_ascii=False))
            self.assertEqual(source.read_bytes(), before)

    def test_exhausted_pool_reports_zero_without_creating_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.db"
            bounded_helpers.FeedbackActualBoundedBatchTests()._source(source)
            prior = root / "prior.jsonl"
            prior_manifest = write_snapshot(
                prior, [f"発話{index}です。" for index in range(1, 9)]
            )
            before_paths = set(root.iterdir())
            result = check_availability(source, prior, prior_manifest)
            self.assertEqual(result["status"], "exhausted")
            self.assertEqual(result["available_unique_input_count"], 0)
            self.assertEqual(result["next_bounded_batch_size"], 0)
            self.assertEqual(set(root.iterdir()), before_paths)

    def test_tampered_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.db"
            bounded_helpers.FeedbackActualBoundedBatchTests()._source(source)
            prior = root / "prior.jsonl"
            manifest = write_snapshot(prior, ["発話8です。"])
            prior.write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "does not match"):
                check_availability(source, prior, manifest)

    def test_direct_script_help_resolves_project_modules(self):
        script = ROOT / "scripts/check_feedback_actual_input_availability.py"
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                [sys.executable, str(script), "--help"],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--additional-exclusion", completed.stdout)


if __name__ == "__main__":
    unittest.main()
