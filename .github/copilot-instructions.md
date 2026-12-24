# Repository instructions

- Independent AI projects live in `projects/<name>/` with their own stack,
  dependencies, lockfile, tests, and docs. Never import another project's code or
  add shared packages without a demonstrated need.
- Navigate by index: find the project in the root README catalog, or the topic in
  `docs/README.md`; then use the project's README and `docs/README.md` docs map.
  Read only the files the task needs. Links do not load files; open them.
- Before changing repository structure, tooling, or workflows, read the relevant
  file in `docs/conventions/`. Before adding a project, read
  `docs/conventions/projects.md` and use `scripts/new_project.py`.
- For non-trivial changes follow `docs/conventions/development-loop.md`:
  checkable spec, test first, real checks, independent review, at most three
  iterations. Keep task files in `projects/<name>/docs/plan/<task-id>/`, or
  `docs/plan/<task-id>/` for repository-wide work (both Git-ignored); task IDs
  are `YYYY-MM-DD-<slug>`.
- Use only commands from the project's scoped instructions, README, or
  `project.json`. Keep output bounded (quiet flags, short tracebacks); save long
  logs to the plan folder and read the tail.
- Done means the project's offline checks pass and you report each command and
  result. Never claim an unrun check passed or treat an empty suite as passing.
- Ordinary tests mock model and network calls. Never run paid APIs, live
  evaluations (`--run-live`, `commands.eval`), uploads, or other external side
  effects without explicit approval; state expected cost.
- Never put secrets, private data, or sensitive traces in source, fixtures,
  logs, or docs. Use placeholders in `.env.example`.
- Make focused changes; preserve unrelated work. Update affected docs,
  `project.json`, and scoped instructions in the same change. Run
  `python scripts/catalog.py` after changing any `project.json`.
- Keep scoped instructions consistent with these rules.
