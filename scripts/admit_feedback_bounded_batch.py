#!/usr/bin/env python3
"""Read-only admission gate for a future small actual-judgment shadow batch."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyzer.feedback_contract import canonical_json
from scripts.run_feedback_actual_shadow import file_sha256, source_counts


MAX_SAMPLE_SIZE = 10
DEFAULT_SAMPLE_SIZE = 5
DEFAULT_MODEL = "judgment-v02d"
DEFAULT_ADAPTER = "judgment-qwen3-4b-failure-focus-v0.2-d"


def _open(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(path)
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def eligible_rows(
    connection: sqlite3.Connection,
    *,
    after_judgment_id: int,
    judgment_model: str,
    judgment_adapter: str,
    limit: int,
) -> list[dict[str, Any]]:
    if after_judgment_id < 0:
        raise ValueError("after_judgment_id must be nonnegative")
    rows = connection.execute(
        """
        SELECT j.id, u.stt_text, j.decision, j.corrected_text,
               j.error_types, j.context, j.learner_level,
               p.model_sha256, p.adapter_sha256
        FROM judgment_results AS j
        JOIN utterances AS u ON u.id = j.utterance_id
        JOIN judgment_provenance AS p ON p.judgment_id = j.id
        WHERE j.id > ?
          AND p.runtime = 'gpu_bf16'
          AND j.model_name = ?
          AND j.adapter_name = ?
          AND u.stt_text IS NOT NULL
          AND trim(u.stt_text) != ''
          AND j.learner_level IN ('N5', 'N4')
          AND (p.quantization IS NULL OR p.quantization = 'BF16')
        ORDER BY j.id
        LIMIT ?
        """,
        (after_judgment_id, judgment_model, judgment_adapter, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def admission(
    source: Path,
    *,
    sample_size: int = DEFAULT_SAMPLE_SIZE,
    after_judgment_id: int = 0,
    judgment_model: str = DEFAULT_MODEL,
    judgment_adapter: str = DEFAULT_ADAPTER,
) -> dict[str, Any]:
    if not 1 <= sample_size <= MAX_SAMPLE_SIZE:
        raise ValueError(f"sample_size must be between 1 and {MAX_SAMPLE_SIZE}")
    source = source.resolve()
    before = file_sha256(source)
    with _open(source) as connection:
        counts_before = source_counts(connection)
        rows = eligible_rows(
            connection,
            after_judgment_id=after_judgment_id,
            judgment_model=judgment_model,
            judgment_adapter=judgment_adapter,
            limit=sample_size,
        )
    after = file_sha256(source)
    if before != after:
        raise RuntimeError("source database changed during read-only admission")
    admitted = len(rows) == sample_size
    selection_hash = None
    if admitted:
        selection_hash = hashlib.sha256(
            canonical_json(rows).encode("utf-8")
        ).hexdigest()
    return {
        "schema_version": "feedback-bounded-batch-admission-v0.1",
        "scope": "actual_gpu_judgment_read_only_admission",
        "passed": True,
        "admitted": admitted,
        "reason": "ready" if admitted else "insufficient_eligible_judgments",
        "required_count": sample_size,
        "eligible_count": len(rows),
        "maximum_batch_size": MAX_SAMPLE_SIZE,
        "after_judgment_id": after_judgment_id,
        "judgment_model": judgment_model,
        "judgment_adapter": judgment_adapter,
        "selection_sha256": selection_hash,
        "source_counts": counts_before,
        "source_database_sha256_before": before,
        "source_database_sha256_after": after,
        "source_database_unchanged": True,
        "lifecycle_started": False,
        "model_inference_count": 0,
        "contains_request_content": False,
        "quality_claim_allowed": False,
        "authorizes_learner_exposure": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample-size", type=int, default=DEFAULT_SAMPLE_SIZE)
    parser.add_argument("--after-judgment-id", type=int, default=0)
    parser.add_argument("--judgment-model", default=DEFAULT_MODEL)
    parser.add_argument("--judgment-adapter", default=DEFAULT_ADAPTER)
    args = parser.parse_args()
    if args.output.exists():
        print("refusing to overwrite an existing result", file=sys.stderr)
        return 1
    try:
        result = admission(
            args.source_database,
            sample_size=args.sample_size,
            after_judgment_id=args.after_judgment_id,
            judgment_model=args.judgment_model,
            judgment_adapter=args.judgment_adapter,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        print(f"bounded batch admission failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
