#!/usr/bin/env python3
"""Run a bounded stored-STT judgment-to-feedback batch in an isolated database."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.manage_feedback_user_staging import default_paths, start, stop
from scripts.run_feedback_bounded_shadow import read_private_environment, process_scoped_feedback
from scripts.run_feedback_synthetic_shadow import run as run_pipeline

MAX_SAMPLE_SIZE = 10


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require_private(path: Path, label: str) -> None:
    try:
        path.resolve().relative_to(ROOT.resolve())
    except ValueError:
        return
    raise ValueError(f"{label} must stay outside Git workspace")


def run(args: argparse.Namespace, *, paths=None, start_runner: Callable = start,
        stop_runner: Callable = stop, pipeline_runner: Callable = run_pipeline) -> dict[str, Any]:
    paths = paths or default_paths()
    if not 1 <= args.sample_size <= MAX_SAMPLE_SIZE:
        raise ValueError(f"sample_size must be between 1 and {MAX_SAMPLE_SIZE}")
    require_private(args.inputs, "content-bearing inputs")
    require_private(args.raw_dir, "raw model output directory")
    require_private(args.database, "isolated database")
    for path in (args.raw_dir, args.database, args.summary):
        if path.exists():
            raise FileExistsError(f"refusing to overwrite {path}")

    source_before = sha256_file(paths.database)
    lifecycle = result = stop_result = None
    caught: BaseException | None = None
    try:
        lifecycle = start_runner(paths, timeout=args.lifecycle_timeout)
        private = read_private_environment(paths.feedback_environment)
        with process_scoped_feedback(private):
            result = pipeline_runner(argparse.Namespace(
                inputs=args.inputs, raw_dir=args.raw_dir, database=args.database,
                summary=args.summary,
                judgment_endpoint="http://127.0.0.1:1234/v1/chat/completions",
                bounded_sample_size=args.sample_size, judgment_model="judgment-v02d",
                judgment_adapter="judgment-qwen3-4b-failure-focus-v0.2-d",
                judgment_model_sha256=private.get("JUDGMENT_MODEL_SHA256"),
                judgment_adapter_sha256=private.get("JUDGMENT_ADAPTER_SHA256"),
                timeout=args.request_timeout,
                scope="actual_stored_stt_operational_shadow_only", overwrite=False,
            ))
    except BaseException as exc:
        caught = exc
    finally:
        try:
            stop_result = stop_runner(paths)
        except BaseException as exc:
            caught = caught or exc
    if caught is not None:
        raise caught
    if lifecycle is None or result is None or stop_result is None:
        raise RuntimeError("bounded actual batch did not produce complete lifecycle evidence")

    source_after = sha256_file(paths.database)
    if source_before != source_after:
        raise RuntimeError("source staging database changed during bounded actual batch")
    service_keys = ("judgment_model_service", "feedback_model_service", "api_service", "worker_service")
    if any(stop_result.get(key) != "inactive" for key in service_keys):
        raise RuntimeError("not every staging service stopped")
    result.pop("raw_judgment_path", None)
    result.pop("isolated_database_path", None)
    result["lifecycle"] = {
        "preflight_passed": bool(lifecycle.get("preflight_passed")),
        "worker_started": bool(lifecycle.get("worker_started")),
        "all_services_stopped": True,
        "feature_flags_remained_disabled": all(not lifecycle.get(key, False) for key in (
            "judgment_enabled", "judgment_shadow_enabled", "feedback_audit_enabled")),
    }
    result["source_integrity"] = {
        "database_sha256_before": source_before,
        "database_sha256_after": source_after,
        "database_unchanged": True,
    }
    result["private_artifacts"] = {
        "paths_tracked": False,
        "isolated_database_sha256": sha256_file(args.database),
    }
    result["contains_source_text"] = False
    result["contains_user_ids"] = False
    args.summary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--sample-size", type=int, default=5)
    parser.add_argument("--request-timeout", type=float, default=120.0)
    parser.add_argument("--lifecycle-timeout", type=float, default=600.0)
    args = parser.parse_args()
    try:
        result = run(args)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"bounded actual batch failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
