---
applyTo: "projects/__PROJECT_NAME__/**"
---

# __DISPLAY_NAME__ (Python)

- Read `projects/__PROJECT_NAME__/README.md` and its `docs/README.md` docs map
  first; open only the docs the task needs.
- Code lives in `src/__PACKAGE_NAME__/`; tests in `tests/`. Dependencies,
  configuration, and docs stay inside this project.
- Fast offline checks, from `projects/__PROJECT_NAME__/`:
  `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run basedpyright`, `uv run pytest -q --tb=short`.
- Ordinary tests mock model and network calls; the network is blocked and
  `live` tests are skipped unless `--run-live` is passed, which needs approval.
- Commit `uv.lock` with dependency changes. Never commit `.env`.
- TODO: replace this line with verified project constraints (architecture,
  trust boundaries, cost limits) once they exist.
