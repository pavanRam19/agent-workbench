# DocPrep

**Status:** experimental. An agent whose model picks
typed tools to parse, clean, redact, deduplicate, chunk and publish a document
collection, with a CLI, Python API and optional dashboard. Offline tests pass, and
one live run with a free model met the acceptance targets on synthetic documents.
It has not been evaluated on real documents.

## Goal

Turn messy document collections into clean, deduplicated, chunked, source-grounded
input for downstream RAG systems. DocPrep is a standalone preparation agent, not
a complete retrieval or answer-generation system.

The agent uses a hand-written tool-calling loop with an OpenAI-compatible
client, rather than an agent framework. Learning outcomes include corpus-level
tools, bounded execution, structured review, and exact provenance validation.

## Setup

Prerequisites: Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
Run from `projects/docprep/`:

```powershell
uv sync
uv run python -c "import docprep"
uv build
```

The project pins Python 3.11 for local setup and declares support for Python
3.11 or newer. uv may download that interpreter if it is not installed.
The project-local `uv.lock` records resolved dependencies.

Optional dependency sets, from this project directory:

```powershell
uv sync --extra dashboard
uv sync --extra samples
```

The samples and dashboard commands below use these optional dependencies.
See [dependency notes](docs/dependencies.md) for the scope and license caveats.

To prepare credentials locally, copy `.env.example` to `.env` and fill in values
only when explicitly running a remote endpoint check. No credentials are needed
for offline validation. Never commit `.env` or paste keys into chat.

### Implemented configuration boundary

`load_settings()` loads packaged defaults from `src/docprep/defaults.yaml`.
It deep-merges only an explicitly selected YAML file, then request overrides:

```python
from pathlib import Path
from docprep.config import load_settings

settings = load_settings(
    Path("docprep.yaml"),
    overrides={"thresholds": {"min_chars": 300}, "chunk_preset": "small"},
)
assert settings.thresholds.near_dup_auto == 0.90
assert settings.chunking.target_tokens == 250
assert settings.allow_hosted is False
```

Nested mappings merge; lists replace. There is no parent-directory/config search
or silent fallback on invalid input. Presets are `small` (250/25), `standard`
(500/50, default), and `large` (800/80); explicit `chunking` fields override the
selected preset. `routes` lists configured profiles in eligibility order. Default/worker/route selections require a non-null
model; unselected null-model drafts are allowed.

`auto_free_tools` is a recognized discovery sentinel, not a resolved provider
model ID. Quotas, prices and free eligibility remain unverified assumptions.
Hosted permission and raw-quarantine copying default false and are enforced per
run, including fallback. Logging defaults are INFO, 2 MiB/file and two backups;
settings construction creates no handlers.

Loading/importing configuration never reads credentials. Only
`lookup_credential(profile, dotenv_path=Path(".env"))` explicitly looks up a key:
environment first, then that named local dotenv file, without interpolation or
environment mutation. It returns `SecretStr`; do not reveal its value in logs.
Profile models store environment-variable names, never keys. Invalid config
reports field names/codes without echoing input values.

## Standalone endpoint checker

The separate [check_endpoint.py](src/docprep/check_endpoint.py) tests one selected
OpenAI-compatible endpoint with a small query. It is **not** the full agent or
failover router, and a successful chat response does not validate tool calling.

From `projects/docprep`, these commands are offline:

```powershell
uv run python -m docprep.check_endpoint --help
uv run python -m docprep.check_endpoint --list-profiles
uv run python src\docprep\check_endpoint.py --help
```

**Live examples below require separate authorization and a request budget.**
Fill `OPENROUTER_API_KEY` or `GROQ_API_KEY` in your ignored local `.env` first.
Environment values take precedence; `--env-file` selects a different local file.
No keys are read on import, help, or profile listing.

```powershell
uv run python -m docprep.check_endpoint --profile openrouter_free --model "nvidia/nemotron-3.5-lightning:free" --allow-hosted
uv run python -m docprep.check_endpoint --profile groq_free --allow-hosted --confirm-groq-free-tier
uv run python -m docprep.check_endpoint --profile ollama --model "<existing-local-model>"
uv run python -m docprep.check_endpoint --profile llamacpp --model "<already-loaded-model>"
uv run python -m docprep.check_endpoint --profile lmstudio --model "<already-loaded-model>" --query "Reply with a short greeting."
```

Select optional YAML with `--config docprep.yaml`; `--model` overrides the selected
profile before validation. Null-model profiles and `auto_free_tools` need an
explicit model for this checker; discovery/random free routing is not implemented.
Bare invocation refuses rather than sending a request.

- Default query: "Reply with a short greeting." `--query` accepts 1-4000
  characters of nonempty text. Hosted queries leave the machine: use synthetic,
  nonsensitive input only. Query/reply text is not displayed or logged.
- `--timeout` defaults to 20 seconds **per HTTP request** (maximum 120);
  `--max-tokens` defaults to 128 (maximum 1024). No SDK retries or fallback.
- OpenRouter checks the current catalog and model endpoints (at most two public
  GETs), then sends at most one inference. It requires an explicit `:free` model,
  verified zero prices, server-side zero token/request price ceilings, no provider
  fallback and no paid plugins. Unknown pricing or unavailable routes refuse.
  Free availability changes; the example model is not a promise of uptime.
  For this simple chat check, optional reasoning is disabled when catalog and
  eligible endpoints support that control. Mandatory reasoning is not overridden.
- Groq sends at most one inference and requires hosted permission plus explicit
  **manual** free-tier confirmation. A profile named `groq_free` is not billing
  proof; this is weaker than OpenRouter's enforceable zero-price ceiling.
- Local checks require an existing local model/service. No pulls or service
  startup occur. Recognized cloud-model shortcuts and unverified hosted providers
  are refused. A local proxy is not independently certified private/free.

Output is one bounded JSON summary: outcome/code, profile, requested/actual model,
elapsed milliseconds, HTTP request count, available input/output token usage,
finish reason, available reasoning-token count, cost evidence, and billing-assurance
category. These safe fields are retained even when a valid response has no reply.
Actual-model labels are shown only
when they match the requested model; other labels are omitted and marked
`model_evidence: "unverified"`. Missing fields remain null, not
fabricated zeros. Reply text, keys, raw errors and provider reasoning are omitted.
Exit codes: **0** valid nonempty chat response, **1** provider/transport/invalid
response failure, **2** invalid/refused configuration or missing credentials.

For refusal, inspect the safe `code`: configure a model, explicitly allow hosted
use, confirm your Groq account tier, or set the named credential locally. For
`rate_limited`, `timeout`, or `provider_unavailable`, stop and retry manually only
within an approved budget; the checker never silently switches providers.

`output_limit_reached` means the provider ended an empty reply with finish reason
`length`. Reasoning shares the output-token budget and can consume it before any
visible reply. `reasoning_only_response` distinguishes an empty visible reply
with reasoning evidence; `empty_response` means no reply/reasoning evidence.
Malformed responses still report `invalid_response`. None is a success.
For mandatory-reasoning models, consider an explicit larger `--max-tokens`
within your approved budget; no automatic retry or budget increase occurs.

## Tests

Fast offline checks, from this project directory:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
uv run pytest -q --tb=short
```

Development formatting (after manual edits): `uv run ruff format .`.
Safe import-order/lint fixes: `uv run ruff check . --fix`.
All tests inject clients/HTTP transports; neither command performs model calls.

Optional coverage report: `uv run pytest -q --cov --cov-report=term-missing:skip-covered`.

`tests/conftest.py` blocks network access and skips tests marked `live` unless
`--run-live` is passed. Live runs need explicit authorization and a budget:
`uv run pytest -q --run-live -m live`.

Focused model/configuration and endpoint-checker tests are present under `tests/`.
Checker tests use fake HTTP transports, not live providers or local model servers.
They do not establish live availability. Processing tests cover actual tool
dispatch and bundle validation with fake clients.
The repository's tooling tests are separate; run them from the repository root:

```powershell
python -m unittest discover -s tests -v
```

## Documentation

See the [docs map](docs/README.md), [architecture](docs/architecture.md), and
[roadmap](docs/roadmap.md). Project metadata for the root catalog lives in
[`project.json`](project.json). Keep implementation in
`src/docprep/`, tests under `tests/`, and project-specific explanations
under `docs/`. The `src` layout ensures tests use the installed package instead
of accidentally importing code from the working directory.

Store local intermediate plans in `docs/plan/<task>/`; this path is ignored by
Git. Keep durable shared decisions in tracked documentation.

## Run with a live model

These commands call real providers. Use synthetic or approved documents only:
sanitized previews leave your machine. Put your keys in the Git-ignored `.env`
(`OPENROUTER_API_KEY`, and optionally `GROQ_API_KEY`), then from this directory:

```powershell
# 1. Check which models work right now (at most 10 requests).
uv run docprep probe --fallback groq_free --env-file .env --allow-hosted --confirm-groq-free-tier

# 2. Create a synthetic collection, process it, then score it.
uv run docprep samples outputs/samples-live
uv run docprep run outputs/samples-live/inputs outputs/live --profile openrouter_free --fallback groq_free --env-file .env --allow-hosted --confirm-groq-free-tier
uv run docprep score outputs/live outputs/samples-live/answer_key.json
```

- Leave out `--fallback groq_free` and `--confirm-groq-free-tier` if your Groq
  account is not on the free tier. That flag is your own statement: Groq has no
  enforced zero-price limit. OpenRouter requests carry a zero-price ceiling.
- `run` sends at most 30 requests by default (`--max-requests`). A rate-limited or
  failing model is replaced by the next free model, then by the fallback profile.
- Free models change often. If `probe` finds none usable, wait or edit
  `free_models` in your own YAML file and pass it with `--config`.

A live run passed on 2026-12-25; see [evaluations](docs/evaluations.md).

## Watch the agent work

```powershell
uv sync --extra dashboard --extra samples
uv run streamlit run app/dashboard.py
```

| Tab | What it shows |
| --- | --- |
| Overview | What DocPrep does stage by stage, how one loop works, and which LLM answers first and which is the fallback. |
| Agent run | The newest answered loop in four blocks: sent to the LLM (system prompt, user query, memory, what is new), LLM responds, tool runs, result goes back. A strip opens any earlier loop. |
| Replay | A saved run played back one block at a time, always labelled as a recording and with the model that produced it. |
| History | Every past run found in the logs: LLM, result, requests, tool calls, errors and duration, with its log in plain words. Finished runs open in Replay. |
| Tools | The 14 tools with the descriptions and parameters sent to the LLM, and a real error message for an invalid call. |
| Results | Reports, reviews, quarantine and chunk search for a published collection. |

Choosing a live provider and selecting **Run agent** sends document previews to it, and
treats your Groq account as free tier. Choose *Offline demo* to keep everything local.
Keys come from `.env` (change it under *More options*) and are never displayed. The reason shown for a call is the short public `why`
the model must supply with it, not the provider's private reasoning.

`docprep run` prints the same steps to the terminal (stderr) while it works. The final
JSON is still the only thing on stdout; `--quiet` hides the steps.

## First offline run

From this project directory, after optional sample setup:

```powershell
uv run docprep --help
uv run docprep samples samples/demo
uv run docprep run samples/demo/inputs outputs/demo --offline-demo
uv run docprep score outputs/demo samples/demo/answer_key.json
uv run streamlit run app/dashboard.py
```

`--offline-demo` explicitly selects a scripted fake model; it exercises the real
tools, filesystem and provenance checks but is NOT autonomous live evidence.
Without it, `run` uses configured routing and may make requests to an explicitly
configured existing local service. Hosted requests require `--allow-hosted` and
separate authorization. Keys come from the process environment, or from a file you
name with `--env-file` (`RunRequest.env_file` in Python); `.env` is never read by default.
LiteLLM is imported in PRODUCTION mode to prevent its implicit DEV dotenv loader.
The separate checker retains its explicit dotenv opt-in behavior.
The dashboard's Results tab searches the full selected generation before pagination,
shows cleaned context, and can select prior diagnostics-proven committed bundles.
See [operations](docs/operations.md) for typed acceptance evidence and strict replay.

Core chunking requires the existing **local** `cl100k_base` tokenizer cache
(tiktoken's `TIKTOKEN_CACHE_DIR`, `DATA_GYM_CACHE_DIR`, or OS temporary cache).
A missing cache is an actionable failure, never an implicit download. Provision
it separately from a trusted installation before offline processing.
Explicit run configuration: `--config docprep.yaml`; an existing local model
can be selected with `--profile ollama --model "<existing-local-model>"`.
These options never pull/start models and do not authorize live requests.

### Implemented Python API

```python
from pathlib import Path
from docprep.api import run_hygiene
from docprep.agent.scripted import ScriptedClient
from docprep.models import RunRequest
from docprep.output.writer import read_bundle

result = run_hygiene(
    RunRequest(
        task="Prepare synthetic documents",
        input_dir=Path("samples/demo/inputs"),
        output_dir=Path("outputs/demo"),
    ),
    client=ScriptedClient(),
)
assert result.outcome == "done"
bundle = read_bundle(Path("outputs/demo"))  # resolve ONCE for all reads
assert bundle == result.output_paths["bundle"]
```

The result identifies only this run's committed paths. CLI exit codes are 0
done, 1 partial, 2 failed/refused. An interrupted run writes sanitized diagnostics
under `runs/` but no partial retrieval bundle and has no restart/resume guarantee.
All-quarantined/no-match complete collections have explicit zero-chunk reports.

### Output contract

`current.json` atomically selects `exports/<run_id>/`: chunks/documents/review
JSONL, report JSON/Markdown, `cleaned/`, quarantine JSONL, and a source-fingerprint
manifest. Successful generations are retained. `runs/<run_id>.json` is the
sanitized tool trace/outcome; `.log.jsonl` is the separate rotating operational
log. Raw quarantine bytes are NOT copied unless `--copy-raw-quarantine` is set.
Such copies are sensitive originals, not sanitized artifacts.

## Behavior and limits

Initial core support: Markdown, TXT, HTML, and text-based PDFs. Scanned PDFs are
quarantined for future OCR. DOCX and CSV/JSON runtime handling are later phases.

Outputs include cleaned documents, documents/chunks JSONL, quarantine
reasons, structured review items, Markdown/JSON reports, and a run trace. Originals
must remain unchanged, and input/output directories must not overlap.

Hosted models can incur costs and transmit document content to providers; ordinary
tests must use mocks. Live runs need explicit authorization and budget limits.
Read the ordered [developer learning path](docs/developer-guide.md),
[operations guide](docs/operations.md), and [acceptance status](docs/evaluations.md).

## License

Apache-2.0, under the repository's root license. Record any third-party content
and attribution requirements before adding it.
