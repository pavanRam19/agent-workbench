# Project conventions

## Project kinds

| Kind | Use for | Template | Fast checks |
| --- | --- | --- | --- |
| `python` | Python agents and tools | [`python-project`](../../templates/python-project/README.md) | ruff, basedpyright, pytest |
| `node` | TypeScript agents and tools | [`node-project`](../../templates/node-project/README.md) | `tsc --noEmit`, Vitest |
| `reference` | No-code material: curated references, prompts, notes, future skills | [`reference-project`](../../templates/reference-project/README.md) | Markdown link check |

## Adding a project

Run from the repository root with Python 3.11 or newer:

```powershell
python scripts/new_project.py document-tools --kind python --display-name "Document Tools"
```

The [scaffold script](../../scripts/new_project.py):

- validates a unique lowercase kebab-case name (and, for Python, a valid
  non-keyword package name);
- copies only the known template files, never local environments or plans;
- writes `.github/instructions/<name>.instructions.md` from the template, refusing
  to overwrite an existing file;
- never installs packages, edits the catalog, or runs Git.

Then:

1. Fill in the README goal, `project.json`, and dependency manifest.
2. Install: `uv sync` (Python) or `npm install` (Node), and commit the lockfile.
3. Run `python scripts/catalog.py` to update the root catalog.
4. Replace placeholder lines in the scoped instructions with verified project
   rules. Keep that file under about 2 KB.
5. Add behavior tests as features arrive; an empty suite is not a passing
   application check.

Template changes do not retroactively modify existing projects. Apply relevant
improvements explicitly to each project.

Do not create empty scaffolding for future projects or unused documentation.

## Project metadata: `project.json`

Each project's `project.json` is the single source of truth for the generated
root catalog and CI project selection.

| Field | Required | Notes |
| --- | --- | --- |
| `name` | yes | Equals the folder name |
| `title` | no | Display name for the catalog; defaults to `name` |
| `kind` | yes | `python`, `node`, or `reference` |
| `summary` | yes | One line; shown in the catalog |
| `status` | yes | `experimental`, `maintained`, or `archived` |
| `tags` | yes | Short topic tags |
| `stack` | no | Language and framework summary |
| `model_providers` | no | For example `["openrouter", "ollama"]` |
| `commands` | no | `setup`, `lint`, `typecheck`, `test`, `eval`: informational strings, run from the project directory |
| `live_cost_notes` | no | Expected cost of live runs and approval needs |
| `docs` | no | Relative links to key docs |
| `last_reviewed` | no | `YYYY-MM-DD` |

`commands.eval` is a live, potentially billable command. Agents never run it
without explicit approval. Never put credentials in `project.json`.

## Project README

Keep the quick start self-contained. Include:

- Goal, learning outcomes, agentic framework, and status.
- Prerequisites and supported runtime versions.
- Dependency installation, environment setup, and run commands, including the
  directory from which each command runs.
- Required configuration and a safe `.env.example` when credentials are needed.
- A small usage example and expected behavior.
- Test/evaluation commands, clearly separating offline checks from live API runs.
- Expected API costs, external services, limitations, and known failure modes.
- A link to the project's [docs map](documentation.md#project-docs) and
  relevant third-party attribution.

Verify documented commands before describing a project as runnable.

## Why Python projects have a src directory

Each Python project has its own `src/<package_name>/`, tests, dependencies, and
documentation; there is no shared root `src` or shared environment. Separating
importable code from the project root keeps tests, docs, and configuration out of
the package and ensures tests import the installed package.

## Maintenance

- Update docs, `project.json`, and scoped instructions when commands or
  architecture change.
- Keep project-specific choices out of global conventions unless they genuinely
  apply across the repository.
- Mark abandoned experiments `archived` in `project.json`, retaining useful
  reproducible history.
