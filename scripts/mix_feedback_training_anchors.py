#!/usr/bin/env python3
"""Mix admitted feedback rows with at least 50% user-reviewed safety anchors."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyzer.feedback_contract import canonical_json
from scripts.export_feedback_review_candidates import sha256_file
from training.judgment.train_lora import load_chatml


SCHEMA_VERSION = "feedback-anchor-mixture-v0.1"
MATERIALIZATION_SCHEMA = "feedback-training-materialization-manifest-v0.1"


def _user_content(row: dict[str, Any]) -> str:
    messages = row.get("messages")
    if not isinstance(messages, list):
        raise ValueError("ChatML row has no messages list")
    users = [item.get("content") for item in messages if item.get("role") == "user"]
    if len(users) != 1 or not isinstance(users[0], str):
        raise ValueError("ChatML row must contain exactly one string user message")
    return users[0]


def _indexed(rows: list[dict[str, Any]], label: str) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for row in rows:
        content = _user_content(row)
        if content in indexed:
            raise ValueError(f"{label} contains duplicate model inputs")
        indexed[content] = row
    return indexed


def _validated_anchor_inputs(
    anchor_rows: list[dict[str, Any]],
    anchor_source: Path,
    anchor_source_manifest: Path,
) -> dict[str, dict[str, Any]]:
    metadata = json.loads(anchor_source_manifest.read_text(encoding="utf-8"))
    if metadata.get("status") != "user_reviewed":
        raise ValueError("safety anchor manifest is not user_reviewed")
    if metadata.get("dataset_sha256") != sha256_file(anchor_source):
        raise ValueError("safety anchor source hash does not match its manifest")
    reviewed: dict[str, str] = {}
    with anchor_source.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            row = json.loads(line)
            if row.get("review", {}).get("status") != "user_reviewed":
                raise ValueError(
                    f"safety anchor source row {line_number} is not user_reviewed"
                )
            if row.get("split") != "pilot_train":
                continue
            model_input = canonical_json(row["input"])
            expected = canonical_json(row["expected"])
            if model_input in reviewed:
                raise ValueError("safety anchor source contains duplicate model inputs")
            reviewed[model_input] = expected
    indexed = _indexed(anchor_rows, "safety anchor dataset")
    for model_input, row in indexed.items():
        if reviewed.get(model_input) != canonical_json(
            json.loads(row["messages"][2]["content"])
        ):
            raise ValueError(
                "safety anchor ChatML does not match the user_reviewed source"
            )
    return indexed


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        return sha256_file(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_json(path: Path, payload: dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        return sha256_file(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def mix_datasets(
    feedback_jsonl: Path,
    feedback_manifest: Path,
    anchor_jsonl: Path,
    anchor_source: Path,
    anchor_source_manifest: Path,
    output: Path,
    output_manifest: Path,
    *,
    seed: int = 42,
) -> dict[str, Any]:
    for path in (
        feedback_jsonl, feedback_manifest, anchor_jsonl,
        anchor_source, anchor_source_manifest,
    ):
        if not path.is_file():
            raise FileNotFoundError(path)
    for path in (output, output_manifest):
        if path.exists():
            raise FileExistsError(f"refusing to overwrite {path}")
    if output.suffix != ".jsonl" or output_manifest.suffix != ".json":
        raise ValueError("output must be .jsonl and output manifest must be .json")
    if output.resolve() == output_manifest.resolve():
        raise ValueError("dataset and manifest paths must differ")

    materialization = json.loads(feedback_manifest.read_text(encoding="utf-8"))
    if materialization.get("schema_version") != MATERIALIZATION_SCHEMA:
        raise ValueError("unsupported feedback materialization manifest")
    if materialization.get("dataset_kind") != "feedback_model_reviewed":
        raise ValueError("feedback dataset kind is not feedback_model_reviewed")
    required_safety = {
        "review_status": "feedback_model_reviewed",
        "requires_new_holdout_before_training": True,
        "automatic_training_allowed": False,
        "automatic_deployment_allowed": False,
        "contains_request_content": False,
        "contains_user_ids": False,
    }
    if any(materialization.get(key) != value for key, value in required_safety.items()):
        raise ValueError("feedback manifest safety policy is incomplete")
    records = materialization.get("records")
    if not isinstance(records, list) or len(records) != materialization.get("record_count"):
        raise ValueError("feedback provenance record count does not match manifest")
    if materialization.get("dataset_sha256") != sha256_file(feedback_jsonl):
        raise ValueError("feedback dataset hash does not match its manifest")

    feedback_rows = load_chatml(feedback_jsonl)
    anchor_rows = load_chatml(anchor_jsonl)
    if len(feedback_rows) != materialization.get("record_count"):
        raise ValueError("feedback row count does not match its manifest")
    if len(feedback_rows) < 100:
        raise ValueError("feedback dataset must contain at least 100 admitted judgments")
    feedback_by_input = _indexed(feedback_rows, "feedback dataset")
    anchor_by_input = _validated_anchor_inputs(
        anchor_rows, anchor_source, anchor_source_manifest
    )
    overlap = set(feedback_by_input) & set(anchor_by_input)
    if overlap:
        raise ValueError("feedback and safety anchor inputs overlap")
    if len(anchor_by_input) < len(feedback_by_input):
        raise ValueError("not enough unique safety anchors for a 50% mixture")

    ranked_anchors = sorted(
        anchor_by_input.items(),
        key=lambda item: hashlib.sha256(
            f"{seed}:{item[0]}".encode("utf-8")
        ).hexdigest(),
    )
    selected_anchors = [row for _, row in ranked_anchors[: len(feedback_rows)]]
    mixed_rows: list[dict[str, Any]] = []
    for anchor, feedback in zip(selected_anchors, feedback_rows, strict=True):
        mixed_rows.extend((anchor, feedback))

    output_sha256 = _write_jsonl(output, mixed_rows)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "feedback_record_count": len(feedback_rows),
        "safety_anchor_record_count": len(selected_anchors),
        "total_record_count": len(mixed_rows),
        "safety_anchor_ratio": len(selected_anchors) / len(mixed_rows),
        "feedback_dataset_sha256": sha256_file(feedback_jsonl),
        "feedback_manifest_sha256": sha256_file(feedback_manifest),
        "safety_anchor_chatml_sha256": sha256_file(anchor_jsonl),
        "safety_anchor_source_sha256": sha256_file(anchor_source),
        "safety_anchor_source_manifest_sha256": sha256_file(anchor_source_manifest),
        "safety_anchor_review_status": "user_reviewed",
        "output_sha256": output_sha256,
        "input_overlap_count": 0,
        "requires_new_holdout_before_training": True,
        "automatic_training_allowed": False,
        "automatic_deployment_allowed": False,
        "contains_request_content": False,
        "contains_user_ids": False,
    }
    try:
        manifest_sha256 = _write_json(output_manifest, manifest)
    except Exception:
        output.unlink(missing_ok=True)
        raise
    return {**manifest, "manifest_sha256": manifest_sha256}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feedback-jsonl", type=Path, required=True)
    parser.add_argument("--feedback-manifest", type=Path, required=True)
    parser.add_argument("--anchor-jsonl", type=Path, required=True)
    parser.add_argument("--anchor-source", type=Path, required=True)
    parser.add_argument("--anchor-source-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--output-manifest", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    try:
        result = mix_datasets(
            args.feedback_jsonl, args.feedback_manifest, args.anchor_jsonl,
            args.anchor_source, args.anchor_source_manifest,
            args.output, args.output_manifest, seed=args.seed,
        )
    except (OSError, ValueError) as exc:
        print(f"training mixture failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
