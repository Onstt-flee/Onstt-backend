import os
import tempfile
import unittest
from pathlib import Path

from scripts.manage_feedback_user_staging import FeedbackStagingPaths
from scripts.run_feedback_bounded_shadow import (
    process_scoped_feedback,
    read_private_environment,
    run,
)


class FeedbackBoundedShadowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.judgment = root / "judgment.env"
        self.feedback = root / "feedback.env"
        self.source = root / "source.db"
        self.private = root / "private.db"
        self.judgment.write_text(
            "JUDGMENT_ENABLED=false\nJUDGMENT_SHADOW_ENABLED=false\n"
        )
        self.feedback.write_text(
            "FEEDBACK_AUDIT_ENABLED=false\n"
            "FEEDBACK_ENDPOINT=http://127.0.0.1:1235/v1/chat/completions\n"
            "FEEDBACK_MODEL=model\nFEEDBACK_ADAPTER=adapter\n"
            f"FEEDBACK_MODEL_SHA256={'a' * 64}\n"
            "FEEDBACK_CONTRACT_VERSION=feedback-two-stage-v0.1\n"
            f"FEEDBACK_ADMIN_TOKEN={'x' * 32}\n"
        )
        self.judgment.chmod(0o600)
        self.feedback.chmod(0o600)
        self.source.write_bytes(b"immutable")
        self.paths = FeedbackStagingPaths(
            self.judgment, self.feedback, self.source
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_process_scope_enables_only_current_process_and_restores(self):
        values = read_private_environment(self.feedback)
        before = os.environ.get("FEEDBACK_AUDIT_ENABLED")
        with process_scoped_feedback(values):
            self.assertEqual(os.environ["FEEDBACK_AUDIT_ENABLED"], "true")
        self.assertEqual(os.environ.get("FEEDBACK_AUDIT_ENABLED"), before)
        self.assertIn("FEEDBACK_AUDIT_ENABLED=false", self.feedback.read_text())

    def test_run_is_fixed_bounded_read_only_and_always_stops(self):
        calls = []

        def start(paths, timeout):
            self.assertIs(paths, self.paths)
            self.assertEqual(timeout, 3)
            calls.append("start")
            return {
                "preflight_passed": True, "worker_started": False,
                "judgment_enabled": False, "judgment_shadow_enabled": False,
                "feedback_audit_enabled": False,
            }

        def shadow(database):
            calls.append("shadow")
            database.write_bytes(b"private")
            return {
                "passed": True, "case_count": 2, "audit_count": 2,
                "verdict_counts": {"disagree": 1, "unreviewable": 1},
            }

        def stop(paths):
            self.assertIs(paths, self.paths)
            calls.append("stop")
            return {
                "judgment_model_service": "inactive",
                "feedback_model_service": "inactive",
                "api_service": "inactive", "worker_service": "inactive",
            }

        result = run(
            self.paths, self.private, timeout=3,
            start_runner=start, stop_runner=stop, shadow_runner=shadow,
        )
        self.assertEqual(calls, ["start", "shadow", "stop"])
        self.assertTrue(result["passed"])
        self.assertTrue(result["staging_database_unchanged"])
        self.assertFalse(result["worker_started"])
        self.assertFalse(result["contains_request_content"])

    def test_shadow_failure_still_stops(self):
        calls = []

        def start(paths, timeout):
            del paths, timeout
            calls.append("start")
            return {"preflight_passed": True}

        def shadow(database):
            del database
            calls.append("shadow")
            raise ValueError("expected failure")

        def stop(paths):
            del paths
            calls.append("stop")
            return {}

        with self.assertRaisesRegex(ValueError, "expected failure"):
            run(
                self.paths, self.private, start_runner=start,
                stop_runner=stop, shadow_runner=shadow,
            )
        self.assertEqual(calls, ["start", "shadow", "stop"])


if __name__ == "__main__":
    unittest.main()
