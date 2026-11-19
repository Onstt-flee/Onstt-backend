#!/usr/bin/env python3
"""Execute a bound judgment holdout exactly once and freeze its score."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.judgment.runner import (
    PROMPT_VERSION_V2,
    Transport,
    _artifact_paths,
    _validate_endpoint,
    call_endpoint,
    run_evaluation,
)
from evaluation.judgment.dataset import load_records, validate_records
from evaluation.judgment.scorer import score_run
from scripts.bind_feedback_retraining_candidate import (
    SCHEMA_VERSION as BOUND_SCHEMA_VERSION,
    _directory_fingerprint,
)
from scripts.export_feedback_review_candidates import sha256_file

CLAIM_SCHEMA = "judgment-holdout-v0.6-execution-claim-v0.1"
RECEIPT_SCHEMA = "judgment-holdout-v0.6-consumption-receipt-v0.1"
RESULT_SCHEMA = "judgment-holdout-v0.6-single-use-result-v0.1"


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _resolve_recorded_path(value: Any) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError("recorded path must be a nonblank string")
    path = Path(value)
    return (ROOT / path).resolve() if not path.is_absolute() else path.resolve()


def _atomic_json(path: Path, payload: dict[str, Any], *, exclusive: bool = False) -> str:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if exclusive:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    else:
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return hashlib.sha256(encoded).hexdigest()


def _validate_bound_protocol(path: Path, model: str) -> tuple[dict[str, Any], Path]:
    path = path.resolve()
    bound = _json(path)
    if bound.get("schema_version") != BOUND_SCHEMA_VERSION:
        raise ValueError("unsupported candidate-bound protocol schema")
    if bound.get("status") != "candidate_bound_before_inference":
        raise ValueError("candidate is not bound before inference")
    state = bound.get("execution_state")
    if not isinstance(state, dict):
        raise ValueError("missing execution_state")
    if (
        state.get("model_inference_count") != 0
        or state.get("holdout_consumed") is not False
        or state.get("automatic_inference_allowed") is not False
        or state.get("single_manual_execution_required") is not True
    ):
        raise ValueError("bound protocol is not eligible for its single manual execution")

    binding = bound.get("candidate_binding")
    if not isinstance(binding, dict) or binding.get("status") != "bound_before_inference":
        raise ValueError("candidate binding is incomplete")
    if binding.get("alias") != model:
        raise ValueError("served model alias does not match the bound candidate")
    if binding.get("smoke") is not False:
        raise ValueError("smoke candidate cannot consume the holdout")

    source = bound.get("source_protocol")
    if not isinstance(source, dict):
        raise ValueError("source protocol is missing")
    source_path = _resolve_recorded_path(source.get("path"))
    if not source_path.is_file() or sha256_file(source_path) != source.get("sha256"):
        raise ValueError("source protocol hash mismatch")

    plan_path = _resolve_recorded_path(binding.get("plan_path"))
    if not plan_path.is_file() or sha256_file(plan_path) != binding.get("plan_sha256"):
        raise ValueError("training plan hash mismatch")

    adapter_path = _resolve_recorded_path(binding.get("adapter_path"))
    recorded_files = binding.get("adapter_files_sha256")
    if not isinstance(recorded_files, dict) or not recorded_files:
        raise ValueError("adapter file hashes are missing")
    actual_files: dict[str, str] = {}
    for name, expected_hash in sorted(recorded_files.items()):
        if Path(name).name != name or not isinstance(expected_hash, str):
            raise ValueError("invalid adapter file hash entry")
        candidate = adapter_path / name
        if not candidate.is_file():
            raise FileNotFoundError(candidate)
        actual_files[name] = sha256_file(candidate)
        if actual_files[name] != expected_hash:
            raise ValueError(f"adapter file hash mismatch: {name}")
    if _directory_fingerprint(actual_files) != binding.get("adapter_fingerprint_sha256"):
        raise ValueError("adapter fingerprint mismatch")

    holdout = bound.get("holdout")
    if not isinstance(holdout, dict) or holdout.get("single_use") is not True:
        raise ValueError("holdout is not marked single-use")
    dataset_path = _resolve_recorded_path(holdout.get("path"))
    manifest_path = _resolve_recorded_path(holdout.get("manifest_path"))
    if not dataset_path.is_file() or sha256_file(dataset_path) != holdout.get("sha256"):
        raise ValueError("holdout dataset hash mismatch")
    if not manifest_path.is_file() or sha256_file(manifest_path) != holdout.get("manifest_sha256"):
        raise ValueError("holdout manifest hash mismatch")
    manifest = _json(manifest_path)
    if (
        manifest.get("sha256") != holdout.get("sha256")
        or manifest.get("records") != holdout.get("records")
        or manifest.get("role") != "sealed_blind_holdout"
    ):
        raise ValueError("holdout manifest does not match the bound protocol")
    return bound, dataset_path


def _ensure_artifacts_absent(paths: list[Path]) -> None:
    existing = [str(path) for path in paths if path.exists()]
    if existing:
        raise FileExistsError("single-use artifact already exists: " + ", ".join(existing))


def _assess(score: dict[str, Any], thresholds: dict[str, Any]) -> dict[str, Any]:
    metrics = score["metrics"]
    mapping = {
        "json_contract_success_rate_min": ("json_contract_success_rate", ">="),
        "overcorrection_rate_max": ("overcorrection_rate", "<="),
        "correction_detection_precision_min": ("correction_detection_precision", ">="),
        "correction_detection_recall_min": ("correction_detection_recall", ">="),
        "clear_case_handling_rate_min": ("clear_case_handling_rate", ">="),
        "correct_withholding_rate_min": ("correct_withholding_rate", ">="),
        "accepted_correction_rate_min": ("accepted_correction_rate_end_to_end", ">="),
        "compound_complete_rate_min": ("compound_complete_rate", ">="),
    }
    checks: dict[str, Any] = {}
    for threshold_name, (metric_name, operator) in mapping.items():
        target = thresholds.get(threshold_name)
        observed = metrics[metric_name]["value"]
        passed = (
            isinstance(target, (int, float))
            and observed is not None
            and (observed >= target if operator == ">=" else observed <= target)
        )
        checks[threshold_name] = {
            "metric": metric_name,
            "operator": operator,
            "target": target,
            "observed": observed,
            "passed": passed,
        }
    latency = score["performance"]["latency_ms"]["p95"]
    latency_target = thresholds.get("p95_latency_ms_max")
    checks["p95_latency_ms_max"] = {
        "metric": "performance.latency_ms.p95",
        "operator": "<=",
        "target": latency_target,
        "observed": latency,
        "passed": isinstance(latency_target, (int, float)) and latency is not None and latency <= latency_target,
    }
    return {"eligible": all(item["passed"] for item in checks.values()), "checks": checks}


def execute_once(
    *,
    bound_protocol_path: Path,
    endpoint: str,
    model: str,
    output_path: Path,
    claim_path: Path,
    result_path: Path,
    receipt_path: Path,
    transport: Transport = call_endpoint,
    score_function: Callable[..., dict[str, Any]] = score_run,
    api_key: str | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    bound_protocol_path = bound_protocol_path.resolve()
    output_path = output_path.resolve()
    claim_path = claim_path.resolve()
    result_path = result_path.resolve()
    receipt_path = receipt_path.resolve()
    _validate_endpoint(endpoint)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        raise ValueError("timeout must be positive")
    run_partial, run_manifest = _artifact_paths(output_path)
    _ensure_artifacts_absent([
        claim_path, output_path, run_partial, run_manifest, result_path, receipt_path,
    ])
    bound, dataset_path = _validate_bound_protocol(bound_protocol_path, model)
    if output_path == dataset_path:
        raise ValueError("raw output cannot overwrite the holdout")
    try:
        output_path.relative_to(ROOT)
    except ValueError:
        pass
    else:
        raise ValueError("raw model output must be stored outside the Git workspace")
    records = load_records(dataset_path)
    validate_records(records)
    if len(records) != bound["holdout"]["records"]:
        raise ValueError("holdout record count mismatch")
    if any(row["review"]["status"] == "provisional" for row in records):
        raise ValueError("holdout contains provisional labels")
    claim = {
        "schema_version": CLAIM_SCHEMA,
        "status": "claimed_for_single_manual_execution",
        "claimed_at": datetime.now(timezone.utc).isoformat(),
        "bound_protocol_path": str(bound_protocol_path),
        "bound_protocol_sha256": sha256_file(bound_protocol_path),
        "holdout_sha256": bound["holdout"]["sha256"],
        "candidate_alias": model,
        "adapter_fingerprint_sha256": bound["candidate_binding"]["adapter_fingerprint_sha256"],
        "output_path": str(output_path),
        "result_path": str(result_path),
        "receipt_path": str(receipt_path),
        "automatic_rerun_allowed": False,
    }
    claim_hash = _atomic_json(claim_path, claim, exclusive=True)
    try:
        manifest = run_evaluation(
            dataset_path=dataset_path,
            endpoint=endpoint,
            model=model,
            output_path=output_path,
            temperature=0.0,
            top_p=1.0,
            max_tokens=512,
            prompt_version=PROMPT_VERSION_V2,
            timeout=timeout,
            api_key=api_key,
            overwrite=False,
            transport=transport,
        )
        if manifest["input_count"] != bound["holdout"]["records"]:
            raise ValueError("single-use run did not cover every holdout record")
        score = score_function(output_path, dataset_path=dataset_path)
        eligibility = _assess(score, bound["eligibility_thresholds"])
        result = {
            "schema_version": RESULT_SCHEMA,
            "status": "consumed_scored",
            "bound_protocol_sha256": claim["bound_protocol_sha256"],
            "claim_sha256": claim_hash,
            "holdout_sha256": claim["holdout_sha256"],
            "candidate_alias": model,
            "adapter_fingerprint_sha256": claim["adapter_fingerprint_sha256"],
            "run_manifest": manifest,
            "score": score,
            "eligibility": eligibility,
            "automatic_deployment_allowed": False,
            "post_result_tuning_on_this_holdout_allowed": False,
        }
        result_hash = _atomic_json(result_path, result, exclusive=True)
        receipt = {
            "schema_version": RECEIPT_SCHEMA,
            "status": "consumed_success",
            "consumed_at": datetime.now(timezone.utc).isoformat(),
            "bound_protocol_sha256": claim["bound_protocol_sha256"],
            "claim_sha256": claim_hash,
            "raw_output_sha256": sha256_file(output_path),
            "run_manifest_sha256": sha256_file(run_manifest),
            "result_sha256": result_hash,
            "holdout_inference_count": manifest["input_count"],
            "eligible": eligibility["eligible"],
            "automatic_rerun_allowed": False,
            "automatic_deployment_allowed": False,
        }
        receipt_hash = _atomic_json(receipt_path, receipt, exclusive=True)
        return {
            "status": receipt["status"],
            "eligible": eligibility["eligible"],
            "records": manifest["input_count"],
            "contract_valid": manifest["contract_valid_count"],
            "result_sha256": result_hash,
            "receipt_sha256": receipt_hash,
        }
    except BaseException as exc:
        failure = {
            "schema_version": RECEIPT_SCHEMA,
            "status": "consumed_failed",
            "consumed_at": datetime.now(timezone.utc).isoformat(),
            "bound_protocol_sha256": claim["bound_protocol_sha256"],
            "claim_sha256": claim_hash,
            "holdout_inference_may_have_occurred": True,
            "failure_type": type(exc).__name__,
            "automatic_rerun_allowed": False,
            "automatic_deployment_allowed": False,
        }
        if not receipt_path.exists():
            _atomic_json(receipt_path, failure, exclusive=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bound-protocol", type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--claim", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--api-key-env", default=None)
    parser.add_argument("--acknowledge-single-use-holdout", action="store_true")
    args = parser.parse_args(argv)
    if not args.acknowledge_single_use_holdout:
        parser.error("--acknowledge-single-use-holdout is required")
    api_key = os.environ.get(args.api_key_env) if args.api_key_env else None
    try:
        result = execute_once(
            bound_protocol_path=args.bound_protocol,
            endpoint=args.endpoint,
            model=args.model,
            output_path=args.output,
            claim_path=args.claim,
            result_path=args.result,
            receipt_path=args.receipt,
            timeout=args.timeout,
            api_key=api_key,
        )
    except (OSError, ValueError) as exc:
        print(f"single-use holdout execution failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
