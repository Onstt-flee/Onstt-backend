#!/usr/bin/env python3
"""Bind one trained feedback-retraining candidate before holdout v0.6 inference."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))

from scripts.export_feedback_review_candidates import sha256_file
from training.judgment.train_feedback_retraining_plan import validate_plan

SCHEMA_VERSION="judgment-holdout-v0.6-candidate-binding-v0.1"
RECEIPT_SCHEMA="feedback-judgment-retraining-receipt-v0.1"


def _json(path: Path) -> dict[str,Any]:
    value=json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value,dict): raise ValueError(f"expected JSON object: {path}")
    return value


def _directory_fingerprint(files: dict[str,str]) -> str:
    payload=json.dumps(files,sort_keys=True,separators=(",",":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _atomic_json(path: Path,payload: dict[str,Any]) -> str:
    path.parent.mkdir(parents=True,exist_ok=True); temporary:Path|None=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",newline="\n",dir=path.parent,
            prefix=f".{path.name}.",suffix=".tmp",delete=False) as stream:
            temporary=Path(stream.name); os.chmod(temporary,0o600)
            json.dump(payload,stream,ensure_ascii=False,indent=2,sort_keys=True); stream.write("\n")
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary,path); temporary=None; return sha256_file(path)
    finally:
        if temporary is not None: temporary.unlink(missing_ok=True)


def bind_candidate(plan_path:Path,adapter:Path,output:Path,*,alias:str) -> dict[str,Any]:
    if output.exists(): raise FileExistsError(f"refusing to overwrite {output}")
    if output.suffix != ".json": raise ValueError("bound protocol must use .json")
    if not alias or any(ch.isspace() for ch in alias): raise ValueError("candidate alias must be nonblank without whitespace")
    config,validation=validate_plan(plan_path,require_output_absent=False)
    expected_adapter=Path(config["output_dir"]).resolve()
    if adapter.resolve()!=expected_adapter: raise ValueError("adapter path does not match training plan")
    names=("adapter_model.safetensors","adapter_config.json","run_manifest.json","feedback_retraining_receipt.json")
    paths={name:adapter/name for name in names}
    for path in paths.values():
        if not path.is_file(): raise FileNotFoundError(path)
    hashes={name:sha256_file(path) for name,path in paths.items()}
    run=_json(paths["run_manifest.json"]); receipt=_json(paths["feedback_retraining_receipt.json"])
    plan_hash=sha256_file(plan_path)
    if receipt.get("schema_version")!=RECEIPT_SCHEMA or receipt.get("plan_sha256")!=plan_hash:
        raise ValueError("training receipt does not match the plan")
    if receipt.get("run_manifest_sha256")!=hashes["run_manifest.json"]:
        raise ValueError("training receipt run manifest hash mismatch")
    if receipt.get("smoke") is not False: raise ValueError("smoke adapter cannot be bound")
    if receipt.get("automatic_deployment_allowed") is not False or receipt.get("holdout_inference_performed") is not False:
        raise ValueError("training receipt safety policy mismatch")
    iv=run.get("input_validation",{})
    if iv.get("plan_sha256")!=plan_hash or iv.get("train_sha256")!=validation["train_sha256"] or iv.get("eval_sha256")!=validation["eval_sha256"]:
        raise ValueError("run manifest input validation does not match the plan")
    original_protocol=Path(_json(plan_path)["holdout_binding_pending"]["protocol_path"])
    protocol=_json(original_protocol)
    if protocol.get("status")!="sealed_waiting_for_candidate_binding" or protocol.get("candidate_binding",{}).get("status")!="not_created":
        raise ValueError("holdout protocol is not available for binding")
    if protocol.get("holdout",{}).get("model_inference_count_before_protocol_freeze")!=0:
        raise ValueError("holdout inference already occurred")
    bound={**protocol,"schema_version":SCHEMA_VERSION,"status":"candidate_bound_before_inference",
      "bound_at":datetime.now(timezone.utc).isoformat(),
      "source_protocol":{"path":str(original_protocol.resolve()),"sha256":sha256_file(original_protocol)},
      "candidate_binding":{"status":"bound_before_inference","alias":alias,"plan_path":str(plan_path.resolve()),
        "plan_sha256":plan_hash,"adapter_path":str(adapter.resolve()),"adapter_files_sha256":hashes,
        "adapter_fingerprint_sha256":_directory_fingerprint(hashes),"run_manifest_sha256":hashes["run_manifest.json"],
        "receipt_sha256":hashes["feedback_retraining_receipt.json"],"smoke":False},
      "execution_state":{"model_inference_count":0,"holdout_consumed":False,
        "automatic_inference_allowed":False,"automatic_deployment_allowed":False,
        "single_manual_execution_required":True}}
    output_hash=_atomic_json(output,bound)
    return {"status":"candidate_bound_before_inference","bound_protocol_created":True,
      "bound_protocol_sha256":output_hash,"adapter_fingerprint_sha256":bound["candidate_binding"]["adapter_fingerprint_sha256"],
      "model_inference_count":0,"automatic_inference_allowed":False,"automatic_deployment_allowed":False}


def main()->int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",type=Path,required=True); parser.add_argument("--adapter",type=Path,required=True)
    parser.add_argument("--alias",required=True); parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    try: result=bind_candidate(args.plan,args.adapter,args.output,alias=args.alias)
    except (OSError,ValueError) as exc:
        print(f"candidate binding failed: {exc}",file=sys.stderr); return 1
    print(json.dumps(result,ensure_ascii=False,indent=2)); return 0


if __name__=="__main__": raise SystemExit(main())
