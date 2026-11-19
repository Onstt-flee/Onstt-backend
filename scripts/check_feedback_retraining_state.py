#!/usr/bin/env python3
"""Inspect the feedback-driven judgment retraining pipeline without mutations."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyzer.feedback_admin import training_admission
from scripts.export_feedback_review_candidates import sha256_file

SCHEMA_VERSION = "feedback-judgment-retraining-state-v0.1"

ARTIFACTS = {
    "feedback_jsonl": "feedback-training.jsonl",
    "feedback_manifest": "feedback-training.manifest.json",
    "mixture_jsonl": "judgment-training-mixture.jsonl",
    "mixture_manifest": "judgment-training-mixture.manifest.json",
    "plan": "retraining-plan.json",
    "bound_protocol": "holdout-v0.6.bound.json",
    "claim": "holdout-v0.6.claim.json",
    "raw_run": "holdout-v0.6.run.jsonl",
    "raw_run_manifest": "holdout-v0.6.run.jsonl.manifest.json",
    "result": "holdout-v0.6.result.json",
    "receipt": "holdout-v0.6.receipt.json",
}
ADAPTER_FILES = (
    "adapter_model.safetensors",
    "adapter_config.json",
    "run_manifest.json",
    "feedback_retraining_receipt.json",
)


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _pair(presence: dict[str, bool], first: str, second: str, label: str) -> bool:
    values = (presence[first], presence[second])
    if values[0] != values[1]:
        raise ValueError(f"incomplete {label} artifact pair")
    return values[0]


def inspect_state(db: Session, run_root: Path) -> dict[str, Any]:
    run_root = run_root.resolve()
    paths = {name: run_root / relative for name, relative in ARTIFACTS.items()}
    adapter = run_root / "adapter"
    presence = {name: path.is_file() for name, path in paths.items()}
    adapter_presence = {name: (adapter / name).is_file() for name in ADAPTER_FILES}
    any_adapter = any(adapter_presence.values())
    complete_adapter = all(adapter_presence.values())
    if any_adapter and not complete_adapter:
        raise ValueError("incomplete adapter artifact set")

    materialized = _pair(presence, "feedback_jsonl", "feedback_manifest", "materialization")
    mixed = _pair(presence, "mixture_jsonl", "mixture_manifest", "mixture")
    raw_complete = _pair(presence, "raw_run", "raw_run_manifest", "raw run")

    admission = training_admission(db)
    any_artifact = any(presence.values()) or any_adapter
    if admission["status"] != "ready":
        if any_artifact:
            raise ValueError("downstream artifacts exist while admission is not ready")
        stage = "awaiting_admission"
        next_action = "accumulate_distinct_eligible_disagreements"
    elif not materialized:
        if any_artifact:
            raise ValueError("artifacts exist before materialization")
        stage = "ready_to_materialize"
        next_action = "materialize_feedback_training_jsonl"
    elif not mixed:
        if any(value for key, value in presence.items() if key not in {"feedback_jsonl", "feedback_manifest"}) or any_adapter:
            raise ValueError("artifacts exist before anchor mixture")
        stage = "ready_to_mix_anchors"
        next_action = "mix_user_reviewed_safety_anchors"
    elif not presence["plan"]:
        allowed = {"feedback_jsonl", "feedback_manifest", "mixture_jsonl", "mixture_manifest"}
        if any(value for key, value in presence.items() if key not in allowed) or any_adapter:
            raise ValueError("artifacts exist before retraining plan")
        stage = "ready_to_prepare_plan"
        next_action = "prepare_manual_retraining_plan"
    elif not complete_adapter:
        later = {"bound_protocol", "claim", "raw_run", "raw_run_manifest", "result", "receipt"}
        if any(presence[name] for name in later):
            raise ValueError("artifacts exist before adapter training")
        stage = "ready_for_manual_training"
        next_action = "run_acknowledged_manual_training"
    elif not presence["bound_protocol"]:
        later = {"claim", "raw_run", "raw_run_manifest", "result", "receipt"}
        if any(presence[name] for name in later):
            raise ValueError("holdout artifacts exist before candidate binding")
        stage = "ready_to_bind_candidate"
        next_action = "bind_trained_candidate"
    elif not presence["claim"]:
        if raw_complete or presence["result"] or presence["receipt"]:
            raise ValueError("holdout artifacts exist without an execution claim")
        stage = "ready_for_single_use_holdout"
        next_action = "manually_acknowledge_and_execute_once"
    else:
        if presence["receipt"]:
            receipt = _json(paths["receipt"])
            status = receipt.get("status")
            if status == "consumed_success":
                if not raw_complete or not presence["result"]:
                    raise ValueError("successful receipt is missing run or result artifacts")
                stage = "holdout_consumed_success"
                next_action = "review_frozen_result_no_rerun"
            elif status == "consumed_failed":
                stage = "holdout_consumed_failed"
                next_action = "investigate_failure_do_not_rerun"
            else:
                raise ValueError("unknown holdout consumption receipt status")
        else:
            stage = "holdout_claimed_incomplete"
            next_action = "investigate_claim_do_not_rerun"

    return {
        "schema_version": SCHEMA_VERSION,
        "stage": stage,
        "next_action": next_action,
        "admission": {
            "status": admission["status"],
            "eligible_distinct_judgment_count": admission["eligible_distinct_judgment_count"],
            "minimum_distinct_judgments": admission["minimum_distinct_judgments"],
            "candidate_set_sha256": admission["candidate_set_sha256"],
        },
        "artifact_presence": {**presence, "adapter_complete": complete_adapter},
        "run_root_exists": run_root.exists(),
        "mutations_performed": False,
        "automatic_training_allowed": False,
        "automatic_holdout_execution_allowed": False,
        "automatic_deployment_allowed": False,
        "contains_request_content": False,
        "contains_user_ids": False,
    }


def inspect_database(database: Path, run_root: Path) -> dict[str, Any]:
    database = database.resolve()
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
            result = inspect_state(db, run_root)
    finally:
        engine.dispose()
    after = sha256_file(database)
    if before != after:
        raise RuntimeError("source database changed during pipeline inspection")
    return {
        **result,
        "source_database_sha256": before,
        "source_database_unchanged": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = inspect_database(args.database, args.run_root)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"retraining state inspection failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
