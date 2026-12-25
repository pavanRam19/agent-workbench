---
applyTo: "projects/**/*.py"
---

# Python practices (all Python projects)

ruff and basedpyright (strict for `src/`) enforce style and types; these cover
what linters cannot check.

- Type all public functions in `src/`. Validate external data (model output,
  tool arguments, files, config) at the boundary with pydantic or dataclasses;
  pass typed objects inward, not raw dicts.
- Inject model and HTTP clients (constructor or function parameter) so tests can
  pass fakes. Never create provider clients or read secrets at import time.
- Read model IDs, limits, and paths from configuration, not literals. Load
  secrets from the environment, or an explicitly selected local dotenv file
  where the project's configuration contract permits it.
- Give every network call a timeout and bounded retries. Cap agent loops
  (max steps, tokens, cost) and log usage per run.
- Catch specific exceptions; never use bare or broad `except` without
  re-raising or recording why. Do not swallow tool errors silently.
- Use `logging`, not `print`, in library code. Never log secrets, full prompts
  with private data, or provider reasoning fields.
- Use `pathlib`; open files with an explicit `encoding="utf-8"`.
- Keep functions small and side effects at the edges (I/O, model calls) so core
  logic stays pure and testable.
- Tests: one behavior per test, descriptive names, `tmp_path` for files, no real
  network or model calls; mark unavoidable live tests `@pytest.mark.live`.
