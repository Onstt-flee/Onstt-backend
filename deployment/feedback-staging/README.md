# GPU dual-model feedback staging

This profile keeps the judgment response synchronous and moves verification to
a persistent DB-backed worker. It is disabled by default and does not expose
feedback to learners or overwrite `judgment_results`.

The selected verifier is `feedback-verifier-v0.8-stage2-recovery-style`. It passed all predeclared thresholds on the single-use generated-validated holdout v0.10 and is authorized only for GPU-judgment shadow with no learner exposure. The worker uses `feedback-two-stage-v0.1`: Stage 1 always runs and Stage 2 runs only after a valid `disagree`. Pi intake is deferred.

The machine-readable freeze policy is `model-policy.json`. Run
`venv/bin/python scripts/validate_feedback_model_policy.py` from the repository
root before any staging start. The policy records that no feedback model is
approved for production, v0.4/v0.5 are rejected research artifacts, and the
particle-risk gate is offline research only.

## Resource envelope

- judgment Qwen3-4B + v0.2-D: port 1234, GPU reservation 0.30
- feedback Qwen3-8B + feedback-v0.8: port 1235, reservation 0.50
- total configured reservation: 0.80; feedback concurrency: one
- Qwen3-14B remains an offline upper-bound model only

Do not run the original `judgment-vllm.service` at 0.80 together with these
units. Stop it first, then use `judgment-vllm-dual.service` and
`feedback-vllm.service`. Service installation and activation require an
operator; repository changes never activate them.

## Safe activation order

1. Verify all model/adapter SHA-256 values and write a mode-0600 environment file.
2. Start both vLLM services and verify their aliases through `/v1/models`.
3. Run contract smoke tests while `FEEDBACK_AUDIT_ENABLED=false`.
4. Start `feedback-worker.service`, then enable audit enqueue only in staging. The worker entrypoint resolves the repository root explicitly so direct script execution from systemd does not depend on an inherited `PYTHONPATH`.
5. Check protected `/ready/feedback`, `/health/feedback`, audits, and issue groups.

The admin token must contain at least 32 characters. List APIs exclude source
text; the detail API is privileged and intended only for investigation.

The service config separates Qwen reasoning from OpenAI `content` with `--reasoning-parser qwen3`. The two-stage contract and this serving configuration passed the single-use holdout v0.10; that result authorizes shadow only and does not authorize learner exposure.

## Failure semantics

Audit transport/contract failures are retried after 1, 5, and 30 minutes, at
most three attempts. Failed audits remain visible to administrators. They do
not modify or fail the judgment response. Pi judgments enter the same queue
only after an idempotent GPU edge-sync transaction succeeds.

## Actual stored STT operational shadow

The completed 200-item operational run used
`scripts/build_feedback_actual_inputs.py` to create a private, content-bearing
snapshot from stored Japanese STT. It then used
`scripts/run_feedback_synthetic_shadow.py` with
`actual_stored_stt_operational_shadow_only` scope to run judgment and feedback
inside an isolated database.

The judgment path applies exactly one retry only for non-correction
text-preservation violations. The tracked result contains aggregates and hashes
only. This run is label-free operational evidence, not a language-quality
evaluation.

See
`training/feedback/FEEDBACK_V0.3_ACTUAL_STT_SHADOW_RESULT.md` for the fixed
result and limitations.

## Actual admin HTTP and Swagger smoke

Use the fixed actual-shadow SQLite only through a temporary copy. The verifier
starts loopback FastAPI processes, checks Swagger/OpenAPI, authentication,
content-free projections, retry rejection, model-unavailable readiness and the
disabled feature state, then terminates both processes.

```bash
venv/bin/python scripts/verify_feedback_admin_http.py \
  --database /home/cap-minsung/lora-adapter-bank/runs/feedback-v0.3/actual-shadow-v0.1.sqlite3 \
  --output evaluation/feedback/actual_shadow_v0.1.admin-http.result.json \
  --port 18001 \
  --overwrite
```

Ports 18001 and 18002 must be free. The script generates an ephemeral admin
token, never writes it to the result, and verifies that the source database and
temporary database copy remain byte-identical. It records only HTTP statuses,
counts, booleans and SHA-256 values.

A passing result is access-control and wiring evidence only. It does not approve
learner exposure, language quality, automatic retraining or production-default
activation.

## Persisted GPU judgment audit

`scripts/run_feedback_actual_shadow.py` is the supported handoff when 200
eligible GPU judgments already exist in the source database. It opens the source
SQLite database in read-only mode and copies exactly 200 eligible `gpu_bf16`,
`judgment-v02d`, `judgment-v0.2-D` records into a private isolated database.
The feedback model is run against the copy, never against the source DB.

Prerequisites:

- both source tables and judgment provenance are present;
- 200 eligible judgments exist after the explicit cursor;
- feedback vLLM alias `feedback-qwen3-8b-v08-stage2-recovery-style` is ready on loopback;
- the content-bearing isolated DB is outside the Git workspace;
- the tracked summary path does not already exist unless `--overwrite` is
  explicitly intended.

Example:

```bash
set -a
source /home/cap-minsung/.config/stt-api/feedback-staging.env
set +a

FEEDBACK_AUDIT_ENABLED=true venv/bin/python scripts/run_feedback_actual_shadow.py \
  --source-database /home/cap-minsung/stt_api/stt_data.db \
  --isolated-database /home/cap-minsung/lora-adapter-bank/runs/feedback-v0.3/actual-shadow-v0.1.sqlite3 \
  --summary evaluation/feedback/actual_shadow_v0.1.result.json \
  --after-judgment-id 0
```

Change the cursor only from a previously fixed run record. The script fails
closed when fewer than 200 eligible rows exist, when provenance is missing, or
when the source DB, selected judgment snapshot, isolated judgments, queue, or
audit uniqueness checks do not remain consistent.

The summary contains counts, aggregate latency and hashes only. The isolated DB
contains source text and must remain outside Git. Even a passing run is
label-free operational evidence and cannot be reported as grammar accuracy or
used to enable learner-visible warnings.

## No-sudo user-systemd installation

Install the isolated judgment staging profile first. It creates the private
judgment environment and the isolated SQLite database required by the dual-model
profile:

```bash
./scripts/install_judgment_user_services.sh
./scripts/install_feedback_user_services.sh
```

The second installer copies only these user units into
`~/.config/systemd/user/`:

- `judgment-vllm-dual.service`
- `feedback-vllm.service`
- `stt-api-feedback-staging.service`
- `feedback-worker.service`

Installation performs `daemon-reload` and static unit verification, but never
starts or enables a service. The units deliberately have no `[Install]`
section, bind API/model servers to loopback, disable request/access logging, and
reserve GPU memory fractions of 0.30 for judgment and 0.50 for feedback. Each
process also uses an explicit 2 GiB KV cache and one concurrent sequence;
without the explicit cache bound, independent vLLM processes can subtract each
other's allocation and fail during automatic cache sizing. Do not
run the older standalone 0.80 feedback service at the same time.

The installer creates `~/.config/stt-api/feedback-staging.env` with mode 0600
only when it does not already exist. Replace every placeholder token/hash,
retain `FEEDBACK_AUDIT_ENABLED=false`, and validate the pinned policy before any
manual smoke test:

```bash
venv/bin/python -B scripts/validate_feedback_model_policy.py
systemctl --user start judgment-vllm-dual.service feedback-vllm.service
```

Start the API only after both model aliases are ready. Start the worker only
after the API uses the isolated staging database and the private feedback
configuration is valid. Enabling audit enqueue, learner exposure, production
promotion, or automatic startup is not authorized by this installation path.

## Single-audit isolated smoke

The first real worker-path smoke uses a private copy and process-scoped audit
enablement. It never changes the source staging database.

Run `scripts/run_feedback_single_audit_smoke.py` with the private source DB, an
outside-Git working DB, and a content-free result JSON path. Set
`FEEDBACK_AUDIT_ENABLED=true` only for that process.

The fixed run created one job and one audit in the copy, preserved both source
DB and judgment snapshots, and completed in about 1.48 seconds. The result is
content-free operational evidence only; it is not a grammar-quality result or
authorization for learner exposure.

The protected HTTP follow-up verifies Swagger paths, bearer authentication,
content-free list projections, source-free detail output, retry conflict, and
disabled/model-unavailable 503 responses without changing the audit database.

## Non-agree branch smoke

`scripts/run_feedback_branch_smoke.py` exercises the real v0.8 worker path with
two synthetic operational cases in a fresh private database. The fixed run
produced one valid `disagree` with a recommendation and one valid
`unreviewable` without a recommendation. Protected admin HTTP exposed the two
audits as three `emerging` issue groups while keeping the database unchanged.
This proves branch wiring and access control only; it is not language-quality
evidence and does not authorize learner exposure.

## Fail-closed dual-model lifecycle

Use the lifecycle manager only after installing the user services and replacing
all private environment placeholders:

```bash
venv/bin/python -B scripts/manage_feedback_user_staging.py status
venv/bin/python -B scripts/manage_feedback_user_staging.py start --timeout 600
venv/bin/python -B scripts/manage_feedback_user_staging.py stop
```

Managed start requires `JUDGMENT_ENABLED`, `JUDGMENT_SHADOW_ENABLED`, and
`FEEDBACK_AUDIT_ENABLED` to already be `false`. It starts the judgment model,
waits for the pinned alias, starts the feedback model and waits for its pinned
alias, then starts the API and verifies its health and protected feedback paths.
It never starts the worker and never enables a feature flag. Any readiness
failure stops worker, API, feedback model, and judgment model in that order and
forces all three flags to `false`. Managed stop applies the same reverse order.

This command prepares an inert, loopback-only dual-model stack for explicit
smoke or process-scoped shadow work. It does not authorize audit enqueue,
learner exposure, automatic startup, or production promotion.

The recorded real-host run first failed closed on the older strict API
preflight, rolled every service back, then passed after the feedback-only user
unit adopted explicit `--allow-disabled`. Managed stop left all four services
inactive, ports 1234/1235/8001 empty, and the staging database hash unchanged.

## Fixed bounded shadow

```bash
venv/bin/python -B scripts/run_feedback_bounded_shadow.py \
  --database /home/cap-minsung/lora-adapter-bank/runs/feedback-v0.3/bounded-shadow-v0.1.sqlite3 \
  --output evaluation/feedback/bounded_shadow_v0.1.result.json
```

The command starts the inert stack through the lifecycle manager, enables audit
only inside its own process, runs exactly two fixed synthetic branch cases in a
new private database outside Git, restores the process environment, and always
stops the stack. It refuses an existing artifact or an in-repository private
database. The tracked result contains only counts and hashes and is operational
wiring evidence, not a language-quality or learner-exposure approval.

## Actual bounded-batch admission

```bash
venv/bin/python -B scripts/admit_feedback_bounded_batch.py \
  --source-database /home/cap-minsung/.local/state/stt-api-judgment-staging/stt_data.db \
  --output evaluation/feedback/bounded_batch_admission_v0.1.result.json \
  --sample-size 5 --after-judgment-id 0
```

Admission reads the source SQLite database in read-only mode and permits only
exact batches from 1 through 10 eligible, provenance-bearing GPU judgments. It
does not start the lifecycle or invoke a model. The recorded staging check found
only 1 eligible judgment for the required 5, so execution was not admitted and
model inference remained zero. The content-free result is an operational gate,
not a quality metric or permission to expose feedback to learners.
