# DocPrep

**Status:** experimental foundation. Packaging, dependencies, documentation, and a
configuration draft are present. The agent, CLI, Python API, and dashboard are
not implemented.

## Goal

Turn messy document collections into clean, deduplicated, chunked, source-grounded
input for downstream RAG systems. DocPrep is a standalone preparation agent, not
a complete retrieval or answer-generation system.

The planned agent uses a hand-written tool-calling loop with an OpenAI-compatible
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

These install dependencies only; they do not add runnable features.
See [dependency notes](docs/dependencies.md) for the scope and license caveats.

To prepare credentials locally, copy `.env.example` to `.env` and fill in values
only when explicitly running a future remote-provider workflow. No credentials
are needed for foundation validation. Never commit `.env`.

`docprep.yaml` is a configuration draft, not a runtime settings loader.
`auto_free_tools` is a planned selection sentinel, not a literal provider model
ID. Profiles with `model: null` require an explicit model before use; the future
loader must reject an incomplete selected profile. Quotas and prices are inherited
assumptions from the source plan, not verified current provider entitlements.

## Tests

Fast offline checks, from this project directory:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
uv run pytest -q
```

Optional coverage report: `uv run pytest -q --cov --cov-report=term-missing:skip-covered`.

`tests/conftest.py` blocks network access and skips tests marked `live` unless
`--run-live` is passed. Live runs need explicit authorization and a budget:
`uv run pytest -q --run-live -m live`.

Add focused behavioral tests under `tests/` as functionality is implemented.
There are no project behavior tests yet; pytest exits with no tests collected
until they exist. Do not treat that as a successful application check.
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

## Planned behavior and limits

Initial core support: Markdown, TXT, HTML, and text-based PDFs. Scanned PDFs are
quarantined for future OCR. DOCX and CSV/JSON runtime handling are later phases.

Planned outputs include cleaned documents, documents/chunks JSONL, quarantine
reasons, structured review items, Markdown/JSON reports, and a run trace. Originals
must remain unchanged, and input/output directories must not overlap.

No runtime example or expected successful agent output is available yet.
Hosted models can incur costs and transmit document content to providers; ordinary
tests must use mocks. Live runs need explicit authorization and budget limits.

## License

Apache-2.0, under the repository's root license. Record any third-party content
and attribution requirements before adding it.
