#!/usr/bin/env bash
set -euo pipefail

repo_root="${HOME}/stt_api"
env_file="${HOME}/.config/stt-api/judgment-pi5.env"
output_dir="${1:-${HOME}/pi5-evaluation/feedback-pairs-v01}"

if [[ ! -f "$env_file" ]]; then
  echo "Missing Pi environment: $env_file" >&2
  exit 2
fi
mode="$(stat --format='%a' "$env_file")"
if [[ "${mode: -2}" != "00" ]]; then
  echo "Pi environment must not be group/world accessible: mode=$mode" >&2
  exit 2
fi

set -a
# shellcheck disable=SC1090
source "$env_file"
set +a

expected_model_sha="c393c664d0749b8b0e797895a284d7260bb1e813b7aeb318e04b08ae0c3f5f2f"
expected_adapter_sha="e513c35c51b02f19ece2890337dde242e019fed1b8ccff8a9b5d1a027b4749d2"
[[ "${EDGE_QUANTIZATION:-}" == "Q5_K_M" ]] || { echo "Q5_K_M is required" >&2; exit 2; }
[[ "${EDGE_MODEL_SHA256:-}" == "$expected_model_sha" ]] || { echo "Q5 model SHA-256 mismatch" >&2; exit 2; }
[[ "${EDGE_ADAPTER_SHA256:-}" == "$expected_adapter_sha" ]] || { echo "GGUF LoRA SHA-256 mismatch" >&2; exit 2; }
[[ "${JUDGMENT_MODEL:-}" == "judgment-v02d" ]] || { echo "judgment-v02d alias is required" >&2; exit 2; }

llama_server="${LLAMA_SERVER_BIN:-${HOME}/.local/bin/llama-server}"
llama_server="${llama_server//\%h/${HOME}}"
manifest="${PI_MODEL_DIR}/model-manifest.q5-candidate.json"

cd "$repo_root"
venv/bin/python -B -m scripts.check_pi5_deployment \
  --manifest "$manifest" --model-dir "$PI_MODEL_DIR" \
  --llama-server "$llama_server" --allow-candidate-q5 \
  --live-endpoint http://127.0.0.1:1234

mkdir -p "$output_dir"
deployment/judgment-pi5/run-benchmark-50.sh "$output_dir"

raw="$output_dir/pi5-q5-v02d-benchmark50.jsonl"
summary="$output_dir/pi5-q5-v02d-benchmark50.summary.json"
[[ -s "$raw" && -s "$summary" ]] || { echo "Pi benchmark outputs are missing" >&2; exit 1; }
echo "Pi runtime-pair inputs are ready (keep the JSONL private):"
sha256sum "$raw" "$summary"
