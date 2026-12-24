# Intended architecture

This architecture is not implemented yet. It adapts the supplied RAG Data Hygiene
Agent plan to the name DocPrep and a project-local `src/docprep/` package.

## Collection workflow

A hand-written agent loop sends conversation history to an OpenAI-compatible
model. It selects collection-level tools for scan, parse, clean, deduplicate,
check, enrich, chunk, and export. Deterministic modules perform the bulk work.

A workspace holds document state and a checklist. Every non-quarantined document
must complete parse, clean, dedupe, check, and chunk before export. The agent may
choose tool order only within stage prerequisites; export cannot bypass the gate.

The intended Python boundary is `run_hygiene(RunRequest) -> RunResult`, shared by
a future Typer CLI and separate Streamlit dashboard. A future router integration
is deferred. Input/output records use Pydantic v2 models.

## Planned module map

Add modules as their implementations begin, not as empty scaffolding:

| Area under `src/docprep/` | Responsibility |
| --- | --- |
| `models.py`, `config.py`, `errors.py` | Typed boundaries, settings, explicit failure types |
| `agent/`, `tools/`, `llm.py`, `workspace.py` | Bounded loop, registry, providers, trace, stage gate |
| `scan.py`, `parsing/` | Discovery and text/HTML/PDF extraction with quality signals |
| `cleaning/`, `dedup/`, `checks/` | Offset-preserving edits, duplicate resolution, quality/redaction |
| `enrich/`, `chunking/` | Metadata, source-only chunks, span validation |
| `output/`, `evaluation/` | Exports, reports, sample scoring and later retrieval evaluation |
| `api.py`, `cli.py` | Planned external interfaces |

The future dashboard belongs under project-local `app/`; sample generation under
`scripts/`. They are deliberately absent in this foundation.

## Provenance and exports

- Originals are never modified. Writes go only under the configured output
  directory; input/output directories must be disjoint in both directions.
- Every source reference carries identity, SHA-256, location information, and
  exact extracted-text character spans. PDFs also carry page rectangles.
- Cleaning maintains an edit log and offset mapping. Export must validate
  `cleaned_text[chunk.clean_span.start:chunk.clean_span.end] == chunk.text`.
  A mismatch raises a provenance error and stops export.
- Chunk text remains source text. Model-generated summary/tags are separate
  metadata with `generated=True` and the producing model.
- Duplicate keep rules prefer the newest dated version, then the most complete
  clean text. The retained document preserves all represented sources.
- Ambiguous cases become structured review items; scanned PDFs become
  `needs_ocr` quarantine entries. No judge or saved review decisions exist in v1.

Planned output layout:

```text
<output_dir>/
  chunks.jsonl
  documents.jsonl
  review.jsonl
  report.md
  report.json
  cleaned/
  quarantine/
  runs/
  .state/             # Later incremental/resume support
```

Use project-local `outputs/` for local experiments; it is ignored by Git.
Any custom output location needs equivalent artifact/privacy handling.

## Defaults inherited from the source plan

- Chunking: 500 tokens, 50-token overlap, `cl100k_base`.
- Stable document IDs: first 16 SHA-256 hex characters of the input-relative
  POSIX path; chunk IDs append a four-digit index.
- Near duplicates: 128 MinHash permutations and five-word shingles; candidate
  threshold 0.80, automatic resolution at 0.90, review between those values.
- Quality: minimum 200 characters; scanned PDFs average fewer than 50 extracted
  characters per page; extraction failure signals include replacement ratio
  above 0.01 or alphabetic-word ratio below 0.5.
- Execution: maximum 30 steps, stop after three consecutive tool errors,
  HTTP timeout 20 seconds, and rate-limit retries honoring `Retry-After`.

These are design defaults, not enforced behaviors in the foundation.

## Trust boundaries

Document text, model outputs, and provider responses are untrusted. Document
instructions must not become application instructions. Validate tool names,
arguments, IDs, parser choices, and all exported spans.

Every tool's schema includes `why`; remove it before tool execution and display
it as an action rationale. Drop provider `reasoning` and `reasoning_content`
fields entirely; do not persist or display them.

Redact emails, phone numbers, secrets, and card-like numbers to `[EMAIL]`,
`[PHONE]`, `[SECRET]`, and `[CARD]`. Names are not redacted by the source spec.
Secrets are flagged, and API keys must never appear in reports or traces.
Redaction alone does not guarantee a document is safe to send externally:
authorize provider use and data handling explicitly.
