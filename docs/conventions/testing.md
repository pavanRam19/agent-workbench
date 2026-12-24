# Testing conventions

Ordinary tests are offline, deterministic, and free. Live model calls are
explicitly opted into, budgeted, and never part of required CI.

## Python

Each Python project's dev dependency group provides:

| Tool | Command (from the project directory) |
| --- | --- |
| ruff | `uv run ruff check .` and `uv run ruff format --check .` |
| basedpyright (strict for `src/`, standard for tests) | `uv run basedpyright` |
| pytest | `uv run pytest -q` |
| pytest-cov (optional report) | `uv run pytest -q --cov --cov-report=term-missing:skip-covered` |

Ruff rules: pycodestyle, pyflakes, import order, bugbear, pyupgrade, simplify,
RUF, pathlib, comprehensions, naming, pylint conventions/errors/warnings, and
async checks. Practices linters cannot check are in
[`python.instructions.md`](../../.github/instructions/python.instructions.md),
which loads for every `projects/**/*.py` file.

The template's `tests/conftest.py`:

- registers a `live` marker and skips `live` tests unless `--run-live` is passed;
- blocks network access (via pytest-recording) unless `--run-live` is passed.

```python
import pytest

@pytest.mark.live
def test_provider_round_trip():
    ...
```

```powershell
uv run pytest -q                      # offline: live tests skipped, network blocked
uv run pytest -q --run-live -m live   # approved live run only
```

### Mocking models

- Inject the model client and replace it in tests; never call a provider during
  import or test collection.
- With pydantic-ai, set `models.ALLOW_MODEL_REQUESTS = False` and use
  `TestModel` or `FunctionModel`.
- With OpenAI-compatible clients, fake the client wrapper, or replay recorded
  HTTP with pytest-recording cassettes.
- When recording cassettes, match on the request body (LLM calls are POSTs to one
  URL) and scrub `authorization` headers, prompts, and sensitive responses.
- Test success, provider errors, retries, malformed tool calls, and limits.

## Node

| Tool | Command (from the project directory) |
| --- | --- |
| TypeScript | `npm run typecheck` (`tsc --noEmit`) |
| Vitest + MSW | `npm test` |

The template's MSW 3 setup fails any request without a handler
(`onUnhandledFrame: "error"`), so tests cannot silently reach a provider.
`npm test` passes when no test files exist; that is not evidence the
application works.

## Reference projects

No code checks. `python scripts/check_links.py` verifies relative links. Review
external links and prompt content by hand.

## Empty suites

pytest exits with code 5 when no tests are collected. CI and the agent-stop hook
report this as "no tests collected", not as a failure. It is not evidence that
the application works.

## Evaluations

Add evaluations only when a project needs them, documented in its
`docs/evaluations.md`:

- Version cases, expected outcomes, rubrics, and model and prompt settings
  together. Include typical cases, edge cases, and past failures.
- Run deterministic checks (schema, tool calls, exact facts) before any LLM judge.
- Use a cheaper judge model calibrated against your own labelled examples; swap
  answer order and allow ties for pairwise judging.
- Report pass@1, plus pass^k when consistency matters. Size samples from a pilot:
  100 binary cases give about ±10 percentage points at 95% confidence.
- Pydantic Evals suits typed Python agents; promptfoo suits prompt and model
  comparisons. Persist their caches between runs.

### Live evaluations

- Need explicit approval, a documented budget, and a provider-side spending cap.
- Enforce per-run limits in code (for example pydantic-ai `UsageLimits`) and log
  token usage and cost.
- In CI, use a separate `workflow_dispatch` job on `main` behind a protected
  environment with its own secrets and `timeout-minutes`; it never blocks
  `ci-gate`.

See [model usage](model-usage.md) for cost controls.
