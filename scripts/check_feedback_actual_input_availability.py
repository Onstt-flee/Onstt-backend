#!/usr/bin/env python3
"""Report non-duplicate stored-STT availability without creating snapshots."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_feedback_bounded_actual_inputs import (
    MAX_SAMPLE_SIZE,
    authenticate_snapshot,
    canonical,
    input_fingerprint,
)
from scripts.run_judgment_shadow import load_shadow_inputs, sha256_file

SCHEMA_VERSION = "bounded-actual-feedback-availability-v0.1"


def check_availability(
    database: Path,
    prior_inputs: Path,
    prior_manifest: Path,
    *,
    additional_exclusions: tuple[tuple[Path, Path], ...] = (),
) -> dict[str, Any]:
    database = database.resolve()
    before = sha256_file(database)
    prior_fingerprints, prior_metadata = authenticate_snapshot(prior_inputs, prior_manifest)
    excluded = set(prior_fingerprints)
    snapshots = [prior_metadata]
    for inputs, manifest in additional_exclusions:
        fingerprints, metadata = authenticate_snapshot(inputs, manifest)
        excluded.update(fingerprints)
        snapshots.append(metadata)

    candidates = load_shadow_inputs(database, 100000)
    available_fingerprints: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        model_input = {
            "text": candidate["text"],
            "context": None,
            "learner_level": candidate["learner_level"],
        }
        fingerprint = input_fingerprint(model_input)
        if fingerprint in excluded or fingerprint in seen:
            continue
        seen.add(fingerprint)
        available_fingerprints.append(fingerprint)

    after = sha256_file(database)
    if before != after:
        raise RuntimeError("source database changed during availability check")
    count = len(available_fingerprints)
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "ready" if count else "exhausted",
        "available_unique_input_count": count,
        "next_bounded_batch_size": min(count, MAX_SAMPLE_SIZE),
        "maximum_batch_size": MAX_SAMPLE_SIZE,
        "excluded_snapshot_count": len(snapshots),
        "excluded_combined_unique_input_count": len(excluded),
        "excluded_snapshot_set_sha256": hashlib.sha256(
            canonical(sorted(item["private_inputs_sha256"] for item in snapshots)).encode("utf-8")
        ).hexdigest(),
        "available_fingerprint_set_sha256": hashlib.sha256(
            canonical(sorted(available_fingerprints)).encode("utf-8")
        ).hexdigest(),
        "source_database_sha256": before,
        "source_database_unchanged": True,
        "snapshot_created": False,
        "model_inference_count": 0,
        "contains_source_text": False,
        "contains_user_ids": False,
        "quality_claim_allowed": False,
        "automatic_batch_execution_allowed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--prior-inputs", type=Path, required=True)
    parser.add_argument("--prior-manifest", type=Path, required=True)
    parser.add_argument(
        "--additional-exclusion", nargs=2, action="append", default=[],
        metavar=("PRIVATE_INPUTS", "MANIFEST"),
    )
    args = parser.parse_args()
    try:
        result = check_availability(
            args.database,
            args.prior_inputs,
            args.prior_manifest,
            additional_exclusions=tuple(
                (Path(inputs), Path(manifest))
                for inputs, manifest in args.additional_exclusion
            ),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"stored-STT availability check failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
