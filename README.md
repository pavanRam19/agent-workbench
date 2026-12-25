# agent-workbench
A growing collection of hands-on AI agent builds, workflows, and experiments.

## Projects

<!-- catalog:start -->
| Project | Kind | Summary | Stack | Status |
| --- | --- | --- | --- | --- |
| [DocPrep](projects/docprep/README.md) | python | Prepare clean, deduplicated, source-grounded documents with guarded provider diagnostics and immutable review bundles for downstream RAG. | Python 3.11+; hand-written typed tool loop; in-process LiteLLM Router | experimental |
<!-- catalog:end -->

This table is generated from each project's `project.json`; run
`python scripts/catalog.py` after changing one. Each project lives in
`projects/<project-name>/` with its own dependencies, setup, tests, and docs.

## Creating a project

From the repository root, with Python 3.11 or newer:

```powershell
python scripts\new_project.py document-tools --kind python --display-name "Document Tools"
```

Kinds are `python`, `node` (TypeScript), and `reference` (no code: references,
prompts, notes). The script creates `projects/<name>/` from the matching
[template](templates/) and the project's scoped Copilot instructions. It refuses
existing or colliding names and does not install dependencies, update the
catalog, or run Git. See [project conventions](docs/conventions/projects.md).

## Documentation

Start at the [docs index](docs/README.md):

- [Conventions](docs/README.md#conventions-current-rules): repository, projects,
  documentation, Copilot, development loop, testing, and model usage.
- [Decisions](docs/decisions/): what was adopted and why.
- [Research](docs/research/): dated, point-in-time reports.

Project-specific documentation stays beside its project in
`projects/<project-name>/docs/`, starting at its `docs/README.md`.

## Working with Copilot

Open the repository root in VS Code. Global rules live in
[Copilot instructions](.github/copilot-instructions.md); each project has scoped
instructions in [`.github/instructions/`](.github/instructions/). Select the
planner, implementer, or evaluator from the Agent dropdown for the
[development loop](docs/conventions/development-loop.md). See
[Copilot conventions](docs/conventions/copilot.md).

## Checks

From the repository root:

```powershell
python -m unittest discover -s tests -v
python scripts\catalog.py --check
python scripts\check_links.py
```

Project checks run from each project directory; see its README. CI runs both
for affected projects and reports one required `ci-gate` check.

## License

Repository content is licensed under [Apache-2.0](LICENSE), except where
third-party content has its own license or attribution requirements.
