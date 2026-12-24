---
name: build-test-evaluate
description: Step-by-step recipe for non-trivial changes in this repository - spec, failing test, implementation, offline checks with recorded evidence, and an independent PASS/NEEDS_WORK evaluation, capped at three iterations.
---

# Build, test, evaluate

Use for features and bug fixes that change behavior. Skip for typos and
docs-only edits, but still run the relevant fast checks.

## 0. Locate

- Find the project in the root `README.md` catalog or `catalog.json`.
- Read its README, `docs/README.md` docs map, and
  `.github/instructions/<project>.instructions.md`. Commands come from there or
  `project.json`; never invent them.
- Plan folder: `projects/<project>/docs/plan/<task-id>/` (Git-ignored), where
  the task ID is `YYYY-MM-DD-<slug>`. An approved plan is kept as `plan.md`.

## 1. Spec (planner)

Write `spec.md` (from `plan.md` if one exists), starting with `Status: ready`:
goal, checkable acceptance criteria, edge cases, planned
offline tests, files likely to change, out of scope, live/cost impact.

## 2. Test first (implementer)

Add or update tests that fail for each criterion. Mock all model and network
calls.

## 3. Implement and check

Make the smallest change that passes. From the project directory, run the fast
checks for its kind:

| Kind | Checks |
| --- | --- |
| python | `uv run ruff check .`, `uv run ruff format --check .`, `uv run basedpyright`, `uv run pytest -q --tb=short` |
| node | `npm run typecheck`, `npm test` |
| reference | `python scripts/check_links.py` (from the repository root) |

Record each command, exit code, and bounded output in `check.log`. Save
`git diff` (after `git add -N` for new files) as `diff.patch`. Do not commit.

## 4. Evaluate (evaluator)

Read-only review of `spec.md`, `diff.patch`, and `check.log`. Reply `PASS` or
`NEEDS_WORK` on the first line, then JSON findings; save as `verdict.json`.

## 5. Iterate or finish

- `NEEDS_WORK`: fix from the findings and exact failure output; repeat steps 3–4.
- Stop after three iterations and report what remains.
- `PASS`: update docs, `project.json`, and scoped instructions if commands or
  behavior changed; run `python scripts/catalog.py` if `project.json` changed.
  Report commands run and results.

Live model runs (`--run-live`, `commands.eval`) need explicit approval and a
budget.
