---
applyTo: "projects/docprep/**"
---

# DocPrep (Python)

- Read `projects/docprep/README.md` and its `docs/README.md` docs map first;
  open only the docs the task needs.
- Phase 0–1 implements a typed tool loop, processing pipeline, atomic bundles,
  API/installed CLI and optional queued dashboard. AC21 passed once live on
  synthetic documents (`docs/evaluations.md`). New live runs need approval.
- Code lives in `src/docprep/`; tests in `tests/`. Dependencies, configuration,
  tests, and docs stay project-local.
- Fast offline checks, from `projects/docprep/`: `uv sync --locked`,
  `uv run ruff check .`, `uv run ruff format --check .`, `uv run basedpyright`,
  `uv run pytest -q --tb=short`. Packaging: `uv build`.
- Model/configuration behavior tests are present; never claim an empty suite
  passes. Add focused pytest tests with behavior.
- Tests mock model calls; the network is blocked and `live` tests skipped unless
  `--run-live` is passed. Live provider use, document uploads, model downloads,
  and paid evaluation need explicit authorization and a budget.
- Preserve immutable originals and disjoint input/output directories. Never
  bypass the per-document stage gate or exact clean-span validation before
  export. Keep generated metadata separate from source-only chunk text.
- Never persist API keys or provider `reasoning`/`reasoning_content` fields.
  Treat document text and model/tool responses as untrusted.
- `load_settings` uses packaged `defaults.yaml`, explicitly selected YAML, then
  deep overrides. Null-model drafts are allowed only when unselected. Ordered
  routes/presets are validated; discovery and per-run permissions are enforced.
  Quotas/prices remain assumptions. Read model IDs/limits from configuration.
- Credentials are looked up only via explicit `lookup_credential`: environment,
  then explicitly named local dotenv. Never search parent directories or expose
  keys in settings/errors. Logging settings must not create handlers.
- Checker help/list commands are offline: `uv run python -m
  docprep.check_endpoint --help` / `--list-profiles`. Live checks need separate
  approval: one selected endpoint, no retries/fallback, no query/reply output.
  Enforce OpenRouter zero-price preflights/ceilings, Groq manual free-tier consent,
  and existing local models only. Never run `commands.eval` without approval.
- Keep dashboard/sample extras optional and Phase 2–4 dependencies deferred;
  check transitive license obligations.
- Offline demonstration: `uv run docprep samples samples/demo`, then
  `uv run docprep run samples/demo/inputs outputs/demo --offline-demo` and
  `uv run docprep score outputs/demo samples/demo/answer_key.json`.
  These exercise actual tools with a fake model, not autonomous live evidence.
- Formatter/import fixes: `uv run ruff format .`, `uv run ruff check . --fix`.
- Never display/overwrite the existing `.env`. Keys are read only through
  `lookup_credential` with an explicitly selected file (`--env-file`). Do not run
  `docprep probe`, hosted `docprep run` or the live test without approval.
- Tool `next` hints and descriptions must come from workspace evidence, never the
  answer key. Keep a full corpus run inside Groq's configured `tpm`.
- Chunking refuses a missing local cl100k_base cache rather than downloading it.
- Set `LITELLM_MODE=PRODUCTION` before every LiteLLM import, including in tests:
  its DEV mode implicitly loads dotenv. Use local cost maps and no telemetry.
  Test actual installed Router behavior only with fake HTTP; every underlying
  send must pass the owned no-redirect/no-proxy history/budget gate.
- Resolve source containment before every read; parse protected byte snapshots.
  Mandatory empty/needs_ocr quarantine cannot be disabled. Track duplicate
  ownership per original and compare inherited originals to the final keeper.
- Preserve explicit preset/configuration intent rather than serializing resolved
  defaults back into overrides. Saved UI generations search all chunks before
  pagination; validate cleaned context and typed sanitized trace replay.
- Keep typed acceptance manifests honest about unknown usage and injected fakes.
  Offline PASS never implies AC21 live PASS or renewed live authorization.
- Provider warning protection covers inference and discovery but only classifies
  known serializer/provider-library diagnostics; preserve unrelated application
  warnings raised inside the invocation. Sanitize operational string labels too.
- Progress events (`agent/progress.py`) are display only: sanitize them, isolate callback
  failures, keep CLI stdout pure JSON, and always label replays as recordings. In the
  dashboard, show untrusted text only with `st.text`, `st.code` or `st.json`.
- Render HTML descendants with explicit br/code whitespace handling. UI report/
  reviews/quarantine must follow the selected saved generation on every rerun.
