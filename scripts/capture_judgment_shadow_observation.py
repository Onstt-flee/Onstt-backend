"""Capture a content-free operational observation of judgment shadow metrics."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


SCHEMA_VERSION = "judgment-shadow-observation-v0.1"
DEFAULT_API_BASE = "http://127.0.0.1:8001"
COUNTERS = (
    "scheduled_total", "enqueued_total", "model_invocation_total",
    "success_total", "failure_total", "dropped_total", "expired_total",
    "shutdown_dropped_total", "sampled_out_total", "retry_used_total",
    "retry_recovered_total",
)
DIRECT_COUNTERS = (
    "request_total", "model_invocation_total", "success_total",
    "failure_total", "retry_used_total", "retry_recovered_total",
)
Opener = Callable[..., Any]


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _read_json(url: str, timeout: float, opener: Opener) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(url, method="GET")
    try:
        with opener(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200))
            body = response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        body = exc.read()
    payload = json.loads(body.decode("utf-8")) if body else None
    if not isinstance(payload, dict):
        raise RuntimeError(f"Expected JSON object from {url}")
    return status, payload


def _counter_delta(
    before: dict[str, Any], after: dict[str, Any], keys: tuple[str, ...]
) -> dict[str, int]:
    return {key: int(after.get(key, 0)) - int(before.get(key, 0)) for key in keys}


def _mapping_delta(
    before: dict[str, Any], after: dict[str, Any], key: str
) -> dict[str, int]:
    old = before.get(key, {})
    new = after.get(key, {})
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise ValueError(f"{key} must be an object")
    result = {
        item: int(new.get(item, 0)) - int(old.get(item, 0))
        for item in sorted(set(old) | set(new))
    }
    return {item: count for item, count in result.items() if count}


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _finite_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        converted = float(value)
        if math.isfinite(converted) and converted >= 0:
            return converted
    return None


def build_report(
    health_samples: list[dict[str, Any]],
    readiness_samples: list[tuple[int, dict[str, Any]]],
    *,
    minimum_completed: int = 100,
    minimum_contract_success_rate: float = 0.99,
    maximum_retry_rate: float = 0.05,
    maximum_p95_latency_ms: float = 2500.0,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build a privacy-safe report from same-process health snapshots."""
    if len(health_samples) < 2 or len(readiness_samples) != len(health_samples):
        raise ValueError("At least two paired health/readiness samples are required")
    if minimum_completed <= 0:
        raise ValueError("minimum_completed must be positive")
    if not 0 <= minimum_contract_success_rate <= 1 or not 0 <= maximum_retry_rate <= 1:
        raise ValueError("rate thresholds must be between zero and one")
    if maximum_p95_latency_ms <= 0:
        raise ValueError("maximum_p95_latency_ms must be positive")

    before, after = health_samples[0], health_samples[-1]
    before_shadow = before.get("shadow")
    after_shadow = after.get("shadow")
    if not isinstance(before_shadow, dict) or not isinstance(after_shadow, dict):
        raise ValueError("health snapshots must contain shadow objects")

    process_ids = {sample.get("process_started_at") for sample in health_samples}
    process_ids.discard(None)
    same_process = len(process_ids) == 1 and all(
        sample.get("schema_version") == "judgment-monitor-v0.2"
        and isinstance(sample.get("shadow"), dict)
        and sample["shadow"].get("schema_version") == "judgment-shadow-monitor-v0.3"
        for sample in health_samples
    )
    counters_monotonic = all(
        all(
            int(current["shadow"].get(key, 0))
            >= int(previous["shadow"].get(key, 0))
            for key in COUNTERS
        )
        for previous, current in zip(health_samples, health_samples[1:])
    )
    readiness_ok = all(
        status == 200
        and sample.get("schema_version") == "judgment-readiness-v0.1"
        and sample.get("ready") is True
        and sample.get("contains_request_content") is False
        for status, sample in readiness_samples
    )

    shadow_delta = _counter_delta(before_shadow, after_shadow, COUNTERS)
    shadow_delta["decision_counts"] = _mapping_delta(
        before_shadow, after_shadow, "decision_counts"
    )
    shadow_delta["failure_categories"] = _mapping_delta(
        before_shadow, after_shadow, "failure_categories"
    )
    direct_delta = _counter_delta(before, after, DIRECT_COUNTERS)
    direct_delta["decision_counts"] = _mapping_delta(before, after, "decision_counts")
    direct_delta["failure_categories"] = _mapping_delta(
        before, after, "failure_categories"
    )
    direct_delta["rejection_counts"] = _mapping_delta(
        before, after, "rejection_counts"
    )

    completed = shadow_delta["success_total"] + shadow_delta["failure_total"]
    contract_success_rate = _rate(shadow_delta["success_total"], completed)
    retry_rate = _rate(shadow_delta["retry_used_total"], completed)
    latency = after_shadow.get("latency_ms", {})
    p95 = _finite_number(latency.get("p95") if isinstance(latency, dict) else None)
    drained = (
        int(after_shadow.get("queue_depth", -1)) == 0
        and after_shadow.get("worker_active") is False
    )
    terminal = (
        shadow_delta["success_total"]
        + shadow_delta["failure_total"]
        + shadow_delta["sampled_out_total"]
    )
    accounting_balanced = terminal == shadow_delta["scheduled_total"]

    checks = {
        "same_process": same_process,
        "counters_monotonic": counters_monotonic,
        "readiness_all_samples": readiness_ok,
        "shadow_enabled_at_end": after_shadow.get("enabled") is True,
        "shadow_configuration_valid": after_shadow.get("configuration_valid") is True,
        "content_free_monitor_contract": (
            after.get("contains_request_content") is False
            and after_shadow.get("contains_request_content") is False
            and after_shadow.get("persists_results") is False
            and after_shadow.get("affects_analyze_response") is False
        ),
        "minimum_completed": completed >= minimum_completed,
        "contract_success_rate": (
            contract_success_rate is not None
            and contract_success_rate >= minimum_contract_success_rate
        ),
        "retry_rate": retry_rate is not None and retry_rate <= maximum_retry_rate,
        "p95_latency": p95 is not None and p95 <= maximum_p95_latency_ms,
        "no_dropped_items": shadow_delta["dropped_total"] == 0,
        "queue_drained": drained,
        "terminal_accounting_balanced": accounting_balanced,
    }
    sanitized_samples = [
        {
            "snapshot_at": sample.get("snapshot_at"),
            "uptime_seconds": sample.get("uptime_seconds"),
            "health_sha256": _sha256(sample),
            "readiness_http_status": readiness_samples[index][0],
            "readiness_reason": readiness_samples[index][1].get("reason"),
            "readiness_sha256": _sha256(readiness_samples[index][1]),
        }
        for index, sample in enumerate(health_samples)
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
        "scope": "v0.2-d_non_learner_operational_shadow",
        "status": "passed" if all(checks.values()) else "failed",
        "sample_count": len(health_samples),
        "samples": sanitized_samples,
        "direct_judgment_delta": direct_delta,
        "analyze_shadow_delta": shadow_delta,
        "metrics": {
            "completed": completed,
            "contract_success_rate": contract_success_rate,
            "retry_rate": retry_rate,
            "latency_ms": {
                "scope": "process_cumulative_at_final_sample",
                "sample_count": latency.get("sample_count") if isinstance(latency, dict) else None,
                "p50": latency.get("p50") if isinstance(latency, dict) else None,
                "p95": p95,
                "max": latency.get("max") if isinstance(latency, dict) else None,
            },
        },
        "acceptance": {
            "thresholds": {
                "minimum_completed": minimum_completed,
                "minimum_contract_success_rate": minimum_contract_success_rate,
                "maximum_retry_rate": maximum_retry_rate,
                "maximum_p95_latency_ms": maximum_p95_latency_ms,
                "maximum_dropped_items": 0,
            },
            "checks": checks,
            "passed": all(checks.values()),
        },
        "privacy": {
            "contains_request_or_response_content": False,
            "contains_user_or_utterance_ids": False,
            "contains_raw_model_output": False,
        },
        "interpretation": {
            "quality_metrics_available": False,
            "learner_exposure_approved": False,
            "pronunciation_or_stt_quality_assessed": False,
            "note": "Operational contract evidence only; no gold labels or audio are used.",
        },
    }


def capture(
    *, api_base: str, duration_seconds: float, poll_seconds: float,
    timeout: float, opener: Opener = urllib.request.urlopen,
    sleeper: Callable[[float], None] = time.sleep, **report_options: Any,
) -> dict[str, Any]:
    if duration_seconds <= 0 or poll_seconds <= 0 or timeout <= 0:
        raise ValueError("duration_seconds, poll_seconds, and timeout must be positive")
    health_samples: list[dict[str, Any]] = []
    readiness_samples: list[tuple[int, dict[str, Any]]] = []
    deadline = time.monotonic() + duration_seconds
    while True:
        _, health = _read_json(
            f"{api_base.rstrip('/')}/health/judgment", timeout, opener
        )
        ready = _read_json(
            f"{api_base.rstrip('/')}/ready/judgment", timeout, opener
        )
        health_samples.append(health)
        readiness_samples.append(ready)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sleeper(min(poll_seconds, remaining))
    if len(health_samples) == 1:
        sleeper(min(poll_seconds, duration_seconds))
        _, health = _read_json(
            f"{api_base.rstrip('/')}/health/judgment", timeout, opener
        )
        health_samples.append(health)
        readiness_samples.append(_read_json(
            f"{api_base.rstrip('/')}/ready/judgment", timeout, opener
        ))
    return build_report(health_samples, readiness_samples, **report_options)


def _atomic_write(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--duration-seconds", type=float, default=300.0)
    parser.add_argument("--poll-seconds", type=float, default=30.0)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--minimum-completed", type=int, default=100)
    parser.add_argument("--minimum-contract-success-rate", type=float, default=0.99)
    parser.add_argument("--maximum-retry-rate", type=float, default=0.05)
    parser.add_argument("--maximum-p95-latency-ms", type=float, default=2500.0)
    parser.add_argument(
        "--output", type=Path,
        default=Path("evaluation/judgment/shadow_observation.result.json"),
    )
    args = parser.parse_args()
    report = capture(
        api_base=args.api_base,
        duration_seconds=args.duration_seconds,
        poll_seconds=args.poll_seconds,
        timeout=args.timeout,
        minimum_completed=args.minimum_completed,
        minimum_contract_success_rate=args.minimum_contract_success_rate,
        maximum_retry_rate=args.maximum_retry_rate,
        maximum_p95_latency_ms=args.maximum_p95_latency_ms,
    )
    _atomic_write(args.output, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["acceptance"]["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
