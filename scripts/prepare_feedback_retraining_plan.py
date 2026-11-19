#!/usr/bin/env python3
"""Prepare a fail-closed judgment retraining plan after feedback admission."""
from __future__ import annotations

import argparse
import hashlib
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

from analyzer.feedback_admin import training_admission
from scripts.export_feedback_review_candidates import sha256_file
from training.judgment.train_lora import load_chatml

SCHEMA_VERSION = "feedback-judgment-retraining-plan-v0.1"
MIXTURE_SCHEMA = "feedback-anchor-mixture-v0.1"
MATERIALIZATION_SCHEMA = "feedback-training-materialization-manifest-v0.1"
HOLDOUT_PROTOCOL = "judgment-holdout-v0.6-feedback-retraining-seal-1"


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _chatml_inputs(path: Path) -> set[str]:
    result: set[str] = set()
    for row in load_chatml(path):
        model_input = json.loads(row["messages"][1]["content"])
        text = model_input.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"blank model input in {path}")
        if text in result:
            raise ValueError(f"duplicate model input in {path}")
        result.add(text)
    return result



def _validate_reviewed_eval(
    eval_jsonl: Path, eval_source: Path, eval_source_manifest: Path
) -> set[str]:
    metadata = _json(eval_source_manifest)
    if metadata.get("status") != "user_reviewed":
        raise ValueError("eval source manifest is not user_reviewed")
    if metadata.get("dataset_sha256") != sha256_file(eval_source):
        raise ValueError("eval source hash mismatch")
    reviewed: dict[str, str] = {}
    with eval_source.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row.get("split") != "pilot_dev":
                continue
            if row.get("review", {}).get("status") != "user_reviewed":
                raise ValueError("eval source contains an unreviewed pilot_dev row")
            reviewed[json.dumps(row["input"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))] = (
                json.dumps(row["expected"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
    inputs: set[str] = set()
    for row in load_chatml(eval_jsonl):
        user = row["messages"][1]["content"]
        expected = json.dumps(json.loads(row["messages"][2]["content"]), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if reviewed.get(user) != expected:
            raise ValueError("eval ChatML does not match user_reviewed pilot_dev source")
        text = json.loads(user)["text"]
        if text in inputs: raise ValueError("duplicate eval model input")
        inputs.add(text)
    return inputs

def _holdout_inputs(path: Path) -> set[str]:
    result: set[str] = set()
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            row = json.loads(line)
            text = row.get("input", {}).get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"blank holdout input at line {line_number}")
            if text in result:
                raise ValueError("duplicate holdout input")
            result.add(text)
    if not result:
        raise ValueError("empty holdout")
    return result


def _atomic_json(path: Path, payload: dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path); temporary = None
        return sha256_file(path)
    finally:
        if temporary is not None: temporary.unlink(missing_ok=True)


def prepare_ready_plan(admission: dict[str, Any], *, feedback_jsonl: Path,
    feedback_manifest: Path, mixture_jsonl: Path, mixture_manifest: Path,
    eval_jsonl: Path, eval_source: Path, eval_source_manifest: Path,
    holdout: Path, holdout_manifest: Path,
    holdout_protocol: Path, base_model: Path, adapter_output: Path,
    output_plan: Path) -> dict[str, Any]:
    required = (feedback_jsonl, feedback_manifest, mixture_jsonl, mixture_manifest,
                eval_jsonl, eval_source, eval_source_manifest,
                holdout, holdout_manifest, holdout_protocol)
    for path in required:
        if not path.is_file(): raise FileNotFoundError(path)
    if not base_model.is_dir() or not (base_model / "MODEL_MANIFEST.json").is_file():
        raise FileNotFoundError(base_model / "MODEL_MANIFEST.json")
    if adapter_output.exists():
        raise FileExistsError(f"refusing existing adapter output: {adapter_output}")

    source = _json(feedback_manifest)
    if source.get("schema_version") != MATERIALIZATION_SCHEMA:
        raise ValueError("unsupported feedback materialization manifest")
    if source.get("admission_candidate_set_sha256") != admission["candidate_set_sha256"]:
        raise ValueError("admission candidate set changed after materialization")
    if source.get("record_count") != admission["eligible_distinct_judgment_count"]:
        raise ValueError("admission count changed after materialization")
    if source.get("dataset_sha256") != sha256_file(feedback_jsonl):
        raise ValueError("feedback JSONL hash mismatch")
    if source.get("review_status") != "feedback_model_reviewed":
        raise ValueError("feedback materialization review status mismatch")
    if source.get("automatic_training_allowed") is not False or source.get("requires_new_holdout_before_training") is not True:
        raise ValueError("feedback materialization safety policy mismatch")
    if not isinstance(source.get("records"), list) or len(source["records"]) != source["record_count"]:
        raise ValueError("feedback provenance record count mismatch")

    mixture = _json(mixture_manifest)
    if mixture.get("schema_version") != MIXTURE_SCHEMA:
        raise ValueError("unsupported mixture manifest")
    if mixture.get("feedback_manifest_sha256") != sha256_file(feedback_manifest):
        raise ValueError("mixture references a different feedback manifest")
    if mixture.get("output_sha256") != sha256_file(mixture_jsonl):
        raise ValueError("mixture JSONL hash mismatch")
    if mixture.get("feedback_record_count") != source["record_count"]:
        raise ValueError("mixture feedback count mismatch")
    total = mixture.get("total_record_count")
    anchors = mixture.get("safety_anchor_record_count")
    if not isinstance(total, int) or not isinstance(anchors, int) or total < 200:
        raise ValueError("invalid mixture counts")
    if anchors / total < 0.5 or mixture.get("safety_anchor_review_status") != "user_reviewed":
        raise ValueError("mixture does not contain at least 50% user-reviewed anchors")
    if mixture.get("automatic_training_allowed") is not False or mixture.get("requires_new_holdout_before_training") is not True:
        raise ValueError("mixture must prohibit automatic training and require a new holdout")

    sealed = _json(holdout_manifest); protocol = _json(holdout_protocol)
    if sealed.get("sha256") != sha256_file(holdout):
        raise ValueError("holdout hash mismatch")
    if sealed.get("records") != 120 or sealed.get("role") != "sealed_blind_holdout":
        raise ValueError("invalid holdout manifest")
    if sealed.get("review_status") != "generated_validated":
        raise ValueError("unexpected holdout review status")
    if protocol.get("protocol_version") != HOLDOUT_PROTOCOL:
        raise ValueError("unsupported holdout protocol")
    if protocol.get("status") != "sealed_waiting_for_candidate_binding":
        raise ValueError("holdout is not waiting for candidate binding")
    hp = protocol.get("holdout", {})
    if hp.get("sha256") != sha256_file(holdout) or hp.get("manifest_sha256") != sha256_file(holdout_manifest):
        raise ValueError("holdout protocol hash mismatch")
    if hp.get("model_inference_count_before_protocol_freeze") != 0:
        raise ValueError("holdout was already used before protocol freeze")
    if protocol.get("candidate_binding", {}).get("status") != "not_created":
        raise ValueError("holdout already has a candidate binding")

    train_inputs = _chatml_inputs(mixture_jsonl)
    eval_inputs = _validate_reviewed_eval(eval_jsonl, eval_source, eval_source_manifest)
    if train_inputs & eval_inputs: raise ValueError("train/eval input overlap")
    holdout_inputs = _holdout_inputs(holdout)
    if train_inputs & holdout_inputs or eval_inputs & holdout_inputs:
        raise ValueError("training or eval input overlaps sealed holdout")

    plan = {
        "schema_version": SCHEMA_VERSION,
        "status": "ready_for_manual_training",
        "experiment_id": "judgment-qwen3-4b-feedback-retraining-v0.1",
        "base_model": {"path": str(base_model.resolve()),
            "manifest_sha256": sha256_file(base_model / "MODEL_MANIFEST.json")},
        "training": {"train_file": str(mixture_jsonl.resolve()),
            "train_sha256": sha256_file(mixture_jsonl), "train_count": total,
            "eval_file": str(eval_jsonl.resolve()), "eval_sha256": sha256_file(eval_jsonl),
            "eval_count": len(eval_inputs), "adapter_output": str(adapter_output.resolve()),
            "max_length": 768, "num_train_epochs": 3.0, "max_steps": 45, "learning_rate": 0.0002,
            "per_device_train_batch_size": 1, "gradient_accumulation_steps": 16,
            "warmup_steps": 3, "weight_decay": 0.01, "lora_r": 16,
            "lora_alpha": 32, "lora_dropout": 0.05,
            "target_modules": ["q_proj","k_proj","v_proj","o_proj","gate_proj","up_proj","down_proj"],
            "seed": 42},
        "provenance": {"admission_candidate_set_sha256": admission["candidate_set_sha256"],
            "feedback_manifest_sha256": sha256_file(feedback_manifest),
            "mixture_manifest_sha256": sha256_file(mixture_manifest)},
        "holdout_binding_pending": {"protocol_path": str(holdout_protocol.resolve()),
            "protocol_sha256": sha256_file(holdout_protocol), "holdout_sha256": sha256_file(holdout)},
        "manual_training_ack_required": True,
        "automatic_training_allowed": False,
        "automatic_deployment_allowed": False,
        "contains_request_content": False,
        "contains_user_ids": False,
        "model_inference_performed": False,
    }
    plan_sha = _atomic_json(output_plan, plan)
    return {"status":"ready_for_manual_training","plan_created":True,
            "plan_sha256":plan_sha,"train_count":total,"eval_count":len(eval_inputs)}


def prepare(db: Session, output_plan: Path, **paths: Any) -> dict[str, Any]:
    if output_plan.suffix != ".json": raise ValueError("output plan must use .json")
    if output_plan.exists(): raise FileExistsError(f"refusing to overwrite {output_plan}")
    admission = training_admission(db)
    if admission["status"] != "ready" or not admission["dataset_generation_allowed"]:
        return {"schema_version":SCHEMA_VERSION,"status":"not_ready",
            "eligible_distinct_judgment_count":admission["eligible_distinct_judgment_count"],
            "minimum_distinct_judgments":admission["minimum_distinct_judgments"],
            "plan_created":False,"reason":"admission_not_ready",
            "automatic_training_allowed":False,"automatic_deployment_allowed":False}
    return prepare_ready_plan(admission, output_plan=output_plan, **paths)


def prepare_database(database: Path, output_plan: Path, **paths: Any) -> dict[str, Any]:
    if not database.is_file(): raise FileNotFoundError(database)
    before=sha256_file(database)
    engine=create_engine(f"sqlite:///file:{database.resolve()}?mode=ro&uri=true",
                         connect_args={"check_same_thread":False})
    SessionLocal=sessionmaker(bind=engine,autoflush=False,autocommit=False)
    try:
        with SessionLocal() as db: result=prepare(db,output_plan,**paths)
    finally: engine.dispose()
    after=sha256_file(database)
    if before != after:
        output_plan.unlink(missing_ok=True); raise RuntimeError("source database changed during preflight")
    return {**result,"source_database_sha256":before,"source_database_unchanged":True}


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database",type=Path,required=True)
    for name in ("feedback-jsonl","feedback-manifest","mixture-jsonl","mixture-manifest",
                 "eval-jsonl","eval-source","eval-source-manifest","holdout","holdout-manifest","holdout-protocol","base-model",
                 "adapter-output","output-plan"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args=parser.parse_args()
    kwargs={key.replace("-","_"):value for key,value in vars(args).items() if key!="database"}
    output_plan=kwargs.pop("output_plan")
    try: result=prepare_database(args.database,output_plan,**kwargs)
    except (OSError,RuntimeError,ValueError) as exc:
        print(f"retraining preflight failed: {exc}",file=sys.stderr); return 1
    print(json.dumps(result,ensure_ascii=False,indent=2)); return 0


if __name__ == "__main__": raise SystemExit(main())
