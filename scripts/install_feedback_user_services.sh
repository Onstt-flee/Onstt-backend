#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
SOURCE_DIR="$REPO_DIR/deployment/feedback-staging"
CONFIG_ROOT=${XDG_CONFIG_HOME:-"$HOME/.config"}
STATE_ROOT=${XDG_STATE_HOME:-"$HOME/.local/state"}
UNIT_DIR="$CONFIG_ROOT/systemd/user"
PRIVATE_CONFIG_DIR="$CONFIG_ROOT/stt-api"
FEEDBACK_ENV="$PRIVATE_CONFIG_DIR/feedback-staging.env"
JUDGMENT_ENV="$PRIVATE_CONFIG_DIR/judgment-staging.env"
DATABASE_FILE="$STATE_ROOT/stt-api-judgment-staging/stt_data.db"

if [[ ! -f "$JUDGMENT_ENV" || ! -f "$DATABASE_FILE" ]]; then
    echo "install judgment user staging first: ./scripts/install_judgment_user_services.sh" >&2
    exit 1
fi

install -d -m 0750 "$UNIT_DIR" "$PRIVATE_CONFIG_DIR"
for unit in \
    judgment-vllm-dual.service \
    feedback-vllm.service \
    stt-api-feedback-staging.service \
    feedback-worker.service
do
    install -m 0644 "$SOURCE_DIR/user/$unit" "$UNIT_DIR/$unit"
done

if [[ ! -e "$FEEDBACK_ENV" ]]; then
    install -m 0600 "$SOURCE_DIR/feedback-staging.env.example" "$FEEDBACK_ENV"
    echo "created disabled feedback environment: $FEEDBACK_ENV"
else
    echo "preserved existing feedback environment: $FEEDBACK_ENV"
fi

"$REPO_DIR/venv/bin/python" -B "$REPO_DIR/scripts/validate_feedback_model_policy.py"
systemctl --user daemon-reload
systemd-analyze --user verify \
    "$UNIT_DIR/judgment-vllm-dual.service" \
    "$UNIT_DIR/feedback-vllm.service" \
    "$UNIT_DIR/stt-api-feedback-staging.service" \
    "$UNIT_DIR/feedback-worker.service"

echo "installed without starting or enabling dual-model services"
echo "replace feedback secrets/hash placeholders and keep both feature flags false"
