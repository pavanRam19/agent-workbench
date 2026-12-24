# Repository docs

> Index of repository-wide documentation. Open the convention for your task;
> open research only when its "read when" applies. Project docs live in
> `projects/<name>/docs/`; find projects in the [root catalog](../README.md#projects).

## Conventions (current rules)

- [Repository](conventions/repository.md): layout, tooling scripts, dependencies, Git, secrets, CI.
- [Projects](conventions/projects.md): project kinds, scaffolding, `project.json`, README requirements.
- [Documentation](conventions/documentation.md): docs layout, research/decisions/plans, indexes.
- [Copilot](conventions/copilot.md): instruction layers, agents, skills, hooks, discovery checks.
- [Development loop](conventions/development-loop.md): plan → test → implement → evaluate, evidence files.
- [Testing](conventions/testing.md): Python and Node stacks, mocks, live-test guard, evaluations.
- [Model usage](conventions/model-usage.md): model choice, caching, limits, token and cost control.

## Decisions

- [2026-12-24 Conventions adopted from research](decisions/2026-12-24-adopt-research-conventions.md)

## Research (point-in-time; not rules)

- [2026-12-24 Builder–evaluator loop](research/2026-12-24-builder-evaluator-loop.md): status adopted.
  Read when: changing agents, the development loop, test stack, or CI.
- [2026-12-24 Token efficiency](research/2026-12-24-token-efficiency.md): status adopted.
  Read when: choosing models, caching, budgets, or eval cost.
- [2026-12-24 Indexes](research/2026-12-24-indexes.md): status adopted.
  Read when: changing catalogs, `project.json`, or doc navigation.

## Local plans

`plan/<task>/` holds Git-ignored working files for repository-wide tasks.
