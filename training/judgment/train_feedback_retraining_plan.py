#!/usr/bin/env python3
"""Validate and manually execute a feedback-governed judgment retraining plan."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.export_feedback_review_candidates import sha256_file
from training.judgment.train_lora import load_chatml, train

PLAN_SCHEMA = "feedback-judgment-retraining-plan-v0.1"
RECEIPT_SCHEMA = "feedback-judgment-retraining-receipt-v0.1"


def _json(path: Path) -> dict[str, Any]:
    value=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value,dict): raise ValueError(f"expected JSON object: {path}")
    return value


def validate_plan(
    path: Path, *, require_output_absent: bool = True
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not path.is_file(): raise FileNotFoundError(path)
    plan=_json(path)
    if plan.get("schema_version") != PLAN_SCHEMA or plan.get("status") != "ready_for_manual_training":
        raise ValueError("unsupported or unready retraining plan")
    required={"manual_training_ack_required":True,"automatic_training_allowed":False,
              "automatic_deployment_allowed":False,"contains_request_content":False,
              "contains_user_ids":False,"model_inference_performed":False}
    if any(plan.get(k) != v for k,v in required.items()):
        raise ValueError("retraining plan safety policy mismatch")
    base=plan.get("base_model",{}); model=Path(base.get("path",""))
    model_manifest=model / "MODEL_MANIFEST.json"
    if not model_manifest.is_file() or base.get("manifest_sha256") != sha256_file(model_manifest):
        raise ValueError("base model manifest hash mismatch")
    training=plan.get("training",{})
    train_path=Path(training.get("train_file","")); eval_path=Path(training.get("eval_file",""))
    if not train_path.is_file() or training.get("train_sha256") != sha256_file(train_path):
        raise ValueError("training JSONL hash mismatch")
    if not eval_path.is_file() or training.get("eval_sha256") != sha256_file(eval_path):
        raise ValueError("evaluation JSONL hash mismatch")
    train_rows=load_chatml(train_path); eval_rows=load_chatml(eval_path)
    if len(train_rows) != training.get("train_count") or len(eval_rows) != training.get("eval_count"):
        raise ValueError("training plan row count mismatch")
    train_inputs={r["messages"][1]["content"] for r in train_rows}
    eval_inputs={r["messages"][1]["content"] for r in eval_rows}
    if len(train_inputs)!=len(train_rows) or len(eval_inputs)!=len(eval_rows) or train_inputs & eval_inputs:
        raise ValueError("duplicate or overlapping train/eval inputs")
    holdout=plan.get("holdout_binding_pending",{}); protocol=Path(holdout.get("protocol_path",""))
    if not protocol.is_file() or holdout.get("protocol_sha256") != sha256_file(protocol):
        raise ValueError("sealed holdout protocol hash mismatch")
    protocol_data=_json(protocol)
    holdout_path=ROOT / protocol_data.get("holdout",{}).get("path","")
    if not holdout_path.is_file() or holdout.get("holdout_sha256") != sha256_file(holdout_path):
        raise ValueError("sealed holdout dataset hash mismatch")
    if protocol_data.get("status") != "sealed_waiting_for_candidate_binding":
        raise ValueError("sealed holdout is no longer available")
    if protocol_data.get("holdout",{}).get("model_inference_count_before_protocol_freeze") != 0:
        raise ValueError("sealed holdout was already used")
    output=Path(training.get("adapter_output",""))
    if require_output_absent and output.exists():
        raise FileExistsError(f"refusing existing adapter output: {output}")
    hyperparameter_keys=("max_length","num_train_epochs","max_steps","learning_rate",
      "per_device_train_batch_size","gradient_accumulation_steps","warmup_steps","weight_decay",
      "lora_r","lora_alpha","lora_dropout","target_modules","seed")
    if any(key not in training for key in hyperparameter_keys):
        raise ValueError("retraining plan is missing hyperparameters")
    config={"experiment_id":plan["experiment_id"],"status":"reviewed_with_generated",
      "model_path":str(model),"train_file":str(train_path),"eval_file":str(eval_path),
      "source_dataset":str(train_path),"output_dir":str(output),
      **{key:training[key] for key in hyperparameter_keys}}
    validation={"plan_sha256":sha256_file(path),"train_count":len(train_rows),
      "eval_count":len(eval_rows),"train_sha256":sha256_file(train_path),
      "eval_sha256":sha256_file(eval_path),"base_model_manifest_sha256":sha256_file(model_manifest),
      "holdout_protocol_sha256":sha256_file(protocol),"holdout_sha256":sha256_file(holdout_path),
      "source_review_statuses":["feedback_model_reviewed","user_reviewed"],
      "automatic_training_allowed":False,"automatic_deployment_allowed":False}
    return config,validation


def _write_receipt(path: Path,payload: dict[str,Any]) -> None:
    temporary: Path|None=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",newline="\n",dir=path.parent,
            prefix=f".{path.name}.",suffix=".tmp",delete=False) as stream:
            temporary=Path(stream.name); os.chmod(temporary,0o600)
            json.dump(payload,stream,ensure_ascii=False,indent=2,sort_keys=True); stream.write("\n")
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary,path); temporary=None
    finally:
        if temporary is not None: temporary.unlink(missing_ok=True)


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",type=Path,required=True)
    parser.add_argument("--validate-only",action="store_true")
    parser.add_argument("--smoke",action="store_true")
    parser.add_argument("--output-dir",type=Path)
    parser.add_argument("--acknowledge-manual-training",action="store_true")
    args=parser.parse_args()
    config,validation=validate_plan(args.plan)
    if args.validate_only:
        print(json.dumps({"status":"validated_not_executed",**validation},ensure_ascii=False,indent=2)); return 0
    if not args.acknowledge_manual_training:
        raise ValueError("manual training requires --acknowledge-manual-training")
    output=args.output_dir or Path(config["output_dir"])
    if args.smoke and args.output_dir is None:
        raise ValueError("smoke training requires an explicit --output-dir")
    manifest=train(config,validation,output_dir=output,smoke=args.smoke)
    run_manifest=output / "run_manifest.json"
    receipt={"schema_version":RECEIPT_SCHEMA,"created_at":datetime.now(timezone.utc).isoformat(),
      "plan_sha256":sha256_file(args.plan),"run_manifest_sha256":sha256_file(run_manifest),
      "adapter_output":str(output.resolve()),"smoke":args.smoke,
      "automatic_deployment_allowed":False,"holdout_inference_performed":False}
    _write_receipt(output / "feedback_retraining_receipt.json",receipt)
    print(json.dumps({"training":manifest,"receipt":receipt},ensure_ascii=False,indent=2)); return 0


if __name__ == "__main__": raise SystemExit(main())
