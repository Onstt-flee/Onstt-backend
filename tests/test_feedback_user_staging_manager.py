"""Tests for the fail-closed dual-model user staging manager."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.manage_feedback_user_staging import (
    API_HEALTH,
    API_OPENAPI,
    API_SERVICE,
    FEEDBACK_HEALTH,
    FEEDBACK_MODELS,
    FEEDBACK_SERVICE,
    JUDGMENT_HEALTH,
    JUDGMENT_MODELS,
    JUDGMENT_SERVICE,
    WORKER_SERVICE,
    FeedbackStagingPaths,
    start,
    stop,
)
from scripts.manage_judgment_user_staging import environment_flag, set_environment_flag


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


class _Harness:
    def __init__(self):
        self.active = set()
        self.calls = []

    def run(self, command, check, capture_output, text):
        del check, capture_output, text
        self.calls.append(command)
        action = command[2]
        service = command[3] if len(command) > 3 else None
        if action == "is-active":
            state = "active" if service in self.active else "inactive"
            return subprocess.CompletedProcess(command, 0 if state == "active" else 3, state + "\n", "")
        if action == "start":
            self.active.add(service)
        elif action == "stop":
            self.active.discard(service)
        return subprocess.CompletedProcess(command, 0, "", "")

    def open(self, url, timeout):
        del timeout
        url = getattr(url, "full_url", url)
        if url in {JUDGMENT_HEALTH, FEEDBACK_HEALTH}:
            return _Response(None)
        if url == JUDGMENT_MODELS:
            return _Response({"data": [{"id": "judgment-v02d"}]})
        if url == FEEDBACK_MODELS:
            return _Response({"data": [{"id": "feedback-qwen3-8b-v08-stage2-recovery-style"}]})
        if url == API_HEALTH:
            return _Response({"status": "ok"})
        if url == API_OPENAPI:
            return _Response({"paths": {
                "/health/feedback": {}, "/ready/feedback": {},
                "/admin/feedback/audits": {}, "/admin/feedback/issues": {},
                "/admin/feedback/candidates": {},
                "/admin/feedback/training-readiness": {},
            }})
        raise AssertionError(url)


class FeedbackUserStagingManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.judgment = root / "judgment.env"
        self.feedback = root / "feedback.env"
        self.judgment.write_text(
            "JUDGMENT_ENABLED=false\nJUDGMENT_SHADOW_ENABLED=false\n"
        )
        self.feedback.write_text("FEEDBACK_AUDIT_ENABLED=false\n")
        self.judgment.chmod(0o600)
        self.feedback.chmod(0o600)
        self.database = root / "staging.db"
        self.database.write_bytes(b"placeholder")
        self.paths = FeedbackStagingPaths(self.judgment, self.feedback, self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_start_orders_models_then_api_and_never_worker(self):
        harness = _Harness()
        result = start(self.paths, timeout=1, runner=harness.run, opener=harness.open)
        starts = [call[-1] for call in harness.calls if call[2] == "start"]
        self.assertEqual(starts, [JUDGMENT_SERVICE, FEEDBACK_SERVICE, API_SERVICE])
        self.assertNotIn(WORKER_SERVICE, harness.active)
        self.assertTrue(result["preflight_passed"])
        self.assertFalse(result["worker_started"])
        self.assertFalse(result["judgment_enabled"])
        self.assertFalse(result["feedback_audit_enabled"])

    def test_start_rejects_any_enabled_feature_flag(self):
        harness = _Harness()
        set_environment_flag(self.feedback, "FEEDBACK_AUDIT_ENABLED", True)
        with self.assertRaises(RuntimeError):
            start(self.paths, timeout=1, runner=harness.run, opener=harness.open)
        self.assertEqual(harness.active, set())

    def test_failure_rolls_back_every_service_and_disables_flags(self):
        harness = _Harness()

        def unavailable(url, timeout):
            del url, timeout
            raise OSError("unavailable")

        with self.assertRaises(TimeoutError):
            start(self.paths, timeout=0.01, runner=harness.run, opener=unavailable)
        self.assertEqual(harness.active, set())
        self.assertFalse(environment_flag(self.judgment, "JUDGMENT_ENABLED"))
        self.assertFalse(environment_flag(self.feedback, "FEEDBACK_AUDIT_ENABLED"))

    def test_stop_uses_reverse_order_and_disables_all_flags(self):
        harness = _Harness()
        harness.active.update({JUDGMENT_SERVICE, FEEDBACK_SERVICE, API_SERVICE, WORKER_SERVICE})
        set_environment_flag(self.judgment, "JUDGMENT_ENABLED", True)
        set_environment_flag(self.judgment, "JUDGMENT_SHADOW_ENABLED", True)
        set_environment_flag(self.feedback, "FEEDBACK_AUDIT_ENABLED", True)
        result = stop(self.paths, runner=harness.run)
        stops = [call[-1] for call in harness.calls if call[2] == "stop"]
        self.assertEqual(
            stops, [WORKER_SERVICE, API_SERVICE, FEEDBACK_SERVICE, JUDGMENT_SERVICE]
        )
        self.assertEqual(harness.active, set())
        self.assertFalse(result["judgment_enabled"])
        self.assertFalse(result["judgment_shadow_enabled"])
        self.assertFalse(result["feedback_audit_enabled"])

    def test_direct_script_execution_resolves_project_modules(self):
        result = subprocess.run(
            [
                sys.executable,
                str(
                    Path(__file__).resolve().parents[1]
                    / "scripts/manage_feedback_user_staging.py"
                ),
                "--help",
            ],
            check=False, capture_output=True, text=True, cwd="/tmp",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("{start,status,stop}", result.stdout)


if __name__ == "__main__":
    unittest.main()
