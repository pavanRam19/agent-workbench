# Developer learning path

1. Follow the [README offline run](../README.md#first-offline-run).
2. Read [architecture](architecture.md) for the stage graph and ownership.
3. Read the worked example below and `tests/test_processing.py`.
4. Read `tools/corpus_tools.py`, `agent/loop.py`, then [operations](operations.md).
5. Use fake clients and the extension workflow; never use live calls as unit tests.

## Glossary

- **Extracted text**: immutable parser output, the coordinate source.
- **Clean text**: deterministic edits/redactions, still mapped to extracted text.
- **Stage**: code-validated artifact completion, not an agent assertion.
- **Review**: retained unresolved source, not quarantine or a duplicate drop.
- **Bundle**: complete immutable export generation.
- **Pointer**: `current.json`, the publication commit point.
- **Trace**: public tool decisions/results, not hidden provider reasoning.

## A document through the pipeline

Create `a.md` containing a heading, useful synthetic paragraphs, a fenced code
block and `Contact jane@example.test`. Scan hashes original bytes and the POSIX
relative path (first 16 SHA-256 hex characters form the document ID). Markdown
decoding preserves the exact string; blocks carry heading paths and code spans.
Cleaning preserves code indentation. Exact/near duplicate comparisons use this
pre-redaction clean text, avoiding false equality from redaction.

Check replaces the email with `[EMAIL]`, records only safe coordinates/reason,
and marks checked. PII alone does not quarantine. Enrich derives title/date/
keywords without changing the text. Chunk uses 500/50 standard token policy by
default, keeps contiguous source slices and attaches heading metadata. Export
validates every chunk and original fingerprint before committing a bundle.

### Tiny coordinate example

```python
from docprep.cleaning.edits import MappedText
from docprep.checks.pii import redact

mapped, edits = redact(MappedText.original("Hi jane@example.test!"))
assert mapped.text == "Hi [EMAIL]!"
span = mapped.source_spans(3, 10)[0]
assert (span.start, span.end) == (3, 20)
mapped.validate()
```

All seven placeholder characters map to the complete original email interval.
The exclamation mark still maps to character 20. Removing boilerplate first
composes the map rather than pretending clean offsets equal extraction offsets.
PDF chunks additionally intersect positioned parser blocks; their boxes are
evidence, not precise table/multimodal extraction claims.

## Public interfaces

`run_hygiene(RunRequest, *, client=None, on_event=None) -> RunResult` is the shared
API. Pass a fake implementing `complete(messages, tools) -> Reply`. Tool calls
are `ToolCall(id, name, arguments)` with JSON arguments and nonempty `why`.
The registry derives schemas from Pydantic and returns actionable tool errors;
`ProvenanceError` propagates and terminates the run.

`ScriptedClient` demonstrates actual dispatch offline. It inspects flagged parser
quality/near groups and uses deterministic recommendations. It is not used by
the live test and cannot count as autonomous model acceptance.

`read_bundle(output)` validates the pointer and returns one immutable directory.
Do not re-resolve for each file, and do not guess paths from a previous run.
Callers should inspect outcome, published flag and publication diagnostics.

### Executable offline API and reader walkthrough

After provisioning the trusted local tokenizer cache, this uses no credentials:

```python
import json
from pathlib import Path
from docprep.api import run_hygiene
from docprep.agent.scripted import ScriptedClient
from docprep.models import RunRequest
from docprep.output.writer import read_bundle

source = Path("samples/walkthrough-inputs")
source.mkdir(parents=True, exist_ok=True)
(source / "a.md").write_text(
    "# Synthetic guidance\n\n" + "Useful source evidence. " * 100 + "\n\nContact jane@example.test",
    encoding="utf-8",
)
request = RunRequest(
    task="Prepare synthetic guidance", input_dir=source, output_dir=Path("outputs/walkthrough")
)
result = run_hygiene(request, client=ScriptedClient())
assert result.outcome == "done" and result.published
bundle = read_bundle(request.output_dir)  # resolve the pointer once
chunks = [
    json.loads(line) for line in (bundle / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
]
assert chunks and all(c["text"] for c in chunks)
assert "[EMAIL]" in "".join(c["text"] for c in chunks)
```

`tests/test_documentation_examples.py` executes this workflow in temporary
directories. Inspect `source.spans`, `clean_span` and `sha256` in a saved chunk:
its text is an exact clean slice, and the placeholder addresses the whole
original email interval. The reader never falls back to a prior run silently.

## Instructional extension example (not additional runtime support)

Add a local inspection tool by defining typed arguments, registering a handler
and testing validation. This does not add DOCX, OCR or generated enrichment:

```python
from docprep.tools.registry import Arguments, Registry

registry = Registry()
registry.register("inspect_policy", Arguments, lambda args: {"policy": "source-only"})
result = registry.execute("inspect_policy", '{"why":"Inspect supported policy"}')
assert result["ok"] is True
assert registry.execute("inspect_policy", "{}")["error"] == "invalid_arguments"
```

For a parser, return `Parsed(text, blocks, parser, observations, pages, quality)`.
Every block span must address exactly that `text`; PDF blocks need rectangles.
Add parser fixtures/quality tests first, then wire the validated parser choice,
reparse invalidation, docs and optional dependency notes. Never fabricate text
to repair a scanned PDF. Update registry argument options and stage tests for a
tool. Do not let handlers set stages from model-provided assertions.

## Development workflow

Use an ignored dated task spec and failing tests, implement the smallest change,
then run from `projects/docprep`:

```powershell
uv run pytest -q --tb=short tests/test_processing.py
uv run ruff format .
uv run ruff check . --fix
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
uv run pytest -q --tb=short
uv build
```

Record real command/exit/output evidence and obtain independent review. Do not
claim a skipped live test passed. Read [evaluations](evaluations.md) for scoring
denominators and [operations](operations.md) for troubleshooting.
