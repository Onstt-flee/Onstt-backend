# Judgment staging service templates

This directory contains GPU-server-specific staging templates. They are not authorization to expose model output to learners. The checked-in environment example stays disabled. Runtime model retention and exclusion rules are fixed in [`MODEL_POLICY.md`](MODEL_POLICY.md).

- root-managed templates are retained for a future administrator-managed deployment;
- `user/` contains the no-sudo user-service variant used for the current staging verification;
- `scripts/install_judgment_user_services.sh` installs but never starts or enables the user services;
- `scripts/manage_judgment_user_staging.py` performs fail-closed start, status, and stop transitions.

Safety invariants:

- both HTTP services bind only to `127.0.0.1`;
- the API has exactly one Uvicorn worker;
- process-local concurrency is capped separately by `JUDGMENT_MAX_CONCURRENCY`;
- response-independent shadow work uses one bounded consumer with explicit queue size and item TTL;
- a content- and user-independent token bucket admits about one shadow item per second and counts excess input separately as `sampled_out`;
- the API uses an isolated staging database in the user state directory;
- readiness remains unavailable until the fixed `judgment-v02d` alias exists;
- the API fails its `ExecStartPre` check unless an operator explicitly enables the feature in the private runtime environment file;
- neither user unit has an `[Install]` section, so it cannot be enabled accidentally.

Install, verification, and rollback commands are documented in `docs/JUDGMENT_STAGING_RUNBOOK.md`. Do not put credentials, user content, database copies, raw model output, or model weights in this directory.

For a bounded, content-free operational observation while `/analyze` shadow is
enabled, run:

```bash
venv/bin/python -B scripts/capture_judgment_shadow_observation.py \
  --duration-seconds 300 \
  --poll-seconds 30 \
  --minimum-completed 100 \
  --output evaluation/judgment/shadow_observation.result.json
```

The report stores counter deltas, sanitized failure categories, retries,
readiness and aggregate latency only. It rejects process restarts, counter
regressions, an undrained queue, dropped work, readiness loss, contract success
below 99%, retry rate above 5%, and process-cumulative p95 above 2.5 seconds.
`sampled_out` is expected admission control and is reported separately. The
result is operational evidence only: it contains no gold labels, does not assess
Japanese quality or pronunciation, and never authorizes learner exposure.

Before a staging run, create a private SQLite recovery point without sudo:

```bash
venv/bin/python -B -m scripts.manage_judgment_user_staging stop
venv/bin/python -B -m scripts.manage_judgment_user_staging backup
```

Backups are mode `0600`, integrity-checked, never overwritten, and contain
private STT data even though the command report is content-free. API and vLLM
access/request logging is disabled in both root and user templates. Never expose
ports 8001 or 1234 directly; remote access requires a trusted SSH tunnel or an
authenticated VPN boundary.
