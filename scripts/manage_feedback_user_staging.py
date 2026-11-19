"""Fail-closed lifecycle manager for disabled dual-model feedback staging."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.manage_judgment_user_staging import (
    environment_flag,
    set_environment_flag,
)


JUDGMENT_SERVICE = "judgment-vllm-dual.service"
FEEDBACK_SERVICE = "feedback-vllm.service"
API_SERVICE = "stt-api-feedback-staging.service"
WORKER_SERVICE = "feedback-worker.service"
JUDGMENT_ALIAS = "judgment-v02d"
FEEDBACK_ALIAS = "feedback-qwen3-8b-v08-stage2-recovery-style"
JUDGMENT_HEALTH = "http://127.0.0.1:1234/health"
JUDGMENT_MODELS = "http://127.0.0.1:1234/v1/models"
FEEDBACK_HEALTH = "http://127.0.0.1:1235/health"
FEEDBACK_MODELS = "http://127.0.0.1:1235/v1/models"
API_HEALTH = "http://127.0.0.1:8001/health"
API_OPENAPI = "http://127.0.0.1:8001/openapi.json"
Runner = Callable[..., subprocess.CompletedProcess[str]]
Opener = Callable[..., Any]


@dataclass(frozen=True)
class FeedbackStagingPaths:
    judgment_environment: Path
    feedback_environment: Path
    database: Path


def default_paths() -> FeedbackStagingPaths:
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    state = Path(os.environ.get("XDG_STATE_HOME", home / ".local/state"))
    return FeedbackStagingPaths(
        judgment_environment=config / "stt-api/judgment-staging.env",
        feedback_environment=config / "stt-api/feedback-staging.env",
        database=state / "stt-api-judgment-staging/stt_data.db",
    )


def _run(runner: Runner, *arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return runner(
        ["systemctl", "--user", *arguments],
        check=check,
        capture_output=True,
        text=True,
    )


def service_state(service: str, runner: Runner = subprocess.run) -> str:
    result = _run(runner, "is-active", service, check=False)
    return result.stdout.strip() or "unknown"


def _request_json(url: str, opener: Opener, timeout: float = 3.0) -> Any:
    with opener(url, timeout=timeout) as response:
        body = response.read()
    return json.loads(body.decode("utf-8")) if body else None


def _wait_until(check: Callable[[], bool], timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except Exception:
            pass
        time.sleep(1.0)
    raise TimeoutError("dual-model staging service did not become ready before timeout")


def _model_ready(health: str, models_url: str, alias: str, opener: Opener) -> bool:
    _request_json(health, opener)
    payload = _request_json(models_url, opener)
    models = payload.get("data", []) if isinstance(payload, dict) else []
    return alias in {item.get("id") for item in models if isinstance(item, dict)}


def api_ready(opener: Opener = urllib.request.urlopen) -> bool:
    health = _request_json(API_HEALTH, opener)
    spec = _request_json(API_OPENAPI, opener)
    paths = spec.get("paths", {}) if isinstance(spec, dict) else {}
    required = {
        "/health/feedback",
        "/ready/feedback",
        "/admin/feedback/audits",
        "/admin/feedback/issues",
        "/admin/feedback/candidates",
        "/admin/feedback/training-readiness",
    }
    return (
        isinstance(health, dict)
        and health.get("status") == "ok"
        and required.issubset(paths)
    )


def _flags(paths: FeedbackStagingPaths) -> dict[str, bool]:
    return {
        "judgment_enabled": environment_flag(paths.judgment_environment, "JUDGMENT_ENABLED"),
        "judgment_shadow_enabled": environment_flag(
            paths.judgment_environment, "JUDGMENT_SHADOW_ENABLED"
        ),
        "feedback_audit_enabled": environment_flag(
            paths.feedback_environment, "FEEDBACK_AUDIT_ENABLED"
        ),
    }


def status(paths: FeedbackStagingPaths, runner: Runner = subprocess.run) -> dict[str, Any]:
    return {
        "schema_version": "feedback-user-staging-manager-v0.1",
        **_flags(paths),
        "database_present": paths.database.is_file(),
        "judgment_model_service": service_state(JUDGMENT_SERVICE, runner),
        "feedback_model_service": service_state(FEEDBACK_SERVICE, runner),
        "api_service": service_state(API_SERVICE, runner),
        "worker_service": service_state(WORKER_SERVICE, runner),
        "contains_request_content": False,
    }


def _disable_all(paths: FeedbackStagingPaths) -> None:
    set_environment_flag(paths.feedback_environment, "FEEDBACK_AUDIT_ENABLED", False)
    set_environment_flag(paths.judgment_environment, "JUDGMENT_SHADOW_ENABLED", False)
    set_environment_flag(paths.judgment_environment, "JUDGMENT_ENABLED", False)


def stop(paths: FeedbackStagingPaths, runner: Runner = subprocess.run) -> dict[str, Any]:
    errors: list[str] = []
    for service in (WORKER_SERVICE, API_SERVICE, FEEDBACK_SERVICE, JUDGMENT_SERVICE):
        try:
            _run(runner, "stop", service)
        except Exception:
            errors.append(f"failed_to_stop:{service}")
    _disable_all(paths)
    result = status(paths, runner)
    result["stop_errors"] = errors
    if errors:
        raise RuntimeError(",".join(errors))
    return result


def start(
    paths: FeedbackStagingPaths,
    *,
    timeout: float = 600.0,
    runner: Runner = subprocess.run,
    opener: Opener = urllib.request.urlopen,
) -> dict[str, Any]:
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    if not paths.database.is_file():
        raise FileNotFoundError(f"staging database not found: {paths.database}")
    if any(_flags(paths).values()):
        raise RuntimeError("all judgment and feedback feature flags must be false")
    services = (JUDGMENT_SERVICE, FEEDBACK_SERVICE, API_SERVICE, WORKER_SERVICE)
    if any(service_state(service, runner) == "active" for service in services):
        raise RuntimeError("dual-model staging services must be inactive before managed start")
    try:
        _run(runner, "daemon-reload")
        _run(runner, "start", JUDGMENT_SERVICE)
        _wait_until(
            lambda: _model_ready(
                JUDGMENT_HEALTH, JUDGMENT_MODELS, JUDGMENT_ALIAS, opener
            ),
            timeout,
        )
        _run(runner, "start", FEEDBACK_SERVICE)
        _wait_until(
            lambda: _model_ready(
                FEEDBACK_HEALTH, FEEDBACK_MODELS, FEEDBACK_ALIAS, opener
            ),
            timeout,
        )
        _run(runner, "start", API_SERVICE)
        _wait_until(lambda: api_ready(opener), min(timeout, 60.0))
        result = status(paths, runner)
        result["preflight_passed"] = True
        result["worker_started"] = False
        return result
    except BaseException:
        for service in (WORKER_SERVICE, API_SERVICE, FEEDBACK_SERVICE, JUDGMENT_SERVICE):
            _run(runner, "stop", service, check=False)
        _disable_all(paths)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("start", "status", "stop"))
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args()
    paths = default_paths()
    if args.command == "start":
        result = start(paths, timeout=args.timeout)
    elif args.command == "stop":
        result = stop(paths)
    else:
        result = status(paths)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
