#!/usr/bin/env bash
set -euo pipefail

pi_run="${1:?usage: finalize-runtime-pairs.sh PI_RUN PI_SUMMARY}"
pi_summary="${2:?usage: finalize-runtime-pairs.sh PI_RUN PI_SUMMARY}"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
gpu_run="$repo_root/evaluation/feedback/intake/gpu-v02d-pi50.jsonl"
gpu_manifest="${gpu_run}.manifest.json"
output="$repo_root/evaluation/feedback/runtime-pairs-v0.1.summary.json"

cd "$repo_root"
venv/bin/python -B -m scripts.prepare_feedback_runtime_pairs \
  --gpu-run "$gpu_run" --gpu-run-manifest "$gpu_manifest" \
  --pi-run "$pi_run" --pi-benchmark-summary "$pi_summary" \
  --gpu-model-sha256 86cf6cbe487216982ba0cc0adafa649925d1f2e61d86b2fc63cfe34f99f91013 \
  --gpu-adapter-sha256 2e758256afe68c3005b595f9f664b5f76734606b923dbb2c7bc858e81e9e55c6 \
  --pi-model-sha256 c393c664d0749b8b0e797895a284d7260bb1e813b7aeb318e04b08ae0c3f5f2f \
  --pi-adapter-sha256 e513c35c51b02f19ece2890337dde242e019fed1b8ccff8a9b5d1a027b4749d2 \
  --pi-quantization Q5_K_M --output "$output"

echo "Content-free comparison summary: $output"
