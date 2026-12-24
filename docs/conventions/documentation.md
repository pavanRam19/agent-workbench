# Documentation conventions

Global and project documentation use the same shape, so humans and agents find
things the same way at both levels.

| Purpose | Global (`docs/`) | Project (`projects/<name>/docs/`) |
| --- | --- | --- |
| Index | `README.md` | `README.md` (docs map) |
| Rules in force | `conventions/` | Project README + scoped instructions |
| Design | — | `architecture.md`, `evaluations.md`, `operations.md` |
| Point-in-time research | `research/YYYY-MM-DD-<topic>.md` | `research/YYYY-MM-DD-<topic>.md` |
| Decisions | `decisions/YYYY-MM-DD-<topic>.md` | `decisions/YYYY-MM-DD-<topic>.md` |
| Local plans (Git-ignored) | `plan/<task-id>/` | `plan/<task-id>/` |

Add only the pages a project needs.

## Document types

- **Conventions** are the current rules. Keep one source of truth per topic and
  link to it rather than copying it.
- **Research** reports are snapshots. Do not rewrite them later; add a newer
  dated report. They are not rules until adopted into conventions or instructions.
- **Decisions** record what was adopted and why: context, decision,
  consequences, and links to the research. Supersede rather than rewrite.
- **Plans** are local working files for a task: spec, logs, diffs, verdicts.
  Use `projects/<name>/docs/plan/<task-id>/` for project work and root
  `docs/plan/<task-id>/` only for repository-wide work. Move durable outcomes into
  tracked docs.

Update affected documentation in the same change as code or workflow changes.

## Indexes and navigation

Agents navigate by index instead of searching or reading everything:

1. The root README catalog (generated from `project.json`) and
   [`docs/README.md`](../README.md) locate the project or topic.
2. The project's `docs/README.md` docs map locates the page.
3. Read only the files the task needs.

Index rules:

- Give every index entry a one-line summary. Research entries also carry a
  status (`proposed`, `adopted`, `superseded`) and a "read when" hint.
- Keep indexes small and stable: `docs/README.md` under about 4 KB, one catalog
  row per project. Stable text also keeps provider prompt caches valid.
- A Markdown link does not load the linked file. That keeps indexes cheap, but
  instructions must tell agents which file to open.
- Keep relative links valid; `python scripts/check_links.py` runs in CI.

## Project docs

Each project's `docs/README.md` is its docs map:

```markdown
| Need | Read |
| --- | --- |
| How it works, tools, trust boundaries | [architecture.md](architecture.md) |
| Eval data, metrics, model config, cost | [evaluations.md](evaluations.md) |
```

Suggested pages:

| Page | Content |
| --- | --- |
| `architecture.md` | Agent flow, tool contracts, state/memory, trust boundaries |
| `evaluations.md` | Inputs, provenance, metrics, acceptance criteria, model IDs and settings, token/cost per run, judge model and calibration, sample size |
| `operations.md` | External services, troubleshooting, rate limits, cleanup |

Keep prompts and executable configuration in their implementation locations and
link to them. Use small, sanitized examples; never embed credentials, private
data, or unredacted provider/tool traces.
