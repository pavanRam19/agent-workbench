# Phase 0–1 architecture

Implemented. Test and live results are in [evaluations.md](evaluations.md).

## Ownership and call flow

`api.run_hygiene` resolves disjoint directories, validates request settings,
acquires a single-writer lock and owns run logging/diagnostics. `agent.loop`
sends code-owned instructions and sanitized history to an injected `ChatClient`
or `llm.RoutedClient`. The model chooses actions; `tools.registry` validates
arguments/rationales; `tools.corpus_tools` passes only stage parameters into
`workspace.Workspace`. Deterministic code owns every invariant.

```text
API → agent loop → typed registry → workspace → pure processing / I/O edges
scan → parsed → cleaned → deduped → checked → chunked → export → finish
                  pre-redaction      final redacted
                  duplicate evidence  clean text
```

Workspace mutations invalidate current publication. Reparse resets downstream
artifacts and conservatively reverses collection-wide duplicate ownership.
Quarantined sources do not need retrieval stages, but their reasons need evidence.
Premature finish is recoverable; fatal provenance/publication integrity errors
cannot be turned into tool success.

## Module map

| Module/package under `src/docprep` | Contract |
| --- | --- |
| models/config/errors | Validated boundaries, explicit settings and failure classes |
| scan/parsing | Stable relative identity, original hashes, Unicode extraction and PDF boxes |
| cleaning/checks | Composed edit maps, boilerplate removal and shared privacy sanitizer |
| dedup/enrich | MinHash sketches/direct shingle evidence and code-made metadata |
| chunking | Contiguous token-bounded slicing and independent provenance validation |
| workspace | Stage/artifact ownership, reviews and duplicate invalidation |
| tools/agent | Typed tools, complete sanitized history and bounded public decision trace |
| llm/logging | Budgeted Router adaptation and separate allowed-field operational records |
| output/evaluation | Atomic immutable bundles and independent source/action set scoring |
| api/cli/dashboard/samples | Shared public run boundary, installed commands, UI queue and fixtures |
| agent/progress, dashboard_view | Sanitized display events, terminal lines, replay from saved traces, and dashboard view models |

## Source grounding

Offsets are half-open Python Unicode character indices, not bytes/tokens. Each
replacement maps to its whole original extracted interval; retained characters
map to their own interval. Deletions leave real evidence gaps. `MappedText.validate`
replays edits to detect mapping tampering. `validate_chunk` checks exact clean
slices, hashes, IDs, token counts, source identity, mapped spans and PDF rectangles.
PDF coordinates are top-left-origin points on 1-based pages.

Chunk text never contains generated text or inserted parent headings. Heading
paths are metadata. Near-duplicate represented sources have their own identities
and hashes without fabricated equivalent spans.

Duplicate search uses NFKC/lowercase/whitespace-normalized pre-redaction text,
128-permutation sketches and five-word shingles. Direct Jaccard is the final
keeper gate: a similarity chain is not equivalence. Keeper recommendation is
newest evidenced date, longest text, lexical path; filesystem mtime is irrelevant.
Uninspected/ambiguous near duplicates stay active with review.
An original-to-active-keeper ownership map prevents separately resolved AB/BC
groups from implicitly dropping A via C. Each inherited original is verified
directly against C; ambiguous originals are restored with review.

Both PDF parsers retain positional evidence; repeated marginal blocks across
pages can be removed as boilerplate while composed maps retain deletion gaps.
Rectangle and metadata evidence is copied into chunks, not shared with mutable
parser records. Validation also checks the selected/pinned policy hard limit.
HTML leaf blocks render descendants with explicit line-break and protected code
whitespace handling; bold/inline adjacency never invents separators. Saved UI
report, review and quarantine views follow the selected immutable generation on
every rerun, not just the initial read-button interaction.

## Publication

The writer validates sources/chunks and builds a complete output-local staging
bundle. Rename makes an immutable generation visible; atomic `current.json`
replacement commits publication. An orphan generation is not current. Readers
validate types/run identity/resolved containment and resolve once. Failures before
commit preserve prior success; API paths never silently refer to that success.
After commit, diagnostic errors explicitly report committed paths and warnings.
This is not distributed coordination or power-loss durability.

```text
output/current.json
output/exports/<run_id>/{chunks.jsonl,documents.jsonl,review.jsonl,report.json,
                        report.md,manifest.json,cleaned/,quarantine/}
output/runs/<run_id>.{json,log.jsonl}
output/.state/                 # staging only, no resume promise
```

Privacy and routing details belong to [operations](operations.md); worked
examples and extension guidance belong to [developer guide](developer-guide.md).
The standalone endpoint checker remains separate and does not validate this loop.
