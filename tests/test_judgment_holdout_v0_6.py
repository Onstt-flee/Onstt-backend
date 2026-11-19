import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from evaluation.judgment.build_holdout_v0_6 import (
    DATA, MANIFEST, PROTOCOL, ROOT, build, build_records,
)
from evaluation.judgment.dataset import validate_records


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class JudgmentHoldoutV06Tests(unittest.TestCase):
    def test_canonical_artifacts_are_sealed_and_hash_consistent(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        protocol = json.loads(PROTOCOL.read_text(encoding="utf-8"))
        self.assertEqual(manifest["records"], 120)
        self.assertEqual(manifest["sha256"], sha(DATA))
        self.assertEqual(manifest["review_status"], "generated_validated")
        self.assertFalse(manifest["human_reviewed"])
        self.assertFalse(manifest["expert_reviewed"])
        self.assertEqual(manifest["contamination_audit"]["exact_normalized_matches"], 0)
        self.assertEqual(manifest["contamination_audit"]["near_dataset_matches_at_or_above_0_85"], 0)
        sources = manifest["contamination_audit"]["source_sha256"]
        self.assertIn("rag_data/grammar/grammar_rules.json", sources)
        self.assertEqual(protocol["status"], "sealed_waiting_for_candidate_binding")
        self.assertEqual(protocol["holdout"]["sha256"], sha(DATA))
        self.assertEqual(protocol["holdout"]["manifest_sha256"], sha(MANIFEST))
        self.assertEqual(protocol["holdout"]["model_inference_count_before_protocol_freeze"], 0)
        self.assertEqual(protocol["candidate_binding"]["status"], "not_created")

    def test_records_have_expected_distribution_and_valid_contract(self):
        rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines()]
        validate_records(rows)
        self.assertEqual(len(rows), 120)
        self.assertEqual(len({row["id"] for row in rows}), 120)
        counts = {}
        for row in rows:
            decision = row["expected"]["decision"]
            counts[decision] = counts.get(decision, 0) + 1
            self.assertEqual(row["review"]["status"], "generated_validated")
        self.assertEqual(counts, {
            "acceptable": 50, "needs_correction": 50,
            "insufficient_evidence": 20,
        })

    def test_builder_is_byte_deterministic(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "evaluation/judgment") as directory:
            target = Path(directory)
            data = target / "holdout.jsonl"
            manifest = target / "manifest.json"
            protocol = target / "protocol.json"
            result = build(data, manifest, protocol)
            self.assertEqual(data.read_bytes(), DATA.read_bytes())
            self.assertEqual(result["dataset_sha256"], sha(DATA))
            self.assertEqual(result["model_inference_count"], 0)

    def test_in_memory_builder_is_deterministic(self):
        first = build_records()
        second = build_records()
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
