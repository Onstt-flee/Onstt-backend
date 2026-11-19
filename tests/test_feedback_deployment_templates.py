import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deployment/feedback-staging"
ADAPTER_SHA = "c2f5901f97474337617f8e81fa61257f5e5d556f8b61a19ab57cb3e5e91e6180"


class FeedbackDeploymentTemplateTests(unittest.TestCase):
    def test_environment_is_disabled_and_pins_v08(self):
        content = (DEPLOY / "feedback-staging.env.example").read_text()
        self.assertIn("FEEDBACK_AUDIT_ENABLED=false", content)
        self.assertIn("FEEDBACK_MODEL=feedback-qwen3-8b-v08-stage2-recovery-style", content)
        self.assertIn("FEEDBACK_ADAPTER=feedback-verifier-v0.8-stage2-recovery-style", content)
        self.assertIn(f"FEEDBACK_MODEL_SHA256={ADAPTER_SHA}", content)
        self.assertIn("FEEDBACK_CONTRACT_VERSION=feedback-two-stage-v0.1", content)
        self.assertIn("FEEDBACK_MAX_CONCURRENCY=1", content)

    def test_vllm_is_loopback_single_concurrency_and_pins_v08(self):
        content = (DEPLOY / "feedback-vllm.service").read_text()
        self.assertIn("VLLM_USE_FLASHINFER_SAMPLER=0", content)
        self.assertIn("--host 127.0.0.1", content)
        self.assertIn("--port 1235", content)
        self.assertIn("--max-num-seqs 1", content)
        self.assertIn("--reasoning-parser qwen3", content)
        self.assertIn("feedback-qwen3-8b-v08-stage2-recovery-style=", content)
        self.assertIn("/feedback-verifier-v0.8-stage2-recovery-style", content)
        self.assertNotIn("feedback-qwen3-8b-v01", content)

    def test_readme_limits_candidate_to_gpu_shadow(self):
        content = " ".join((DEPLOY / "README.md").read_text().split())
        self.assertIn("GPU-judgment shadow", content)
        self.assertIn("no learner exposure", content)
        self.assertIn("Pi intake is deferred", content)

    def test_user_units_are_loopback_private_and_cannot_be_enabled(self):
        units = {
            path.name: path.read_text()
            for path in (DEPLOY / "user").glob("*.service")
        }
        self.assertEqual(
            {
                "feedback-vllm.service",
                "feedback-worker.service",
                "judgment-vllm-dual.service",
                "stt-api-feedback-staging.service",
            },
            set(units),
        )
        for content in units.values():
            self.assertNotIn("\n[Install]\n", content)
            self.assertNotIn("User=", content)
            self.assertNotIn("/etc/stt-api", content)

        judgment = units["judgment-vllm-dual.service"]
        feedback = units["feedback-vllm.service"]
        api = units["stt-api-feedback-staging.service"]
        worker = units["feedback-worker.service"]
        self.assertIn("--gpu-memory-utilization 0.30", judgment)
        self.assertIn("--gpu-memory-utilization 0.50", feedback)
        for content in (judgment, feedback):
            self.assertIn("--host 127.0.0.1", content)
            self.assertIn("--no-enable-log-requests", content)
            self.assertIn("--disable-uvicorn-access-log", content)
            self.assertIn("--kv-cache-memory-bytes 2147483648", content)
            self.assertIn("--max-num-seqs 1", content)
        self.assertIn("--no-access-log", api)
        self.assertIn("--allow-disabled", api)
        for content in (api, worker):
            self.assertIn("feedback-staging.env", content)
        self.assertIn(
            "%h/stt_api/scripts/validate_feedback_model_policy.py", worker
        )

    def test_user_installer_preserves_private_state_and_never_starts(self):
        content = (ROOT / "scripts/install_feedback_user_services.sh").read_text()
        self.assertIn("preserved existing feedback environment", content)
        self.assertIn("install -m 0600", content)
        self.assertIn("systemctl --user daemon-reload", content)
        self.assertIn("systemd-analyze --user verify", content)
        self.assertNotIn("systemctl --user start", content)
        self.assertNotIn("systemctl --user enable", content)
        self.assertNotIn("cp ", content)

    def test_dual_model_lifecycle_is_documented_as_disabled_by_default(self):
        readme = (DEPLOY / "README.md").read_text()
        self.assertIn("manage_feedback_user_staging.py start", readme)
        self.assertIn("never starts the worker", readme)
        self.assertIn("never enables a feature flag", readme)
        manager = (ROOT / "scripts/manage_feedback_user_staging.py").read_text()
        self.assertIn("if any(_flags(paths).values())", manager)
        self.assertNotIn('FEEDBACK_AUDIT_ENABLED", True', manager)


if __name__ == "__main__":
    unittest.main()
