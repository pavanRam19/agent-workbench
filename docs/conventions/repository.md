# Repository conventions

This is a lightweight monorepo of independent AI and agentic projects. Projects
share repository conventions, not necessarily a language, framework, or runtime.

## Layout

```text
agent-workbench/
  README.md                       # Entry point; generated project catalog
  catalog.json                    # Generated machine-readable catalog
  .github/
    copilot-instructions.md       # Short, always-loaded global rules
    instructions/                 # <project>.instructions.md, scoped with applyTo
    agents/                       # planner, implementer, evaluator
    skills/                       # Repository-wide skills
    hooks/                        # Agent lifecycle hooks (preview)
    workflows/ci.yml              # Affected-project CI + ci-gate
  templates/                      # python-project, node-project, reference-project
  scripts/                        # Stdlib-only repository tooling
  tests/                          # Tests for scripts/
  docs/                           # Repository-wide documentation; see docs/README.md
  projects/<project-name>/        # Independent projects; see projects.md
```

Create optional directories only when they contain useful files. See
[documentation conventions](documentation.md) for the `docs/` layout.

## Repository tooling

Scripts under `scripts/` use only the Python 3.11+ standard library, so they run
without a root environment. Run them from the repository root:

| Command | Purpose |
| --- | --- |
| `python scripts/new_project.py <name> --kind python\|node\|reference` | Scaffold a project and its scoped instructions |
| `python scripts/catalog.py` / `--check` | Regenerate / verify the README catalog and `catalog.json` |
| `python scripts/check_links.py` | Verify relative Markdown links |
| `python -m unittest discover -s tests -v` | Test repository tooling |

## Dependencies

- Keep dependency manifests, application lockfiles, and local environments within
  each project. Commit lockfiles (`uv.lock`, `package-lock.json`).
- Document runtime versions and commands in the project README and `project.json`.
- Do not install every project's frameworks into one root environment.
- Do not import another project's internal files. Introduce shared packages only
  after multiple projects have a demonstrated need, with explicit dependencies.

## Git workflow

- Keep all projects on `main`; do not use permanent branches as project folders.
- Use short-lived branches such as `feat/docprep-scan-tool` or
  `fix/docprep-pdf-timeout`.
- Make small, coherent commits. A useful optional convention is
  `feat(docprep): add scan tool`.
- Prefer one project or one coherent cross-project change per pull request.
- Describe affected projects, behavior changes, validation, and any live API cost
  in the pull request.
- Prefer squash merging and delete merged branches.
- Configure GitHub rules to block force pushes and deletion of `main`, and require
  the `ci-gate` check. Require peer approval when collaborators are available.
- Use project labels for issues. Add project-specific release tags such as
  `docprep/v0.1.0` only when releases become useful.

These are conventions and recommended GitHub settings, not settings automatically
enforced by this document.

## AI artifacts and secrets

- Commit source, prompts, tool definitions, synthetic fixtures, and appropriately
  licensed evaluation inputs.
- Never commit credentials, private documents, or sensitive model/tool traces.
  Commit `.env.example` with placeholders, not real values.
- Ignore local environment variants, caches, vector indexes, and generated bulk
  output. Keep ignore patterns narrow enough to preserve source and useful
  evaluation fixtures.
- Store model weights and large datasets externally; use Git LFS only when
  versioning binaries is necessary.
- Record dataset provenance, licensing, model identifiers, and configuration
  needed to interpret results. A seed alone does not guarantee reproducibility
  for hosted models.
- Scrub authorization headers, prompts, and sensitive responses from recorded
  HTTP cassettes before committing them.
- Enable secret scanning and push protection where available. Ignore rules do
  not remove files already tracked by Git.

## CI

[`ci.yml`](../../.github/workflows/ci.yml) runs on every pull request without
path filters, so required checks always report:

1. **repo-checks:** tooling tests, `catalog.py --check`, and `check_links.py`.
2. **select:** reads `catalog.json` and the diff to choose affected projects.
   Changes outside `projects/` select every project. Reference projects have no
   code job; repo-checks covers their links.
3. **project:** per-kind checks for each selected project (see
   [testing](testing.md)).
4. **ci-gate:** always runs and fails if any required job failed. Require only
   this check in branch protection.

Ordinary CI never calls paid model APIs. Live evaluations need a separate,
manually triggered job behind a protected environment; see
[testing](testing.md#live-evaluations).

Actions are pinned to full commit SHAs with read-only `permissions`. Never use
`pull_request_target` to run pull-request code.
