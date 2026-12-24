---
applyTo: "projects/__PROJECT_NAME__/**"
---

# __DISPLAY_NAME__ (reference, no code)

- Read `projects/__PROJECT_NAME__/README.md` and its `docs/README.md` docs map
  first; open only the files the task needs.
- This project holds references, prompts, and notes only. Do not add code,
  dependency manifests, or build tooling without changing its kind in
  `project.json` and following `docs/conventions/projects.md`.
- Summarize sources in your own words with attribution and a checked date; never
  copy copyrighted text or include secrets or private data.
- Prompts record the model, settings, and date they were checked with. Do not
  run prompts against live models without explicit approval.
- Check: `python scripts/check_links.py` from the repository root.
- TODO: replace this line with verified collection-specific rules.
