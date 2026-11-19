#!/usr/bin/env python3
"""Run one real feedback audit against a private SQLite copy."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
from typing import Any, Callable

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import models
from analyzer.feedback_service import run_feedback
from analyzer.feedback_store import configuration_error, feedback_enabled, record_gpu_judgment
from analyzer.feedback_worker import process_one


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def judgment_snapshot(db: Any) -> str:
    columns = [column.name for column in models.JudgmentResult.__table__.columns]
    values = []
    for row in db.query(models.JudgmentResult).order_by(models.JudgmentResult.id):
        values.append({name: str(getattr(row, name)) for name in columns})
    encoded = json.dumps(values, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def run(
    source: Path,
    database: Path,
    *,
    runner: Callable[..., dict[str, Any]] = run_feedback,
) -> dict[str, Any]:
    if not feedback_enabled() or configuration_error() is not None:
        raise ValueError("valid enabled feedback configuration is required")
    source = source.resolve()
    database = database.resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if database.exists() or database.is_symlink():
        raise FileExistsError(database)
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    source_before = sha256_file(source)
    shutil.copy2(source, database)
    database.chmod(0o600)

    engine = create_engine(
        f"sqlite:///{database}", connect_args={"check_same_thread": False}
    )
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    try:
        with SessionLocal() as db:
            judgment = (
                db.query(models.JudgmentResult)
                .join(models.Utterance)
                .order_by(models.JudgmentResult.id)
                .first()
            )
            if judgment is None:
                raise ValueError("source copy has no eligible judgment")
            snapshot_before = judgment_snapshot(db)
            jobs_before = db.query(models.FeedbackAuditJob).count()
            audits_before = db.query(models.FeedbackAudit).count()
            record_gpu_judgment(db, judgment, {})
            db.commit()
            job = (
                db.query(models.FeedbackAuditJob)
                .filter_by(judgment_id=judgment.id)
                .order_by(models.FeedbackAuditJob.id.desc())
                .first()
            )
            if job is None or job.status != "pending":
                raise ValueError("exactly one pending audit job was not created")

        with SessionLocal() as db:
            if not process_one(db, runner=runner):
                raise ValueError("feedback worker found no pending job")

        with SessionLocal() as db:
            jobs_after = db.query(models.FeedbackAuditJob).count()
            audits_after = db.query(models.FeedbackAudit).count()
            job = db.query(models.FeedbackAuditJob).order_by(
                models.FeedbackAuditJob.id.desc()
            ).first()
            audit = db.query(models.FeedbackAudit).order_by(
                models.FeedbackAudit.id.desc()
            ).first()
            snapshot_after = judgment_snapshot(db)
            if job is None or job.status != "succeeded" or audit is None:
                category = job.error_category if job is not None else "missing_job"
                raise ValueError(f"audit did not succeed: {category}")
            issue_codes = json.loads(audit.issue_codes)
            result = {
                "schema_version": "feedback-single-audit-smoke-v0.1",
                "scope": "private_isolated_database_copy",
                "passed": True,
                "source_database_sha256_before": source_before,
                "source_database_sha256_after": None,
                "source_database_unchanged": False,
                "working_database_sha256": None,
                "judgments_unchanged": snapshot_before == snapshot_after,
                "judgment_snapshot_before_sha256": snapshot_before,
                "judgment_snapshot_after_sha256": snapshot_after,
                "job_delta": jobs_after - jobs_before,
                "audit_delta": audits_after - audits_before,
                "job_status": job.status,
                "job_attempts": job.attempts,
                "verdict": audit.verdict,
                "issue_code_count": len(issue_codes),
                "has_recommendation": audit.recommended_judgment is not None,
                "latency_ms": audit.latency_ms,
                "contains_request_content": False,
                "authorizes_learner_exposure": False,
                "quality_claim_allowed": False,
            }
    finally:
        engine.dispose()

    source_after = sha256_file(source)
    result["source_database_sha256_after"] = source_after
    result["source_database_unchanged"] = source_before == source_after
    result["working_database_sha256"] = sha256_file(database)
    if not result["source_database_unchanged"] or not result["judgments_unchanged"]:
        raise ValueError("immutable source or judgment changed")
    if result["job_delta"] != 1 or result["audit_delta"] != 1:
        raise ValueError("unexpected job or audit count delta")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.database.exists():
        print("refusing to overwrite an existing artifact", file=sys.stderr)
        return 1
    try:
        result = run(args.source, args.database)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    except (OSError, ValueError) as exc:
        print(f"single audit smoke failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
