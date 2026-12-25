# Phase 0–1 acceptance and scoring

Status: offline tests pass, and the live acceptance test (AC21) passed on
2026-12-25. Both use synthetic documents. Neither measures quality on real
documents, nor retrieval quality.

## Live results

| | Run 1 (failed) | Run 2 (passed) |
| --- | --- | --- |
| Model | `google/gemma-4-26b-a4b-it:free` | `nvidia/nemotron-3.5-lightning:free` |
| Outcome | failed before the first tool call | `done`, published |
| Tool calls chosen by the model | 0 | 11, no errors |
| Precision / recall (14 checks) | none | 1.0 / 1.0 |
| Requests | 4 | 13 (2 lookups, 11 inferences) |
| Tokens reported | none | 50,672 |
| Paid spend | none reported | zero-price ceiling on every request |

Run 1 was rate limited (HTTP 429) on the only model it tried. Between the runs,
model failover, larger output limits, tool descriptions, compact tool results and
`next` recommendations were added.

A separate 10-request probe the same day got a valid tool call from Nemotron and
from `openai/gpt-oss-120b` on Groq. Three other free models were rate limited.

Groq also completed one full run the same day, through `docprep run` with
`--profile groq_free`: `openai/gpt-oss-120b`, `done`, published, precision and recall
1.0 / 1.0, 13 requests, 38,892 tokens, about 11 minutes (mostly waiting for the
8,000 tokens-per-minute quota). It made 12 tool calls. One had a mistyped document ID;
the tool returned an error and the model corrected it on the next call. It also answered
once in plain text and was asked to use a tool. Free use rests on the account owner's
statement, because Groq has no enforced zero-price limit.

A third passing run the same day went through the dashboard with OpenRouter first:
`nvidia/nemotron-3.5-lightning:free`, `done`, published, 1.0 / 1.0, 11 tool calls without
errors, 13 requests, 50,729 tokens, about 17 seconds.

How to read this:

- Three full runs passed (two OpenRouter, one Groq). That is too few to give a success rate.
- Tools return a `next` recommendation computed from document evidence, never from
  the answer key. In run 2 the model followed it at every step. The result shows
  reliable tool use with guidance, not independent planning.
- Free models and quotas change without notice.

Repeat it (at most 30 requests; needs approval):

```powershell
$env:DOCPREP_LIVE_SYNTHETIC_AUTHORIZED = "yes"
$env:DOCPREP_LIVE_PROFILES = "openrouter_free,groq_free"
$env:DOCPREP_LIVE_ENV_FILE = ".env"
$env:DOCPREP_LIVE_GROQ_FREE_TIER = "yes"   # only if your account is on the free tier
uv run pytest -q --run-live tests\test_live_acceptance.py
```

## Independent synthetic key

`docprep samples` creates 60 byte-deterministic inputs and a separate answer key.
ReportLab invariant metadata makes repeated PDF bytes reproducible. Clean
negatives and later-phase fixtures remain in the corpus; no runtime DOCX promise.
The key is authored independently of processing output and cannot be regenerated
from findings to manufacture acceptance.

For phase 1, E is the unique applicable `(source, check)` key set. P is the unique
observed set restricted to applicable check families, ignoring sources exclusively
in later phases but retaining clean negatives. TP=|E∩P|, FP=|P−E|, FN=|E−P|.
Precision=TP/(TP+FP), recall=TP/(TP+FN); zero denominators yield zero, not success.
Empty applicable keys report no_applicable_key. Per-problem recall is separate.
Repeated equivalent predictions count once; wrong source/action counts FP/FN.

Expected families: duplicate:dropped, boilerplate:kept, pii_email/pii_phone/
pii_card:redacted, secret:flagged, parser_choice/columns_detected/
encoding_repaired:kept, review:near_duplicate_borderline, quarantine:
needs_ocr/too_short/empty. Metrics are hygiene precision/recall, not hit@5/MRR.

## Offline evidence

Windows, Python 3.11.15: all tests pass, with the live test skipped; lint, format, type check,
build, catalog and link checks pass. Tests use fake HTTP with the installed router.
The scripted 60-document run also scores 1.0 / 1.0, but its fixed tool sequence is
not evidence about a real model.

Logs, diffs, traces and review verdicts are in the Git-ignored folders
`docs/plan/2026-12-25-docprep-phase1/` and `docs/plan/2026-12-25-docprep-live-ready/`.

The live test must keep its targets: `done`, published, precision and recall at
least 0.90, a replayable trace, at most 30 requests, and proof of free use for every
route that received an inference. Never substitute the scripted client.
