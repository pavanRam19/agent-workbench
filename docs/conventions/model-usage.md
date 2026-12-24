# Model and token usage

Tokens are spent in three places, each with its own controls. Measure total
usage, not just the size of one request.

| Where | Paid as | Main controls |
| --- | --- | --- |
| Copilot development loop | GitHub AI Credits | Model and effort per role, lean context, budgets |
| Project runtime calls | Provider API charges | Model per task, prompt caching, output limits, per-run caps |
| Tests and evaluations | Provider API charges | Mocks, replay, caches, deterministic checks first |

## Copilot development loop

- Use a strong model for planning, a mid-tier coding model for implementation,
  and a lighter model for evaluation and lookups. Raise reasoning effort only
  where it changes outcomes.
- Keep context lean: short global instructions, scoped project instructions,
  minimal `tools` per agent, long recipes in skills, and index-first navigation
  (see [documentation](documentation.md#indexes-and-navigation)).
- Bound command output (`pytest -q --tb=short`); write long logs to the task plan
  folder and read the tail.
- Subagents keep the main chat small but make their own model calls; delegate
  only substantial, separable work.
- Check `/context` and `/usage`; use `/compact` or a new chat for unrelated work.
- Set an AI Credits budget with "stop usage when budget limit is reached".

## Project runtime

1. **Choose by measurement.** Build a small eval set, get a baseline, then use
   the lightest model and effort that meets the bar on held-out cases. Read model
   IDs, effort, and limits from project configuration, not hard-coded strings.
2. **Static before routing.** Assign one model per task. Use fallback models for
   outages only. Consider learned routing only for high-volume, highly varied
   requests, after measuring that it pays for itself.
3. **Cache prefixes.** Order prompts stable to variable: tools, system prompt,
   examples, history, new input. Keep timestamps and IDs out of the prefix.
   Verify with the provider's cached-token usage fields.
4. **Limit output.** Reasoning tokens are billed as output. Set effort,
   verbosity, and max output tokens deliberately.
5. **Cap every run.** Enforce request, token, and cost limits in code and log
   input, output, cached tokens, and cost per run. Limits are often checked after
   a response, so one call can overshoot.
6. **Batch offline work** with provider batch APIs where latency allows.
7. **Prefer single-agent designs.** Multi-agent systems use many times the tokens
   of a single chat; use them only when measured quality justifies it.
8. **Cache responses carefully.** Exact-match caching suits repeatable,
   non-sensitive single-shot calls. Do not use semantic caching for agent or
   multi-turn traffic.

Local models (for example Ollama's OpenAI-compatible endpoint) suit fast,
free iteration. Set the context length explicitly, and confirm results on the
production model before relying on them.

## Tests and evaluations

Mocks and recorded cassettes cost nothing to rerun. Run deterministic checks
before judges, keep eval caches, and size samples deliberately. See
[testing](testing.md#evaluations).

## Record

Projects record model IDs, settings, token use, and cost per run in
`docs/evaluations.md`, and expected live costs in `project.json`
(`live_cost_notes`). Pull requests mention any live cost incurred.

Research: [token efficiency](../research/2026-12-24-token-efficiency.md).
