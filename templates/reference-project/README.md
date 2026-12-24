# __DISPLAY_NAME__

**Status:** experimental. Reference project: curated material, no application code.

## Goal

Describe what this collection helps with, who uses it, and how it relates to
code projects in this repository. Keep `project.json` in sync.

## Contents

| Folder | Holds |
| --- | --- |
| [references/](references/README.md) | Annotated external sources: papers, docs, repositories |
| [prompts/](prompts/README.md) | Reusable prompts and prompt patterns, with their intended model and settings |
| [docs/](docs/README.md) | Docs map, notes, research, and decisions |

Add a `skills/` folder only when a skill is ready to be registered for Copilot;
see [project-specific skills](../../docs/conventions/copilot.md#project-specific-skills-future).

## Using this material

Explain how to apply the prompts and references, and which models or tools they
were checked with, including the date checked.

## Checks

From the repository root:

```powershell
python scripts/check_links.py
```

This verifies relative links only. Review external links, licensing, and prompt
behavior by hand; record when they were last checked.

## License

Apache-2.0, under the repository's root license. Quote external material only
within its license terms and attribute every source.
