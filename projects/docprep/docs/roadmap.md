# Roadmap

## Current implementation

Phase 0–1 processing, typed tools, hand-written agent loop, in-process Router,
immutable bundle publication, samples/scorer and CLI/API/optional UI are
implemented and pass offline tests. The live acceptance test (AC21) passed once on
synthetic documents; see [evaluations](evaluations.md). The standalone checker
stays separate.

## Planned implementation phases

| Phase | Delivery |
| --- | --- |
| 0 | Typed models, settings loader, provider client/limits, tool registry, trace, workspace gate, sample generator/scorer, CLI/API/dashboard shell |
| 1 | Scan, Markdown/TXT/HTML/PDF extraction, cleaning with offsets, duplicate handling, quality/redaction checks, basic metadata, grounded chunking, export/report, end-to-end acceptance |
| 2 | Compare chunking strategies with a local embedder and saved questions; hit@5/MRR; optional Chroma |
| 3 | DOCX, CSV/JSON mapping, language/staleness, generated metadata, larger documents |
| 4 | Incremental manifests, resume, scale validation, additional dashboard views |

The approved delivery is Phases 0 and 1; full acceptance requires independent
offline PASS and the separately authorized AC21 run, not just implemented code.

Runtime inputs in Phase 1 are Markdown, TXT, HTML, and text-based PDFs. Later
formats may appear in generated sample datasets without being supported parsers.
Phase 2 model dependencies and downloads remain deferred.

## Acceptance areas under validation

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
review decisions remain future work. In-process quota counters do not coordinate
other clients; distributed routing is deferred.
