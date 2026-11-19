import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.bind_feedback_retraining_candidate import bind_candidate
from tests.test_feedback_retraining_trainer import write_plan
from training.judgment.train_feedback_retraining_plan import validate_plan

ROOT=Path(__file__).resolve().parents[1]

def sha(path:Path)->str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def write_adapter(plan:Path,adapter:Path,*,smoke:bool=False)->None:
    _,validation=validate_plan(plan)
    adapter.mkdir()
    (adapter/"adapter_model.safetensors").write_bytes(b"synthetic-adapter")
    (adapter/"adapter_config.json").write_text("{}\n",encoding="utf-8")
    run={"input_validation":validation}
    run_path=adapter/"run_manifest.json"
    run_path.write_text(json.dumps(run),encoding="utf-8")
    receipt={"schema_version":"feedback-judgment-retraining-receipt-v0.1",
      "plan_sha256":sha(plan),"run_manifest_sha256":sha(run_path),"smoke":smoke,
      "automatic_deployment_allowed":False,"holdout_inference_performed":False}
    (adapter/"feedback_retraining_receipt.json").write_text(json.dumps(receipt),encoding="utf-8")

class FeedbackCandidateBindingTests(unittest.TestCase):
    def test_candidate_is_bound_without_inference_or_source_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary); plan,adapter=write_plan(directory)
            write_adapter(plan,adapter); output=directory/"bound.json"
            source_protocol=ROOT/"evaluation/judgment/holdout_v0.6.protocol.json"
            before=sha(source_protocol)
            result=bind_candidate(plan,adapter,output,alias="judgment-feedback-v01")
            self.assertEqual(result["model_inference_count"],0)
            self.assertFalse(result["automatic_inference_allowed"])
            bound=json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(bound["status"],"candidate_bound_before_inference")
            self.assertFalse(bound["execution_state"]["holdout_consumed"])
            self.assertEqual(sha(source_protocol),before)

    def test_smoke_adapter_is_rejected_without_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary); plan,adapter=write_plan(directory)
            write_adapter(plan,adapter,smoke=True); output=directory/"bound.json"
            with self.assertRaisesRegex(ValueError,"smoke adapter"):
                bind_candidate(plan,adapter,output,alias="candidate")
            self.assertFalse(output.exists())

    def test_receipt_plan_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary); plan,adapter=write_plan(directory)
            write_adapter(plan,adapter); receipt=adapter/"feedback_retraining_receipt.json"
            data=json.loads(receipt.read_text(encoding="utf-8")); data["plan_sha256"]="0"*64
            receipt.write_text(json.dumps(data),encoding="utf-8"); output=directory/"bound.json"
            with self.assertRaisesRegex(ValueError,"does not match the plan"):
                bind_candidate(plan,adapter,output,alias="candidate")
            self.assertFalse(output.exists())

    def test_direct_script_help_resolves_project_modules(self):
        script=ROOT/"scripts/bind_feedback_retraining_candidate.py"
        with tempfile.TemporaryDirectory() as directory:
            completed=subprocess.run([sys.executable,str(script),"--help"],cwd=directory,
                capture_output=True,text=True,check=False)
        self.assertEqual(completed.returncode,0,completed.stderr)
        self.assertIn("--alias",completed.stdout)

if __name__=="__main__": unittest.main()
