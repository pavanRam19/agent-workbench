# Operations and safety

## Permissions and budgets

API/CLI hosted permission defaults false and is per-run, not inferred from YAML.
Fallbacks cannot elevate it. A route named `free` is not billing proof.
OpenRouter discovery checks zero-priced tool-capable models and endpoints, then
constrains inference to zero ceilings with no provider fallback/plugins. Groq
requires explicit configured `free_eligible: true` after manual entitlement
verification. Paid/unknown routes are refused. Local endpoints must resolve to
configured loopback hostnames and existing model IDs; no pulls/startup happen.

The in-process LiteLLM adapter uses one deployment per attempt, zero requested
SDK/Router retries and an owned no-proxy, no-redirect HTTP client. The pinned SDK
also has compatibility passes: a wire gate refuses any hidden second send,
changed history, method or destination before it reaches the network. The outer
router switches model, then provider. Every actual discovery, retry and inference
send consumes the same total budget.

Failover rules:

- `free_models` lists preferred OpenRouter models in order. Each is rechecked as
  free and tool-capable just before first use. A working model is kept.
- A rate-limited model rests for at least 30 seconds, other failures for 120. At
  most four models are tried per model call.
- An account-wide OpenRouter limit skips its other models and moves to the next
  route. The provider's own `Retry-After` is honored.
- Quota waits never exceed the profile's `max_quota_wait` (65 seconds for the
  hosted free profiles, 20 otherwise).

`timeout` and `max_output_tokens` are set per profile. Optional reasoning is turned
off when the model and its endpoint support that, because it shares the output
limit. Truncated or empty replies count as failures.

Configured RPM/TPM/RPD share quota buckets across profiles. Counters are per-job and
cannot coordinate other clients/processes or certify real account entitlement.
Conservative token reservation may refuse a request early rather than overspend.
Failed inference attempts keep their full reservation; returned `actual_tokens` are
recorded separately from admitted `tokens`. Unknown usage is not fabricated.

No extra final model request occurs on budget exhaustion. Max steps defaults 30;
three consecutive tool errors stop the loop. No partial retrieval export or
resume guarantee. Keys are looked up at run time in the process environment, then in
a file selected with `--env-file`. `.env` is never searched for. Never display keys.
LiteLLM imports are forced to PRODUCTION mode to disable its DEV dotenv loader;
local cost maps and disabled telemetry are set before import. Permission and
credential preflight occurs locally before discovery. Hosted endpoint scheme,
origin, credentials, port and path are validated, as are normalized local cloud
shortcuts. A local forwarding service itself is not independently certified.

## Privacy and trace

Raw extraction and pre-redaction duplicate evidence stay in memory locally.
Previews are sanitized before formal check. The same sanitizer covers metadata,
rationales, persisted results and configured opaque credentials. Provider
reasoning fields are discarded at adaptation, not redacted and retained.
Known serializer warnings and warnings originating in provider libraries are
captured around synchronous inference **and discovery** (LiteLLM's background
logging job is discarded, since it would run after this protection ends), including imports and
serialization. Only a controlled code/count survives. Unrelated application
warnings raised during the invocation are forwarded with their original
category/location after restoring the caller's warning policy; embedding
handlers remain unchanged. This boundary is not a general confidentiality guarantee.
Document instructions remain quoted tool data, never application instructions.
Names are not generally redacted; redaction does not establish confidentiality.

Raw quarantine copying is explicit opt-in and the documented sensitive-original
exception. Default exports contain only reasons/fingerprints. Protect output
directories and retained successful generations; automatic retention is deferred.

## Live progress

The dashboard and `docprep run` show queries, responses, tool calls, tool results,
quota waits and model switches as they happen. Embedding code can pass `on_progress` to
`run_hygiene`. Progress passes through the same sanitizer as the trace. A failing
display adds `event_callback_failed` and never changes the run.

Progress is not stored. Replay rebuilds it from the validated trace, so quota waits and
model switches do not appear there. A long pause on a Groq run is normally a quota wait.

## Logging

Operational log: `runs/<run_id>.log.jsonl`; public decision trace:
`runs/<run_id>.json`. Follow run ID → step/tool to correlate without duplicating
messages. Allowed operational fields include UTC timestamp, level, run ID,
step/tool/stage, document ID, provider/model, attempt, duration, counts/usage and
safe error code/type. No raw exceptions, document bodies, URLs/headers or prompts.
String labels pass the shared privacy sanitizer: recognizable unconfigured
credentials as well as configured opaque secrets are rejected from both JSONL
and stderr, not accepted merely because their characters resemble an identifier.
Generated run IDs have a word-character prefix. Card matching requires a complete
standalone numeric token rather than consuming the numeric prefix of an
alphanumeric hash/UUID; genuine PANs still redact. This avoids corrupting
immutable pointer/trace identities without exempting arbitrary private labels.

INFO events: run_started/run_finished, tool_completed, provider_attempt,
provider_retry/provider_fallback/quota_wait, publication_committed.
Tool failures use stable tool_failed events; diagnostics identify corrective work.
There is no per-chunk INFO explosion. Default rotation is 2 MiB plus two backups.
Each run owns/closes its handlers and leaves root/embedding handlers alone.
Sink failure emits nonrecursive `operational_log_sink_failed` to stderr and is
reported in result diagnostics. Trace sink failure similarly reports its code.
After publication these warnings do not hide committed outputs, but a failed
required live trace cannot satisfy AC21.

The typed `RunResult.acceptance` manifest records requested/resolved provider and
model IDs, configured entitlements and policy verification, logical model
invocations, every actual send/attempt, reported token usage, conservative
reservation, unknown-usage attempt counts, outcome and filtered diagnostics.
`actual_tokens` sums reported complete usage, not unknowable failed-attempt
usage; null means none was reported. An injected fake is not live acceptance.
Saved traces retain sanitized pre-request histories and public arguments/results.
Replay validates schema, identities, ordering, correlation and bounded records;
it displays evidence and never executes saved tools.

## Troubleshooting

| Safe code / situation | Action |
| --- | --- |
| configuration_or_path_refused | Check explicit profile/preset and both-direction directory containment |
| prerequisite_or_selection | Follow tool schema; parse/clean/dedupe/check before chunk |
| bad parser | Select pdfplumber or pdfium; inspect quality first |
| missing_work_or_current_publication | Finish all active stages and export the current state |
| budget_exhausted | Inspect outstanding work; get new authorization before any live retry |
| route_unavailable | Inspect each acceptance attempt's safe error_code; exhausted routes alone do not prove a provider outage |
| authentication_failed / provider_rejected | Check credentials/account access or selected request/model support locally; never log raw responses |
| rate_limited | This model is busy; the router already tried others. Run `docprep probe` later |
| account_rate_limited | The OpenRouter account limit is used up. Use `--fallback groq_free` or wait for the reset |
| all_free_models_cooling / no_free_tool_endpoint | No listed free model is usable now. Run `docprep probe`, then adjust `free_models` |
| output_limit_reached / empty_response | Raise the profile's `max_output_tokens` or choose another model |
| timeout / connection_failed / provider_unavailable | Check reachability/model availability; do not infer a billing or authentication failure |
| invalid_response / provider_failure | Inspect safe attempt diagnostics and offline regressions; unknown failures are not mislabeled as outages |
| hidden_send_or_history_rewrite_refused | SDK attempted an unadmitted send or changed history; do not bypass the wire gate |
| integrity_failed | Stop; inspect source mutation/map/chunk evidence tests, never suppress the failure |
| filesystem_failed | Inspect disk permissions/capacity and output-local staging paths |
| output_writer_busy | Inspect active job/abandoned lock manually; do not start another writer |
| trace/log sink failure | Check disk; distinguish committed bundle from uncommitted work |
| missing offline tokenizer | Provision trusted local cl100k_base cache separately; no implicit download |

Failed attempts retain a controlled cause in both their acceptance record and
operational retry/fallback event. No raw exception text or provider body is stored.
Earlier runs with null attempt codes cannot be retroactively diagnosed from the
generic `route_unavailable` result; a new live attempt needs renewed authorization.

Reparse and text changes invalidate artifacts and duplicate decisions. Successful
bundles are immutable. A rebuilt export within a run uses a new `-v<version>`
generation; the pointer and manifest identify that exact generation. A source
byte mutation still refuses publication rather than changing the scan fingerprint.
Before every source read, code resolves containment again and hashes a byte
snapshot. PDF parsers consume that snapshot rather than reopening an alias.
Mandatory empty/needs_ocr quarantine cannot be disabled with optional quality
settings. Replacement/alphabetic-word thresholds remain configured signals,
not claims of universal PDF correctness; fallback records comparative evidence.
Reparse conservatively reopens all duplicate ownership. Every inherited original
must match the final keeper directly, or it is restored and retained for review.
