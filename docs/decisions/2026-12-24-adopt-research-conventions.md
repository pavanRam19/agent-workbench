# 2026-12-24: Conventions adopted from research

## Context

Three research reports assessed a multi-agent build/test/evaluate loop,
token efficiency, and per-project and cross-project indexes:

- [Builder–evaluator loop](../research/2026-12-24-builder-evaluator-loop.md)
- [Token efficiency](../research/2026-12-24-token-efficiency.md)
- [Indexes](../research/2026-12-24-indexes.md)

The repository had one Python project (DocPrep), a Python-only scaffold, and two
broad guides.

## Decisions

1. **Rules live in `docs/conventions/`, split by topic,** so agents load only the
   topic they need. Global and project docs share one shape (index, research,
   decisions, Git-ignored plans).
2. **Task plans are project-scoped:** `projects/<name>/docs/plan/<task>/`; the
   root `docs/plan/` is for repository-wide work only.
3. **Three project kinds:** `python`, `node` (TypeScript, Vitest, MSW, npm), and
   `reference` (no code). The scaffold writes each project's scoped instructions.
4. **`project.json` is the per-project source of truth;** `scripts/catalog.py`
   generates the README catalog and `catalog.json`, checked in CI.
5. **Three generic agents** (planner, implementer, read-only evaluator) plus one
   `build-test-evaluate` skill. Agent files set reasoning effort but no model IDs.
   At most three build–evaluate iterations.
6. **Python tooling:** ruff, basedpyright, pytest with a `live` marker and
   `--run-live` guard, network blocking via pytest-recording, optional coverage.
7. **CI** runs on every pull request, selects affected projects, and reports one
   required `ci-gate` check. Live evaluations stay out of required CI.
8. **A preview `agentStop` hook** runs fast offline checks for changed projects.
9. **No project-specific skills yet;** the future pattern is documented in
   [Copilot conventions](../conventions/copilot.md#project-specific-skills-future).

## Not adopted

- A root `evals/run_loop.py`, root golden datasets, or `.eval-artifacts/`: they
  conflict with project isolation.
- Pinned model IDs, learned model routing, `llms.txt`, a root `AGENTS.md`, repo
  maps or symbol-index tools: deferred until a measured need.

## Consequences

- Template changes apply to new projects only; DocPrep was upgraded explicitly.
- Hooks and handoffs are preview features; CI remains the enforcement point.
