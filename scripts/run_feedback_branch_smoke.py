#!/usr/bin/env python3
"""Exercise disagree and unreviewable feedback branches in a private database."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import models
from database import Base
from analyzer.feedback_admin import issue_groups, monitoring_snapshot
from analyzer.feedback_store import configuration_error, record_gpu_judgment
from analyzer.feedback_worker import process_one


CASES = (
    {
        "text": "来月は公園に行きます。",
        "context": None,
        "learner_level": "N5",
        "decision": "needs_correction",
        "corrected_text": "来月は公園に行きますね。",
        "error_types": ["modifier_connection"],
        "reason_ko": "더 자연스럽게 고쳤습니다.",
        "expected_verdict": "disagree",
    },
    {
        "text": "わたしわ培養室に行きます。",
        "context": "STT 전사이며 원음은 제공되지 않았습니다.",
        "learner_level": "N5",
        "decision": "needs_correction",
        "corrected_text": "はたしわ培養室に行きます。",
        "error_types": ["particle_misuse"],
        "reason_ko": "조사 표기를 바로잡았습니다.",
        "expected_verdict": "unreviewable",
    },
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(database: Path) -> dict[str, Any]:
    if configuration_error() is not None:
        raise ValueError("valid enabled feedback configuration is required")
    database = database.resolve()
    if database.exists() or database.is_symlink():
        raise FileExistsError(database)
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{database}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(bind=engine)
    database.chmod(0o600)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    try:
        with SessionLocal() as db:
            session = models.Session(topic="feedback branch smoke")
            db.add(session)
            db.flush()
            for case in CASES:
                utterance = models.Utterance(
                    session_id=session.id, stt_text=case["text"], language="ja"
                )
                db.add(utterance)
                db.flush()
                judgment = models.JudgmentResult(
                    utterance_id=utterance.id,
                    decision=case["decision"],
                    corrected_text=case["corrected_text"],
                    edits="[]",
                    error_types=json.dumps(case["error_types"], ensure_ascii=False),
                    reason_ko=case["reason_ko"],
                    classification_review_required=False,
                    strategy="branch_smoke",
                    model_name="judgment-v02d",
                    adapter_name="judgment-v0.2-D",
                    selection_reason="synthetic operational branch smoke",
                    contract_version="judgment-v0.2",
                    context=case["context"],
                    learner_level=case["learner_level"],
                )
                db.add(judgment)
                db.flush()
                record_gpu_judgment(db, judgment, {})
            db.commit()

        for _ in CASES:
            with SessionLocal() as db:
                if not process_one(db):
                    raise ValueError("feedback worker found no pending job")

        with SessionLocal() as db:
            jobs = db.query(models.FeedbackAuditJob).order_by(models.FeedbackAuditJob.id).all()
            audits = db.query(models.FeedbackAudit).order_by(models.FeedbackAudit.id).all()
            verdicts = [audit.verdict for audit in audits]
            expected = [case["expected_verdict"] for case in CASES]
            if verdicts != expected:
                raise ValueError(f"unexpected branch verdicts: {verdicts}")
            if any(job.status != "succeeded" for job in jobs):
                raise ValueError("not every branch job succeeded")
            groups = issue_groups(db)
            monitor = monitoring_snapshot(db)
            result = {
                "schema_version": "feedback-branch-smoke-v0.1",
                "scope": "synthetic_operational_branch_wiring_only",
                "passed": True,
                "case_count": len(CASES),
                "job_status_counts": {"succeeded": len(jobs)},
                "audit_count": len(audits),
                "verdict_counts": {
                    "disagree": verdicts.count("disagree"),
                    "unreviewable": verdicts.count("unreviewable"),
                },
                "disagree_has_recommendation": audits[0].recommended_judgment is not None,
                "unreviewable_has_recommendation": audits[1].recommended_judgment is not None,
                "issue_group_count": len(groups),
                "issue_group_kinds": sorted(group["kind"] for group in groups),
                "monitor_disagreement_count": monitor["disagreement_count"],
                "monitor_unreviewable_count": monitor["unreviewable_count"],
                "latency_ms": [audit.latency_ms for audit in audits],
                "contains_request_content": False,
                "quality_claim_allowed": False,
                "authorizes_learner_exposure": False,
            }
    finally:
        engine.dispose()
    result["database_sha256"] = sha256_file(database)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.database.exists() or args.output.exists():
        print("refusing to overwrite an existing artifact", file=sys.stderr)
        return 1
    try:
        result = run(args.database)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError) as exc:
        print(f"branch smoke failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
