#!/usr/bin/env python3
"""Run a fixed two-case feedback shadow inside a managed inert lifecycle."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Iterator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.manage_feedback_user_staging import (
    FeedbackStagingPaths,
    default_paths,
    start as lifecycle_start,
    stop as lifecycle_stop,
)
from scripts.manage_judgment_user_staging import _safe_environment_stat
from scripts.run_feedback_branch_smoke import CASES, run as run_branch_smoke


Start = Callable[..., dict[str, Any]]
Stop = Callable[..., dict[str, Any]]
Shadow = Callable[[Path], dict[str, Any]]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_private_environment(path: Path) -> dict[str, str]:
    _safe_environment_stat(path)
    result: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"invalid private environment line {number}")
        name, value = line.split("=", 1)
        if not name or name in result:
            raise ValueError(f"duplicate or blank private environment key at line {number}")
        result[name] = value
    return result


@contextmanager
def process_scoped_feedback(environment: dict[str, str]) -> Iterator[None]:
    allowed = {
        name: value for name, value in environment.items()
        if name.startswith("FEEDBACK_") or name in {
            "JUDGMENT_MODEL_SHA256", "JUDGMENT_ADAPTER_SHA256"
        }
    }
    required = {
        "FEEDBACK_ENDPOINT", "FEEDBACK_MODEL", "FEEDBACK_ADAPTER",
        "FEEDBACK_MODEL_SHA256", "FEEDBACK_CONTRACT_VERSION",
        "FEEDBACK_ADMIN_TOKEN",
    }
    missing = sorted(required - allowed.keys())
    if missing:
        raise ValueError(f"private feedback environment is missing keys: {missing}")
    allowed["FEEDBACK_AUDIT_ENABLED"] = "true"
    previous = {name: os.environ.get(name) for name in allowed}
    try:
        os.environ.update(allowed)
        yield
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def run(
    paths: FeedbackStagingPaths,
    database: Path,
    *,
    timeout: float = 600.0,
    start_runner: Start = lifecycle_start,
    stop_runner: Stop = lifecycle_stop,
    shadow_runner: Shadow = run_branch_smoke,
) -> dict[str, Any]:
    database = database.resolve()
    if database.exists() or database.is_symlink():
        raise FileExistsError(database)
    try:
        database.relative_to(ROOT.resolve())
    except ValueError:
        pass
    else:
        raise ValueError("content-bearing bounded shadow database must stay outside Git")

    source_hash_before = sha256_file(paths.database)
    lifecycle = start_runner(paths, timeout=timeout)
    shadow: dict[str, Any] | None = None
    stop_result: dict[str, Any] | None = None
    try:
        private = read_private_environment(paths.feedback_environment)
        with process_scoped_feedback(private):
            shadow = shadow_runner(database)
        if shadow.get("case_count") != len(CASES) or len(CASES) != 2:
            raise ValueError("bounded shadow must process exactly two fixed cases")
    finally:
        stop_result = stop_runner(paths)

    source_hash_after = sha256_file(paths.database)
    if source_hash_before != source_hash_after:
        raise ValueError("staging database changed during bounded shadow")
    if shadow is None or stop_result is None:
        raise RuntimeError("bounded shadow did not produce a final result")
    services = (
        "judgment_model_service", "feedback_model_service",
        "api_service", "worker_service",
    )
    if any(stop_result[name] != "inactive" for name in services):
        raise RuntimeError("bounded shadow did not stop every service")
    return {
        "schema_version": "feedback-bounded-shadow-v0.1",
        "scope": "two_fixed_synthetic_operational_cases",
        "passed": bool(lifecycle.get("preflight_passed") and shadow.get("passed")),
        "case_count": shadow["case_count"],
        "verdict_counts": shadow["verdict_counts"],
        "audit_count": shadow["audit_count"],
        "lifecycle_preflight_passed": lifecycle["preflight_passed"],
        "worker_started": lifecycle["worker_started"],
        "feature_flags_remained_disabled": all(
            not lifecycle[name] for name in (
                "judgment_enabled", "judgment_shadow_enabled",
                "feedback_audit_enabled",
            )
        ),
        "all_services_stopped": True,
        "staging_database_sha256_before": source_hash_before,
        "staging_database_sha256_after": source_hash_after,
        "staging_database_unchanged": True,
        "private_database_sha256": sha256_file(database),
        "contains_request_content": False,
        "quality_claim_allowed": False,
        "authorizes_learner_exposure": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args()
    if args.output.exists() or args.database.exists():
        print("refusing to overwrite an existing artifact", file=sys.stderr)
        return 1
    try:
        result = run(default_paths(), args.database, timeout=args.timeout)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"bounded shadow failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
