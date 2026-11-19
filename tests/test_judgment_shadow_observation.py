"""Tests for content-free judgment shadow observation reports."""

import json
import unittest
from pathlib import Path

from scripts.capture_judgment_shadow_observation import build_report


ROOT = Path(__file__).resolve().parents[1]
RECORDED_OBSERVATION = ROOT / "evaluation/judgment/shadow_observation_v0.1.result.json"
RECORDED_RATE = ROOT / "evaluation/judgment/shadow_rate_v0.1.result.json"


def health(
    *, scheduled=0, success=0, failure=0, sampled=0, retries=0,
    dropped=0, queue_depth=0, worker_active=False, p95=1000.0,
):
    return {
        "schema_version": "judgment-monitor-v0.2",
        "process_started_at": "2026-10-20T00:00:00+00:00",
        "snapshot_at": "2026-10-20T00:01:00+00:00",
        "uptime_seconds": 60,
        "request_total": 0,
        "model_invocation_total": 0,
        "success_total": 0,
        "failure_total": 0,
        "retry_used_total": 0,
        "retry_recovered_total": 0,
        "decision_counts": {},
        "failure_categories": {},
        "rejection_counts": {},
        "contains_request_content": False,
        "private_text": "이 값은 보고서에 포함되면 안 됩니다",
        "shadow": {
            "schema_version": "judgment-shadow-monitor-v0.3",
            "enabled": True,
            "configuration_valid": True,
            "accepting": True,
            "worker_running": True,
            "worker_active": worker_active,
            "queue_depth": queue_depth,
            "scheduled_total": scheduled,
            "enqueued_total": scheduled - sampled,
            "model_invocation_total": success + failure,
            "success_total": success,
            "failure_total": failure,
            "dropped_total": dropped,
            "expired_total": 0,
            "shutdown_dropped_total": 0,
            "sampled_out_total": sampled,
            "retry_used_total": retries,
            "retry_recovered_total": retries,
            "decision_counts": {"acceptable": success},
            "failure_categories": ({"contract_violation": failure} if failure else {}),
            "latency_ms": {
                "sample_count": success, "p50": 500.0,
                "p95": p95, "max": p95,
            },
            "persists_results": False,
            "affects_analyze_response": False,
            "contains_request_content": False,
        },
    }


def ready(value=True):
    return (200 if value else 503, {
        "schema_version": "judgment-readiness-v0.1",
        "ready": value,
        "reason": "ready" if value else "model_unavailable",
        "contains_request_content": False,
    })


class JudgmentShadowObservationTests(unittest.TestCase):
    def test_passes_content_free_operational_window(self):
        report = build_report(
            [health(), health(scheduled=105, success=99, failure=1, sampled=5, retries=2)],
            [ready(), ready()],
            generated_at="2026-10-20T00:02:00+00:00",
        )
        self.assertTrue(report["acceptance"]["passed"])
        self.assertEqual(report["metrics"]["completed"], 100)
        self.assertEqual(report["metrics"]["contract_success_rate"], 0.99)
        self.assertEqual(report["metrics"]["retry_rate"], 0.02)
        self.assertEqual(report["analyze_shadow_delta"]["sampled_out_total"], 5)
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("이 값은 보고서에 포함되면 안 됩니다", serialized)
        self.assertNotIn("private_text", serialized)
        self.assertFalse(report["privacy"]["contains_request_or_response_content"])
        self.assertFalse(report["interpretation"]["quality_metrics_available"])

    def test_fails_on_restart_readiness_latency_and_drop(self):
        first = health()
        second = health(scheduled=100, success=100, dropped=1, p95=3000.0)
        second["process_started_at"] = "2026-10-20T00:01:00+00:00"
        report = build_report([first, second], [ready(), ready(False)])
        checks = report["acceptance"]["checks"]
        self.assertFalse(report["acceptance"]["passed"])
        self.assertFalse(checks["same_process"])
        self.assertFalse(checks["readiness_all_samples"])
        self.assertFalse(checks["p95_latency"])
        self.assertFalse(checks["no_dropped_items"])

    def test_rejects_counter_regression_and_unbalanced_terminal_state(self):
        first = health(scheduled=10, success=10)
        second = health(scheduled=8, success=9, queue_depth=1, worker_active=True)
        report = build_report(
            [first, second], [ready(), ready()], minimum_completed=1
        )
        checks = report["acceptance"]["checks"]
        self.assertFalse(checks["counters_monotonic"])
        self.assertFalse(checks["queue_drained"])
        self.assertFalse(checks["terminal_accounting_balanced"])
        self.assertFalse(report["acceptance"]["passed"])

    def test_recorded_operational_result_is_content_free_and_passes(self):
        observation = json.loads(RECORDED_OBSERVATION.read_text())
        rate = json.loads(RECORDED_RATE.read_text())
        self.assertEqual(observation["status"], "passed")
        self.assertTrue(observation["acceptance"]["passed"])
        self.assertEqual(observation["metrics"]["completed"], 100)
        self.assertEqual(observation["metrics"]["contract_success_rate"], 1.0)
        self.assertEqual(observation["metrics"]["retry_rate"], 0.0)
        self.assertLessEqual(observation["metrics"]["latency_ms"]["p95"], 2500.0)
        self.assertFalse(
            observation["privacy"]["contains_request_or_response_content"]
        )
        self.assertFalse(observation["privacy"]["contains_user_or_utterance_ids"])
        self.assertFalse(observation["privacy"]["contains_raw_model_output"])
        self.assertFalse(observation["interpretation"]["quality_metrics_available"])
        self.assertTrue(rate["passed"])
        phase = rate["phases"][0]
        self.assertEqual(phase["response_success_count"], 100)
        self.assertEqual(phase["contract_valid_count"], 100)
        self.assertEqual(
            phase["database_delta"], {"analyses": 100, "judgment_results": 0}
        )
        self.assertFalse(rate["contains_request_or_response_content"])


if __name__ == "__main__":
    unittest.main()
