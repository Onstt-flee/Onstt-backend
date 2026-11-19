#!/usr/bin/env python3
"""Build a private bounded stored-STT snapshot excluding an authenticated prior snapshot."""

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

from scripts.run_judgment_shadow import load_shadow_inputs, sha256_file

MAX_SAMPLE_SIZE = 10


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def input_fingerprint(value: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def outside_repository(path: Path) -> None:
    try:
        path.resolve().relative_to(ROOT.resolve())
    except ValueError:
        return
    raise ValueError("content-bearing bounded input snapshot must stay outside Git workspace")


def authenticate_snapshot(inputs: Path, manifest_path: Path) -> tuple[set[str], dict[str, Any]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw = inputs.read_bytes()
    raw_sha256 = hashlib.sha256(raw).hexdigest()
    if raw_sha256 != manifest.get("private_inputs_sha256"):
        raise ValueError("private input snapshot does not match its manifest")
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    if len(rows) != manifest.get("input_count"):
        raise ValueError("private input count does not match its manifest")
    fingerprints = {input_fingerprint(row["input"]) for row in rows}
    return fingerprints, {
        "private_inputs_sha256": raw_sha256,
        "manifest_sha256": sha256_file(manifest_path.resolve()),
        "row_count": len(rows),
        "unique_input_count": len(fingerprints),
    }


def build(
    database: Path,
    prior_inputs: Path,
    prior_manifest: Path,
    output: Path,
    manifest_path: Path,
    *,
    sample_size: int = 5,
    additional_exclusions: tuple[tuple[Path, Path], ...] = (),
) -> dict[str, Any]:
    if not 1 <= sample_size <= MAX_SAMPLE_SIZE:
        raise ValueError(f"sample_size must be between 1 and {MAX_SAMPLE_SIZE}")
    outside_repository(output)
    if output.exists() or manifest_path.exists():
        raise FileExistsError("refusing to overwrite bounded snapshot artifacts")

    prior_fingerprints, prior_metadata = authenticate_snapshot(prior_inputs, prior_manifest)
    exclusion_snapshots = [prior_metadata]
    excluded_fingerprints = set(prior_fingerprints)
    for inputs, snapshot_manifest in additional_exclusions:
        fingerprints, metadata = authenticate_snapshot(inputs, snapshot_manifest)
        excluded_fingerprints.update(fingerprints)
        exclusion_snapshots.append(metadata)

    source_before = sha256_file(database.resolve())
    candidates = load_shadow_inputs(database, 100000)
    selected: list[dict[str, Any]] = []
    selected_fingerprints: set[str] = set()
    for candidate in candidates:
        model_input = {
            "text": candidate["text"],
            "context": None,
            "learner_level": candidate["learner_level"],
        }
        fingerprint = input_fingerprint(model_input)
        if fingerprint in excluded_fingerprints or fingerprint in selected_fingerprints:
            continue
        selected.append({
            "id": f"FBBA-{len(selected) + 1:04d}",
            "input": model_input,
            "stratum": "stored_stt_unlabeled_bounded",
        })
        selected_fingerprints.add(fingerprint)
        if len(selected) == sample_size:
            break
    if len(selected) != sample_size:
        raise ValueError(f"need {sample_size} non-duplicate stored STT rows, found {len(selected)}")

    raw = "".join(canonical(row) + "\n" for row in selected).encode("utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(raw)
    source_after = sha256_file(database.resolve())
    if source_before != source_after:
        output.unlink(missing_ok=True)
        raise RuntimeError("source database changed while building bounded snapshot")

    result = {
        "schema_version": "bounded-actual-feedback-inputs-v0.1",
        "purpose": "label_free_operational_shadow_only",
        "quality_claim_allowed": False,
        "input_count": sample_size,
        "source_policy": "latest_eligible_japanese_stt_excluding_authenticated_snapshots",
        "source_database_sha256": source_before,
        "prior_private_inputs_sha256": prior_metadata["private_inputs_sha256"],
        "prior_manifest_sha256": prior_metadata["manifest_sha256"],
        "prior_snapshot_row_count": prior_metadata["row_count"],
        "excluded_prior_unique_input_count": prior_metadata["unique_input_count"],
        "exclusion_snapshots": exclusion_snapshots,
        "excluded_combined_unique_input_count": len(excluded_fingerprints),
        "exact_prior_overlap_count": 0,
        "private_inputs_sha256": hashlib.sha256(raw).hexdigest(),
        "selected_fingerprint_set_sha256": hashlib.sha256(
            canonical(sorted(selected_fingerprints)).encode("utf-8")
        ).hexdigest(),
        "contains_source_text": False,
        "contains_user_ids": False,
        "private_input_path_tracked": False,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--prior-inputs", type=Path, required=True)
    parser.add_argument("--prior-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--sample-size", type=int, default=5)
    parser.add_argument(
        "--additional-exclusion", nargs=2, action="append", default=[],
        metavar=("PRIVATE_INPUTS", "MANIFEST"),
    )
    args = parser.parse_args()
    try:
        result = build(
            args.database, args.prior_inputs, args.prior_manifest,
            args.output, args.manifest, sample_size=args.sample_size,
            additional_exclusions=tuple(
                (Path(inputs), Path(manifest))
                for inputs, manifest in args.additional_exclusion
            ),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"bounded actual input snapshot failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
