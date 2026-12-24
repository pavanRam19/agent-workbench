# Roadmap

## Foundation in this repository

The current scope is project structure, dependency manifests/lockfile, safe
configuration examples, documentation, and scoped Copilot instructions.
Only the Python package marker exists. No agent behavior is implemented.

## Planned implementation phases

| Phase | Delivery |
| --- | --- |
| 0 | Typed models, settings loader, provider client/limits, tool registry, trace, workspace gate, sample generator/scorer, CLI/API/dashboard shell |
| 1 | Scan, Markdown/TXT/HTML/PDF extraction, cleaning with offsets, duplicate handling, quality/redaction checks, basic metadata, grounded chunking, export/report, end-to-end acceptance |
| 2 | Compare chunking strategies with a local embedder and saved questions; hit@5/MRR; optional Chroma |
| 3 | DOCX, CSV/JSON mapping, language/staleness, generated metadata, larger documents |
| 4 | Incremental manifests, resume, scale validation, additional dashboard views |

The source assignment's intended delivery is Phases 0 and 1. This foundation
does not claim either phase is complete.

Runtime inputs in Phase 1 are Markdown, TXT, HTML, and text-based PDFs. Later
formats may appear in generated sample datasets without being supported parsers.
Phase 2 model dependencies and downloads remain deferred.

## Acceptance areas for future implementation

- Unreadable and empty files are reported/quarantined without losing the
  collection run; non-UTF-8 text decodes correctly.
- Directory overlap is rejected before work starts.
- Unknown model-supplied IDs/parsers become explicit tool errors.
- Redaction and cleaning around chunk boundaries preserve valid provenance;
  placeholders are not split.
- Export is blocked until every active document passes the required stages and
  every chunk matches its clean-text span exactly.
- Trace records action rationales and usage, never keys or provider reasoning.
- A deterministic synthetic sample set with planted issues and an answer key
  demonstrates core quality; live-model evaluation remains separately authorized.

## Deferred decisions and future work

Choose generated enrichment strategy during its implementation. Decide whether
retrieval evaluation should select chunking strategies automatically only after
measuring results. OCR, contradiction detection, judge/conflict resolution, saved
review decisions, and router contracts remain future work.
