#!/usr/bin/env python3
"""Materialize judgment-training ChatML only after feedback admission is ready."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import models
from analyzer.feedback_admin import candidate_snapshot, training_admission
from analyzer.feedback_contract import canonical_json, parse_output
from analyzer.feedback_store import issue_group_key
from evaluation.judgment.runner import SYSTEM_PROMPT_V2
from scripts.export_feedback_review_candidates import sha256_file


SCHEMA_VERSION = "feedback-training-materializer-v0.1"


def _eligible_membership(snapshot: dict[str, Any]) -> dict[int, set[str]]:
    membership: dict[int, set[str]] = {}
    for group in snapshot["training_candidates"]:
        for judgment_id in group["judgment_ids"]:
            membership.setdefault(judgment_id, set()).add(group["group_key"])
    return membership


def _validated_recommendation(
    db: Session,
    judgment: models.JudgmentResult,
    text: str,
    eligible_group_keys: set[str],
) -> tuple[models.FeedbackAudit, dict[str, Any]]:
    audits = (
        db.query(models.FeedbackAudit)
        .filter_by(judgment_id=judgment.id, verdict="disagree")
        .order_by(models.FeedbackAudit.id.desc())
        .all()
    )
    for audit in audits:
        try:
            raw = canonical_json({
                "verdict": audit.verdict,
                "issue_codes": json.loads(audit.issue_codes),
                "recommended_judgment": json.loads(audit.recommended_judgment),
                "review_reason_ko": audit.review_reason_ko,
            })
            parsed, error = parse_output(raw, text)
            if parsed is None:
                continue
            recommendation = parsed["recommended_judgment"]
            runtime = json.loads(audit.provenance_snapshot).get("runtime", "unknown")
            matching_keys = {
                issue_group_key(code, judgment, recommendation, runtime)
                for code in parsed["issue_codes"]
            }
            if matching_keys & eligible_group_keys:
                expected = {
                    "decision": recommendation["decision"],
                    "corrected_text": recommendation["corrected_text"],
                    "error_types": recommendation["error_types"],
                    "reason_ko": recommendation["reason_ko"],
                }
                return audit, expected
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
    raise ValueError(
        f"judgment {judgment.id} has no contract-valid audit matching its eligible group"
    )


def _build_rows(
    db: Session, membership: dict[int, set[str]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    input_fingerprints: set[str] = set()
    for judgment_id in sorted(membership):
        judgment = db.get(models.JudgmentResult, judgment_id)
        if judgment is None:
            raise ValueError(f"eligible judgment {judgment_id} does not exist")
        utterance = db.get(models.Utterance, judgment.utterance_id)
        if utterance is None or not isinstance(utterance.stt_text, str) or not utterance.stt_text.strip():
            raise ValueError(f"eligible judgment {judgment_id} has no nonblank source text")
        model_input = {
            "context": judgment.context,
            "learner_level": judgment.learner_level,
            "text": utterance.stt_text,
        }
        input_json = canonical_json(model_input)
        if input_json in input_fingerprints:
            raise ValueError("eligible judgments contain duplicate model inputs")
        input_fingerprints.add(input_json)
        audit, expected = _validated_recommendation(
            db, judgment, utterance.stt_text, membership[judgment_id]
        )
        rows.append({
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT_V2},
                {"role": "user", "content": input_json},
                {"role": "assistant", "content": canonical_json(expected)},
            ]
        })
        provenance.append({
            "row_index": len(rows) - 1,
            "judgment_id": judgment.id,
            "audit_id": audit.id,
            "feedback_model_hash": audit.feedback_model_hash,
            "feedback_contract_version": audit.contract_version,
            "eligible_group_keys": sorted(membership[judgment_id]),
        })
    return rows, provenance


def _atomic_write_jsonl(output: Path, rows: list[dict[str, Any]]) -> str:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
        temporary = None
        return sha256_file(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _atomic_write_json(output: Path, payload: dict[str, Any]) -> str:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=output.parent,
            prefix=f".{output.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
        temporary = None
        return sha256_file(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def materialize(
    db: Session,
    output: Path,
    manifest_output: Path,
    *,
    source_database_sha256: str | None = None,
) -> dict[str, Any]:
    """Create JSONL plus its commit-marker manifest only when admission is ready."""
    if output.suffix != ".jsonl":
        raise ValueError("output must use the .jsonl suffix")
    if manifest_output.suffix != ".json":
        raise ValueError("manifest output must use the .json suffix")
    if output.resolve() == manifest_output.resolve():
        raise ValueError("dataset and manifest paths must differ")
    for path in (output, manifest_output):
        if path.exists():
            raise FileExistsError(f"refusing to overwrite {path}")

    admission = training_admission(db)
    base = {
        "schema_version": SCHEMA_VERSION,
        "admission_status": admission["status"],
        "admission_candidate_set_sha256": admission["candidate_set_sha256"],
        "minimum_distinct_judgments": admission["minimum_distinct_judgments"],
        "eligible_distinct_judgment_count": admission[
            "eligible_distinct_judgment_count"
        ],
        "requires_new_holdout_before_training": True,
        "automatic_training_allowed": False,
        "automatic_deployment_allowed": False,
    }
    if admission["status"] != "ready" or not admission["dataset_generation_allowed"]:
        return {
            **base,
            "materialized": False,
            "reason": "admission_not_ready",
            "record_count": 0,
            "output_created": False,
            "output_sha256": None,
            "manifest_created": False,
            "manifest_sha256": None,
        }

    snapshot = candidate_snapshot(db)
    membership = _eligible_membership(snapshot)
    expected_count = admission["eligible_distinct_judgment_count"]
    if len(membership) != expected_count or expected_count < 100:
        raise RuntimeError("admission and candidate membership disagree")
    rows, provenance = _build_rows(db, membership)
    if len(rows) != expected_count or len(provenance) != expected_count:
        raise RuntimeError("materialized row count does not match admission")

    output_sha256 = _atomic_write_jsonl(output, rows)
    manifest = {
        "schema_version": "feedback-training-materialization-manifest-v0.1",
        "dataset_kind": "feedback_model_reviewed",
        "review_status": "feedback_model_reviewed",
        "output_contract": "judgment-v0.2",
        "record_count": len(rows),
        "dataset_sha256": output_sha256,
        "source_database_sha256": source_database_sha256,
        "admission_candidate_set_sha256": admission["candidate_set_sha256"],
        "minimum_distinct_judgments": admission["minimum_distinct_judgments"],
        "requires_new_holdout_before_training": True,
        "automatic_training_allowed": False,
        "automatic_deployment_allowed": False,
        "contains_request_content": False,
        "contains_user_ids": False,
        "records": provenance,
    }
    try:
        manifest_sha256 = _atomic_write_json(manifest_output, manifest)
    except Exception:
        output.unlink(missing_ok=True)
        raise
    return {
        **base,
        "materialized": True,
        "reason": "admission_ready",
        "record_count": len(rows),
        "output_created": True,
        "output_sha256": output_sha256,
        "manifest_created": True,
        "manifest_sha256": manifest_sha256,
    }


def materialize_database(
    database: Path, output: Path, manifest_output: Path
) -> dict[str, Any]:
    database = database.resolve()
    for path in (output, manifest_output):
        if path.exists():
            raise FileExistsError(f"refusing to overwrite {path}")
    if not database.is_file():
        raise FileNotFoundError(database)
    before = sha256_file(database)
    engine = create_engine(
        f"sqlite:///file:{database}?mode=ro&uri=true",
        connect_args={"check_same_thread": False},
    )
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    try:
        with SessionLocal() as db:
            result = materialize(
                db, output, manifest_output, source_database_sha256=before
            )
    finally:
        engine.dispose()
    after = sha256_file(database)
    if before != after:
        output.unlink(missing_ok=True)
        manifest_output.unlink(missing_ok=True)
        raise RuntimeError("source database changed during materialization")
    return {
        **result,
        "source_database_sha256": before,
        "source_database_unchanged": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest-output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = materialize_database(args.database, args.output, args.manifest_output)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"training materialization failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
