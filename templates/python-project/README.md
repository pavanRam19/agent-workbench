# __DISPLAY_NAME__

**Status:** experimental foundation; no application behavior is implemented yet.

## Goal

Describe this project's purpose, learning outcomes, and chosen framework before
adding application code. Keep `project.json` in sync.

## Setup

Prerequisites: Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
Run from `projects/__PROJECT_NAME__/`:

```powershell
uv sync
uv run python -c "import __PACKAGE_NAME__"
```

Commit the project-local `uv.lock`. Add application dependencies only to this
project's manifest. Never commit `.env`; use a sanitized `.env.example` if
configuration requires credentials.

The import verifies packaging only; this project does not yet provide a CLI,
dashboard, or API.

## Checks

Fast offline checks, from this project directory:

```powershell
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
uv run pytest -q
```

Optional coverage report: `uv run pytest -q --cov --cov-report=term-missing:skip-covered`.

`tests/conftest.py` blocks network access and skips tests marked `live` unless
`--run-live` is passed. Live runs need explicit approval and a budget:

```powershell
uv run pytest -q --run-live -m live
```

There are no tests yet; pytest reports no tests collected until they exist. Do
not treat that as a successful application check.

## Documentation

See the [docs map](docs/README.md). Keep implementation in
`src/__PACKAGE_NAME__/`, tests under `tests/`, and project-specific explanations
under `docs/`. The `src` layout ensures tests use the installed package.

Store Git-ignored task plans in `docs/plan/<task>/`.

## License

Apache-2.0, under the repository's root license. Record any third-party content
and attribution requirements before adding it.
