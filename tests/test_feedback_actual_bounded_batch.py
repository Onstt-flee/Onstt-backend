import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.build_feedback_bounded_actual_inputs import build
from scripts.manage_feedback_user_staging import FeedbackStagingPaths
from scripts.run_feedback_actual_bounded_batch import run
from scripts.run_feedback_synthetic_shadow import load_inputs


class FeedbackActualBoundedBatchTests(unittest.TestCase):
    def _source(self, path: Path) -> None:
        connection = sqlite3.connect(path)
        connection.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY, level TEXT);
            CREATE TABLE sessions (id INTEGER PRIMARY KEY, user_id INTEGER, topic TEXT);
            CREATE TABLE utterances (
                id INTEGER PRIMARY KEY, session_id INTEGER, stt_text TEXT,
                processed_text TEXT, normalized_text TEXT, language TEXT, stt_model TEXT
            );
            CREATE TABLE judgment_results (id INTEGER PRIMARY KEY);
            INSERT INTO users VALUES (1, 'N5');
            INSERT INTO sessions VALUES (1, 1, 'test');
        """)
        connection.executemany(
            "INSERT INTO utterances VALUES (?, 1, ?, NULL, NULL, 'ja', 'test')",
            [(index, f"発話{index}です。") for index in range(1, 9)],
        )
        connection.commit()
        connection.close()

    def test_builder_accepts_duplicate_prior_rows_and_excludes_unique_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.db"
            self._source(source)
            prior = root / "prior.jsonl"
            repeated = {
                "id": "P-1", "input": {
                    "text": "発話8です。", "context": None, "learner_level": "N5"
                }, "stratum": "prior",
            }
            rows = [repeated, {**repeated, "id": "P-2"}]
            prior.write_text(
                "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for row in rows),
                encoding="utf-8",
            )
            prior_manifest = root / "prior.manifest.json"
            prior_manifest.write_text(json.dumps({
                "input_count": 2,
                "private_inputs_sha256": hashlib.sha256(prior.read_bytes()).hexdigest(),
            }), encoding="utf-8")
            additional = root / "additional.jsonl"
            additional_row = {
                "id": "A-1", "input": {
                    "text": "発話7です。", "context": None, "learner_level": "N5"
                }, "stratum": "additional",
            }
            additional.write_text(
                json.dumps(additional_row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            additional_manifest = root / "additional.manifest.json"
            additional_manifest.write_text(json.dumps({
                "input_count": 1,
                "private_inputs_sha256": hashlib.sha256(additional.read_bytes()).hexdigest(),
            }), encoding="utf-8")
            output = root / "private" / "inputs.jsonl"
            manifest_path = root / "manifest.json"
            result = build(
                source, prior, prior_manifest, output, manifest_path, sample_size=5,
                additional_exclusions=((additional, additional_manifest),),
            )
            selected = load_inputs(output, expected_count=5)
            self.assertEqual(result["prior_snapshot_row_count"], 2)
            self.assertEqual(result["excluded_prior_unique_input_count"], 1)
            self.assertEqual(result["excluded_combined_unique_input_count"], 2)
            self.assertNotIn("発話8です。", {row["input"]["text"] for row in selected})
            self.assertNotIn("発話7です。", {row["input"]["text"] for row in selected})
            self.assertNotIn("発話", manifest_path.read_text(encoding="utf-8"))

    def test_wrapper_stops_services_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.db"
            source.write_bytes(b"source")
            environment = root / "feedback.env"
            environment.write_text("\n".join([
                "FEEDBACK_ENDPOINT=http://127.0.0.1:1235/v1/chat/completions",
                "FEEDBACK_MODEL=feedback-test", "FEEDBACK_ADAPTER=adapter-test",
                f"FEEDBACK_MODEL_SHA256={'a' * 64}", "FEEDBACK_CONTRACT_VERSION=feedback-v0.1",
                f"FEEDBACK_ADMIN_TOKEN={'x' * 32}", f"JUDGMENT_MODEL_SHA256={'b' * 64}",
                f"JUDGMENT_ADAPTER_SHA256={'c' * 64}",
            ]) + "\n", encoding="utf-8")
            os.chmod(environment, 0o600)
            inputs = root / "inputs.jsonl"
            inputs.write_text("{}\n", encoding="utf-8")
            args = argparse.Namespace(
                inputs=inputs, raw_dir=root / "raw", database=root / "isolated.db",
                summary=root / "summary.json", sample_size=5,
                request_timeout=1.0, lifecycle_timeout=1.0,
            )
            paths = FeedbackStagingPaths(root / "judgment.env", environment, source)
            stopped = []

            def pipeline(namespace):
                namespace.database.write_bytes(b"isolated")
                namespace.summary.write_text("{}", encoding="utf-8")
                return {"raw_judgment_path": "private", "isolated_database_path": "private"}

            result = run(
                args, paths=paths,
                start_runner=lambda *_args, **_kwargs: {
                    "preflight_passed": True, "worker_started": False,
                    "judgment_enabled": False, "judgment_shadow_enabled": False,
                    "feedback_audit_enabled": False,
                },
                stop_runner=lambda *_args, **_kwargs: stopped.append(True) or {
                    "judgment_model_service": "inactive", "feedback_model_service": "inactive",
                    "api_service": "inactive", "worker_service": "inactive",
                },
                pipeline_runner=pipeline,
            )
            self.assertTrue(stopped)
            self.assertTrue(result["source_integrity"]["database_unchanged"])
            self.assertNotIn("raw_judgment_path", result)
            self.assertNotIn("isolated_database_path", result)


if __name__ == "__main__":
    unittest.main()
