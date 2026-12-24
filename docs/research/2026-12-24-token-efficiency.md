# Using tokens efficiently in `agent-workbench`: model choice and other strategies

*Follow-on to the [builder–evaluator loop report](./2026-12-24-builder-evaluator-loop.md). Research date: 24 Dec 2026. Point-in-time research; recommendations are not adopted until reflected in the guides.*

## Executive summary

Tokens are spent in **three places**, and each needs different controls:

1. **The Copilot development loop** (planner, implementer and evaluator agents) uses GitHub AI Credits, which are now priced per token.
2. **Each project's runtime API calls**, made to Anthropic, OpenAI or a local model.
3. **Evals and tests.**

The biggest wins, in order:

1. **Assign a fixed model tier to each role** and measure before adding any dynamic routing.
2. **Keep the context lean.** Write short always-on instructions, enable only the tools a role needs, load skills on demand, keep terminal output short, and start fresh chats for unrelated work.
3. **Put stable content first in prompts so the provider caches it.** Cached reads cost about 0.05–0.1× normal input on Anthropic and OpenAI[^9][^13].
4. **Cap every run in code** with token, request and dollar limits, and log usage[^18].
5. **Make tests free.** Use mocks, record/replay cassettes and cached eval responses, and run deterministic checks before any LLM judge[^21][^22].

Two facts changed in 2026:

- Copilot now bills most plans in **AI Credits charged by token**, not premium requests[^1].
- **GitHub Models was retired on 30 July 2026**, so it is no longer a free prototyping tier[^27].

---

## 1. Where tokens are spent

```mermaid
graph LR
    subgraph A["A. Copilot dev loop (AI Credits)"]
        A1[Always-on instructions]
        A2[Agent + tool definitions]
        A3[Chat history + tool output]
        A4[Subagent calls]
    end
    subgraph B["B. Project runtime (provider API $)"]
        B1[System prompt + tools]
        B2[Retrieved context / history]
        B3[Reasoning + output tokens]
        B4[Retries / agent loops]
    end
    subgraph C["C. Tests and evals"]
        C1[Live tests]
        C2[Eval runs × repeats]
        C3[LLM-judge calls]
    end
    A -->|"right model per role, lean context"| S((Spend))
    B -->|"cache, cap, route, batch"| S
    C -->|"mock, replay, cache, judge only when needed"| S
```

**Two principles from the sources:**

- **Fewer tokens in one call does not always mean lower total cost.** Subagents keep the main chat lean but make their own model calls[^5]. Compacting or clearing context can break the prompt cache, forcing a re-write[^10][^14]. Measure the total.
- **Output and reasoning tokens are the expensive part.** Thinking and reasoning tokens are billed as output[^11][^14]. Lowering effort or verbosity often saves more than trimming input.

---

## 2. A — The Copilot development loop

### 2.1 How billing works now

- **AI Credits** (1 credit = $0.01) are charged per token and vary with the model, input/output, cached tokens and cache writes. An agent task can involve several model calls.

  | Plan | Credits per month |
  |---|---|
  | Pro | 1,500 |
  | Pro+ | 7,000 |
  | Max | 20,000 |
  | Business | 1,900 per seat, pooled |
  | Enterprise | 3,900 per seat, pooled |

  Inline completions are not credit-billed. Credits reset monthly and do not roll over[^1].
- **Premium-request multipliers are legacy** and apply only to some existing annual Pro/Pro+ subscribers. Example multipliers: Haiku 4.5 0.33×, Sonnet 4.6 9×, Opus 4.8 27×[^2].
- **Auto** routes requests and gives a 10% discount on paid plans. **Copilot Fusion** replaces Auto in VS Code where available: its Standard tier uses one model; High and Max add review calls. It is 30% off until **31 Dec 2026**[^3].
- **Where to see usage:**
  - Billing → **AI usage** (breakdown by model).
  - The VS Code status-bar Copilot icon.
  - `chat.subagents.showCreditUsage` for subagent spend.

  Set an **AI Credits budget of $0 with "Stop usage when budget limit is reached"** to prevent overage[^4].

### 2.2 Which model tier for which agent

GitHub's optimization guide recommends "strong planning followed by cheaper execution and cheaper focused subagents"[^4]. Applied to the three-agent loop from the earlier report:

| Role | Model tier | Reasoning effort | Why |
|---|---|---|---|
| **Planner** | Strong reasoning model | medium–high | Mistakes here multiply downstream. It runs once per task. |
| **Implementer** | Mid-tier coding model, or Fusion Standard | low–medium | Most tokens are spent here. Test output does much of the checking. |
| **Evaluator** (read-only) | Light or mid-tier; escalate for hard reviews | medium | It checks against a spec, a diff and logs, which is a well-bounded task. |
| Lookup/search subagents | Lightweight model, or don't delegate | low | Simple retrieval. |

Example frontmatter. The `model` field takes one model or an ordered fallback list; `model-policy: required` blocks falling back to another model; `reasoning-effort` is supported[^6]:

```yaml
---
name: evaluator
description: Skeptical read-only reviewer
model: ['<light-or-mid model ID>', '<fallback model ID>']
reasoning-effort: medium
tools: ['read', 'search']
---
```

```bash
copilot --agent=evaluator --model=<model-id> -p "Evaluate projects/<name>/docs/plan/<task>/"
copilot --model fusion --fusion-tier standard -p "..."
```

[^6][^7]

Things to keep in mind:

- **Model IDs and prices change often.** Use whatever your harness offers rather than hard-coding names. Keep model IDs in the agent files only, not in docs[^6].
- `SKILL.md` has **no `model` field**. Prompt-file `model:` works only in the Local harness, which is being removed in February 2027[^7].

### 2.3 Keeping context lean

| What uses context | How to keep it small |
|---|---|
| `.github/copilot-instructions.md` (sent with every request) | "Keep rules concise." Move specialized rules into `applyTo`-scoped files, which only load for matching paths[^8]. |
| Tool definitions | "Every enabled tool adds its definition to the prompt." Restrict each agent's `tools:` and disable unused MCP servers[^8]. |
| Skills | Load progressively: only name and description until the skill is used. Put long recipes in skills, not instructions[^8]. |
| Attached files and search results | Use `#file`/`@file` for files you know you need, and let the agent search for the rest. The workspace index is **not** sent with every request[^8]. |
| Terminal output | Use `pytest -q --tb=short`, run only the targeted tests, and write long logs to `projects/<name>/docs/plan/<task>/check.log` then read the tail. The CLI already moves output over 20 KiB into a temp file[^8]. |
| Long sessions | Check with `/context` and `/usage`, run `/compact`, and start a new chat for unrelated work. Auto-compaction runs at about 80% full; summaries can lose detail[^8]. |
| Subagents | They isolate context, but each one makes its own model calls[^5]. Delegate only substantial, separable work. |

**A side benefit of the earlier design:** the evaluator reads `spec.md`, `diff.patch` and `check.log` from the plan folder instead of re-running everything or re-reading the whole chat. That is a compact, cache-friendly handoff.

---

## 3. B — Token efficiency inside each project

### 3.1 Choosing a model: start simple, measure, then optimize

```mermaid
flowchart TD
    A[Define task + small eval set] --> B[Baseline: capable model]
    B --> C{Meets quality bar?}
    C -- no --> B2[Improve prompt/tools or stronger model]
    C -- yes --> D[Try smaller model / lower effort / lower verbosity]
    D --> E{Still meets bar on held-out set?}
    E -- yes --> D
    E -- no --> F[Lock lightest passing setting per task]
    F --> G{Request difficulty varies a lot AND volume is high?}
    G -- no --> H[Static per-task model + FallbackModel for outages]
    G -- yes --> I[Consider router/cascade; re-evaluate cost incl. router]
```

- OpenAI: keep the "lightest setting that meets your quality bar," validated on representative and held-out examples[^15].
- Anthropic's late-2026 lineup: **Haiku 5.5** for high-volume classification and routing, **Sonnet 5.6** for balance, **Opus 5.6** for long agentic work. Its own research system used an Opus lead agent with Sonnet subagents[^12].
- **Routing research:**
  - FrugalGPT reports up to 98% cost savings in its experiments[^16].
  - RouteLLM reports up to 85% savings at 95% of GPT-4 quality on its benchmarks; it routes using only the last message[^16].
  - These are benchmark results, not guarantees. **Start with a static model per task.** Add routing only when request difficulty varies widely and the savings outweigh the cost of the router and its evals[^16].
- **Fallback is not routing.** `FallbackModel` and LiteLLM `fallbacks` handle outages; they don't choose a model by difficulty[^17][^18].
- **Multi-agent designs are expensive.** Anthropic measured agents at about 4× the tokens of a chat, and multi-agent systems at about 15×[^12]. Use multiple agents only when the quality gain justifies it.

### 3.2 Prompt caching, the largest input saving

Anthropic and OpenAI side by side:

| | Anthropic | OpenAI |
|---|---|---|
| How to enable | Explicit `cache_control` breakpoints (up to 4). Automatic mode is opt-in. | Automatic on supported models. |
| Minimum prefix | 512 tokens on current Claude models; shorter is silently not cached | 1,024 tokens (GPT-5.6+) |
| How long it lasts | 5 min, refreshed on use, or `ttl: "1h"` | 30 min minimum, or 12 h (GPT-5.6+) |
| Write cost | 1.25× (5 min) / 2× (1 h) | 1.25× / 2.5× |
| Read cost | 0.1×; 0.05× on Opus/Sonnet 5.6 | ~0.1×; 0.05× on some models |
| Check it's working | `usage.cache_read_input_tokens` | `usage.input_tokens_details.cached_tokens` |

[^9][^13]

**Rules for both:** order the prompt from stable to variable: tools → system prompt → examples → conversation history → new user input. Don't put timestamps, IDs or shuffled tool lists in the prefix. Changing tools, the system prompt or thinking/effort settings invalidates what follows in the cached prefix[^10][^13].

```python
response = client.messages.create(
    model=MODEL,               # from project config, not hard-coded
    max_tokens=512,
    system=[{"type": "text", "text": policy,   # ≥512 tokens, stable
             "cache_control": {"type": "ephemeral"}}],
    messages=[{"role": "user", "content": question}],
)
log.info("usage=%s", response.usage)  # cache_creation_input_tokens vs cache_read_input_tokens
```

[^9]

### 3.3 Other per-call controls

| Control | Anthropic | OpenAI |
|---|---|---|
| Reasoning depth | `output_config.effort` / adaptive thinking. `budget_tokens` is deprecated and rejected on 4.7+. Thinking counts as output and toward `max_tokens`. | `reasoning.effort` (allowed values vary by model); `text.verbosity`. Reasoning tokens are billed as output. |
| Output cap | `max_tokens` (per call; server tools can make several calls) | `max_output_tokens`. Set too low, it can return an incomplete answer. |
| Count before sending | `messages.count_tokens` (an estimate) | `responses.input_tokens.count` (exact); `tiktoken` for quick local estimates |
| Bulk / offline jobs | Message Batches: 50% off, results within 24 h; stacks with caching | Batch: 50% off, 24 h. Background mode (`2h`/`8h`): 30–40% off. Flex is being wound down. "Fast" costs *more*. |
| Long conversations | Context editing (beta): clear old tool results or thinking. Memory tool: your app stores the data. | `previous_response_id` re-bills the whole chain as input. Compaction (`/responses/compact`, `context_management`). |
| Many tools | Tool search: loads definitions on demand, "typically >85%" smaller. Programmatic tool calling filters intermediate results. | — |
| Fewer retries | — | Structured Outputs enforce the schema; you still need semantic validation. |

[^10][^11][^14][^15]

Anthropic's context-engineering guidance, in one line: use the "smallest possible set of high-signal tokens." Retrieve information just in time, compact long histories, keep structured notes outside the context window, and have subagents return condensed findings[^10].

### 3.4 Budgets and observability, enforced in code

Use pydantic-ai `UsageLimits`, which covers requests, tool calls, input/output/total tokens and dollar cost. Read `result.usage` (tokens and `cost`)[^18]:

```python
from pydantic_ai import Agent
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.usage import UsageLimits

agent = Agent(FallbackModel(settings.primary_model, settings.fallback_model))
result = agent.run_sync(
    prompt,
    usage_limits=UsageLimits(request_limit=5, total_tokens_limit=10_000),
)
u = result.usage
log.info("in=%s out=%s usd=%s", u.input_tokens, u.output_tokens, u.cost)
```

Limitations of these limits:

- Limits are checked **after each response**, so a single call can overshoot.
- `cost` can be `None`.
- Failed and limit-exceeded runs need separate logging[^18].

LiteLLM `Router` adds aliases and fallbacks, `completion_cost()` and `token_counter()` (an estimate). Its proxy offers monthly USD `max_budget`, but this is not a strict ceiling under concurrent requests. Its disk cache backend has been removed[^17].

For observability, follow the OpenTelemetry GenAI conventions (`gen_ai.usage.input_tokens` / `output_tokens`; still in development status). Logfire works natively with pydantic-ai; Langfuse and Phoenix also track cost[^19].

**Response caching:**
- **Exact-match caching** is fine for repeatable, non-sensitive, single-shot requests.
- **Semantic caching** can return stale or wrong answers or leak across users. LiteLLM advises against it for multi-turn agent traffic[^19].

### 3.5 Local models for development loops

Ollama runs natively on Windows, with an OpenAI-compatible API at `localhost:11434/v1`, tool calling and JSON-schema output. pydantic-ai (`OllamaModel`/`OllamaProvider`), LiteLLM (`ollama_chat/…`) and LangChain (`ChatOllama`) all support it. The VS Code Ollama extension adds local models to the chat model picker[^24][^25].

Caveats:
- **Set `num_ctx` explicitly and verify it.** Ollama's own docs disagree on the default (2k vs 4k–256k depending on VRAM). Agent work needs about 64k context, and a 64k context can need around 23 GB of VRAM[^24].
- **Local passes don't prove production behavior.** Run representative tests against the production model before release[^24].
- A `:cloud` model tag is **not** local inference[^24].

**GitHub Models is retired (30 Jul 2026).** Microsoft points to Foundry Models (Azure-billed) as the replacement[^27].

---

## 4. C — Tests and evals without wasted spend

| Layer | Cost | How |
|---|---|---|
| Unit tests | **$0** | Mocks (`TestModel`, `FunctionModel`). Live tests marked and skipped by default (see the earlier report). |
| Integration replay | **$0 after recording once** | VCR.py / pytest-recording with `record_mode="none"`. **Add `body` to `match_on`**, because LLM POST requests otherwise all match the same cassette. Scrub auth headers, prompts and sensitive data[^22]. |
| Deterministic eval checks | $ model calls only | Exact match, schema, regex and tool-call assertions. Only call the judge when these pass[^21]. |
| LLM judge | $ judge calls | A cheaper judge model, **calibrated against your own labels**. A study of two mini judges found pairwise preferences flipped about 13.6% of the time, so swap answer order and allow ties[^21]. |
| Eval re-runs | Low with caching | promptfoo caches by default (14-day TTL; persist `~/.promptfoo/cache` in CI). Smoke-test with `--filter-first-n` or `--filter-sample`; rerun only failures with `--filter-failing`[^20]. DeepEval: `-c` cache. Inspect: `--limit`, `--cache`, `--cost-limit` (but its built-in graders bypass the cache)[^21]. |
| Sample size | Avoid running too many | Report paired differences with confidence intervals. 100 cases give about ±9.8 percentage points (95% CI); 400 give about ±4.9. Use a pilot run to size A/B comparisons[^23]. |

Pick the judge model separately from the model under test. In promptfoo:

```yaml
defaultTest:
  options:
    provider: <cheap-judge-model>
```

[^20]

---

## 5. Proposed changes to the repo (not yet applied)

| File | Change |
|---|---|
| `.github/copilot-instructions.md` | Add: *"Keep command output bounded (quiet/short tracebacks, targeted tests); write long logs to the task's plan folder and read the tail. Mention live model, token, or cost impact in plans and PRs."* |
| `.github/agents/*.agent.md` (when created) | `model:` list + `reasoning-effort:` per role as in §2.2. Keep `tools:` minimal per role. |
| `docs/repository-guide.md` → new "Model and token usage" section | Explain the three spending surfaces. Default to a static model per task, chosen by measurement. Require caching-friendly prompt order, per-run `UsageLimits` (or an equivalent), and usage logging. Ban semantic caching for agent traffic. Set Copilot AI Credits budgets. Note that local models are for fast iteration only. |
| `docs/project-guide.md` → `evaluations.md` row | Also record: model IDs and settings (effort, max tokens), token/cost per run, judge model and its calibration, sample size and CI. |
| Project template (README) | Read model IDs, effort and limits from config/`.env` (placeholders in `.env.example`), not hard-coded. Document expected cost per run. |
| CI (`live-evals` job) | Keep the provider-side spend cap, the per-run `--cost-limit` or `UsageLimits`, and a persisted eval cache. |

---

## 6. Quick-reference checklist

**Copilot loop**
- [ ] Each role has a pinned model tier and effort level.
- [ ] Each agent has a minimal `tools:` list.
- [ ] Global instructions stay short; skills hold the long recipes.
- [ ] Terminal output is bounded; logs go to the plan folder.
- [ ] `/context` checked; `/compact` run or a new chat started when needed.
- [ ] AI Credits budget set with hard stop.

**Project runtime**
- [ ] Model is chosen by eval: lightest model that passes.
- [ ] Prompts are ordered stable-first and caching is verified via the `usage` fields.
- [ ] `max_tokens`, effort and verbosity are set deliberately.
- [ ] `UsageLimits` plus usage and cost logging are in place.
- [ ] Batch is used for offline jobs; fallback is used for outages only.

**Evals**
- [ ] Unit tests are mocked.
- [ ] Cassettes match on `body`.
- [ ] Deterministic checks run before the judge.
- [ ] Judge is cheap and calibrated.
- [ ] Eval cache is persisted.
- [ ] Sample size is justified.

---

## Confidence assessment

- **High:**
  - API mechanics (caching rules and prices, batch discounts, reasoning tokens billed as output, `previous_response_id` re-billing).
  - pydantic-ai `UsageLimits`/`FallbackModel` behavior, LiteLLM caveats, VCR `match_on` defaults, promptfoo caching.
  
  These come from official docs and source pinned to specific commits.
- **Medium (fast-moving):**
  - Copilot billing: AI Credits, plan allowances, Fusion's 30% discount ending 31 Dec 2026, legacy multipliers.
  - Exact model names and lineups.
  - Copilot agent fields `model-policy` and `reasoning-effort`.
  
  These are as of 24 Dec 2026 and change often, so check your own plan and picker.
- **Inferred (my recommendations):**
  - The model tier for each agent role (in line with GitHub's guidance[^4] and Anthropic's lead/subagent pattern[^12]).
  - Treating plan-folder files as a compact handoff.
  - The proposed repo changes in §5.
- **Benchmark caveats:** FrugalGPT, RouteLLM, the judge-flip rate and Anthropic's 4×/15× token figures come from specific studies and won't transfer exactly to these projects.
- **Assumptions:** Python-first projects, Anthropic and/or OpenAI as providers, VS Code's Copilot harness.

---

## Footnotes

[^1]: [GitHub — Copilot individual billing (AI Credits)](https://docs.github.com/en/copilot/concepts/billing-and-usage/individuals/billing); [models and pricing](https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing); [plans](https://docs.github.com/en/copilot/get-started/plans); [org billing](https://docs.github.com/en/copilot/concepts/billing-and-usage/organizations-and-enterprises/billing).
[^2]: [Legacy model multipliers for annual plans](https://docs.github.com/en/copilot/reference/copilot-billing/request-based-billing-legacy/model-multipliers-for-annual-plans); [legacy Copilot requests](https://docs.github.com/en/copilot/reference/copilot-billing/request-based-billing-legacy/copilot-requests).
[^3]: [Auto model selection](https://docs.github.com/en/copilot/concepts/models/auto-model-selection); [VS Code automatic model selection](https://code.visualstudio.com/docs/agent-customization/automatic-model-selection); [Copilot Fusion](https://docs.github.com/en/copilot/concepts/models/copilot-fusion).
[^4]: [Monitor AI usage](https://docs.github.com/en/copilot/how-tos/manage-and-track-spending/monitor-ai-usage); [Optimize AI usage](https://docs.github.com/en/copilot/tutorials/optimize-ai-usage); [pricing and budgets](https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing).
[^5]: [VS Code subagents](https://code.visualstudio.com/docs/agents/run/subagents) — own context; separate model requests; `chat.subagents.showCreditUsage`.
[^6]: [VS Code custom agent file reference — model preferences](https://code.visualstudio.com/docs/agents/reference/custom-agent-file-reference#_model-preferences).
[^7]: [CLI choose a model](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/choose-a-model); [VS Code thinking effort](https://code.visualstudio.com/docs/agent-customization/language-models#_configure-thinking-effort-and-context-size); [prompt files](https://code.visualstudio.com/docs/agent-customization/prompt-files); [skills reference](https://code.visualstudio.com/docs/agents/reference/agent-skills-reference).
[^8]: [GitHub — context management](https://docs.github.com/en/copilot/concepts/prompting-and-context/context-management); [VS Code custom instructions](https://code.visualstudio.com/docs/agent-customization/custom-instructions); [VS Code tools](https://code.visualstudio.com/docs/agents/concepts/tools); [VS Code context](https://code.visualstudio.com/docs/agents/concepts/context); [agent skills](https://code.visualstudio.com/docs/agent-customization/agent-skills); [awesome-copilot CLI context guide:451-460, 565-580](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/website/src/content/docs/learning-hub/cli-for-beginners/02-context-and-conversations.md#L451-L460).
[^9]: [Anthropic prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) — limitations, pricing, tracking cache performance.
[^10]: [Anthropic — Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents); [cache invalidation](https://platform.claude.com/docs/en/build-with-claude/prompt-caching#what-invalidates-the-cache); [context editing](https://platform.claude.com/docs/en/build-with-claude/context-editing); [memory tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool); [tool search](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool); [programmatic tool calling](https://platform.claude.com/docs/en/agents-and-tools/tool-use/programmatic-tool-calling).
[^11]: [Anthropic token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting); [batch processing](https://platform.claude.com/docs/en/build-with-claude/batch-processing); [effort](https://platform.claude.com/docs/en/build-with-claude/effort); [extended thinking](https://platform.claude.com/docs/en/build-with-claude/extended-thinking); [anthropic-sdk-python message_create_params.py:35-40](https://github.com/anthropics/anthropic-sdk-python/blob/d95e7cfb36b3e0096bb969283ec6e069e849c8b1/src/anthropic/types/message_create_params.py#L35-L40).
[^12]: [Anthropic models overview](https://platform.claude.com/docs/en/models/overview); [Building effective agents (routing)](https://www.anthropic.com/engineering/building-effective-agents); [Multi-agent research system (~4× / ~15× tokens vs chat)](https://www.anthropic.com/engineering/built-multi-agent-research-system).
[^13]: [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching) — minimum, retention/pricing, cache keys.
[^14]: [OpenAI reasoning](https://developers.openai.com/api/docs/guides/reasoning#controlling-costs); [conversation state](https://developers.openai.com/api/docs/guides/conversation-state); [compaction](https://developers.openai.com/api/docs/guides/compaction); [Batch](https://developers.openai.com/api/docs/guides/batch); [Flex](https://developers.openai.com/api/docs/guides/flex-processing); [Fast mode](https://developers.openai.com/api/docs/guides/fast-mode); [Background](https://developers.openai.com/api/docs/guides/background); [token counting](https://developers.openai.com/api/docs/guides/token-counting).
[^15]: [OpenAI model selection](https://developers.openai.com/api/docs/guides/model-selection); [model optimization (self-serve fine-tuning shut down 15 Dec 2026)](https://developers.openai.com/api/docs/guides/model-optimization); [cost optimization](https://developers.openai.com/api/docs/guides/cost-optimization); [latency optimization](https://developers.openai.com/api/docs/guides/latency-optimization); [structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs); [openai-python structured_outputs.py:8-30](https://github.com/openai/openai-python/blob/3e432ed070623e8b2ea7e131d06b297ca0d36b73/examples/responses/structured_outputs.py#L8-L30).
[^16]: [FrugalGPT arXiv 2305.05176](https://arxiv.org/abs/2305.05176); [RouteLLM arXiv 2406.18665](https://arxiv.org/abs/2406.18665); [lm-sys/RouteLLM README.md:9-14](https://github.com/lm-sys/RouteLLM/blob/0b64fdafe049e596a3f5657c219329f24af24198/README.md#L9-L14); [routellm/controller.py:103-111](https://github.com/lm-sys/RouteLLM/blob/0b64fdafe049e596a3f5657c219329f24af24198/routellm/controller.py#L103-L111).
[^17]: [BerriAI/litellm router.py:57-93](https://github.com/BerriAI/litellm/blob/08df8703e910b7f12c4cf5130b65faaab8f69f3b/litellm/router.py#L57-L93); [cost/entry.py:372-377](https://github.com/BerriAI/litellm/blob/08df8703e910b7f12c4cf5130b65faaab8f69f3b/litellm/cost/entry.py#L372-L377); [caching.py:723-726 (disk removed)](https://github.com/BerriAI/litellm/blob/08df8703e910b7f12c4cf5130b65faaab8f69f3b/litellm/caching/caching.py#L723-L726); [LiteLLM token usage](https://docs.litellm.ai/docs/completion/token_usage); [budgets](https://docs.litellm.ai/docs/proxy/budgets).
[^18]: [pydantic-ai usage.py:559-624 (UsageLimits)](https://github.com/pydantic/pydantic-ai/blob/579fd6f966e470249c1a68bc4a12d94c38f9178c/pydantic_ai_slim/pydantic_ai/usage.py#L559-L624); [usage.py:706-739 (limit checks)](https://github.com/pydantic/pydantic-ai/blob/579fd6f966e470249c1a68bc4a12d94c38f9178c/pydantic_ai_slim/pydantic_ai/usage.py#L706-L739); [models/fallback.py:87-147](https://github.com/pydantic/pydantic-ai/blob/579fd6f966e470249c1a68bc4a12d94c38f9178c/pydantic_ai_slim/pydantic_ai/models/fallback.py#L87-L147); [run.py:1470-1473](https://github.com/pydantic/pydantic-ai/blob/579fd6f966e470249c1a68bc4a12d94c38f9178c/pydantic_ai_slim/pydantic_ai/run.py#L1470-L1473).
[^19]: [OTel GenAI registry README.md:175-178, 691-712](https://github.com/open-telemetry/semantic-conventions-genai/blob/984cd33869dc48a0121705af82e74f4a49915ac6/docs/gen-ai/registry/README.md#L691-L712); [Logfire + pydantic-ai](https://pydantic.dev/docs/logfire/integrations/llms/pydantic-ai/); [Langfuse cost tracking](https://langfuse.com/docs/observability/features/token-and-cost-tracking); [Phoenix cost tracking](https://arize.com/docs/phoenix/tracing/how-to-tracing/cost-tracking); [LiteLLM semantic caching caveat](https://docs.litellm.ai/docs/proxy/caching_semantic).
[^20]: [promptfoo caching.md:21-23, 49-62, 81-94](https://github.com/promptfoo/promptfoo/blob/48d7fa5a499cc085656485c9461fc1e28ec352ba/site/docs/configuration/caching.md#L81-L94); [promptfoo CLI](https://www.promptfoo.dev/docs/usage/command-line/); [promptfoo config guide](https://www.promptfoo.dev/docs/configuration/guide/).
[^21]: [DeepEval metrics](https://deepeval.com/docs/metrics-answer-relevancy); [DeepEval cache flags](https://deepeval.com/docs/evaluation-flags-and-configs); [Pydantic Evals LLMJudge](https://pydantic.dev/docs/ai/evals/evaluators/llm-judge/); [Inspect options](https://inspect.aisi.org.uk/options.html); [Inspect caching](https://inspect.aisi.org.uk/caching.html); [Inspect model-graded](https://inspect.aisi.org.uk/model-graded.html); [Inspect limits](https://inspect.aisi.org.uk/setting-limits.html); [small-judge pairwise flip study](https://arxiv.org/html/2606.13685v1).
[^22]: [vcrpy configuration.rst:31-53 (match_on defaults)](https://github.com/kevin1024/vcrpy/blob/e2e034f937d99499b53de083b8b1734be1d1b221/docs/configuration.rst#L31-L53); [VCR record modes](https://vcrpy.readthedocs.io/en/latest/usage.html); [VCR filtering](https://vcrpy.readthedocs.io/en/latest/advanced.html).
[^23]: [Anthropic — A statistical approach to model evaluations](https://www.anthropic.com/research/statistical-approach-to-model-evals).
[^24]: [Ollama Windows](https://docs.ollama.com/windows); [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility); [tool calling](https://docs.ollama.com/capabilities/tool-calling); [structured outputs](https://docs.ollama.com/capabilities/structured-outputs); [context length](https://docs.ollama.com/context-length); [Modelfile](https://docs.ollama.com/modelfile); [FAQ](https://docs.ollama.com/faq); [Ollama launch blog (VRAM example)](https://ollama.com/blog/launch).
[^25]: [pydantic-ai Ollama docs](https://pydantic.dev/docs/ai/models/ollama/); [pinned docs/models/ollama.md:50-68](https://github.com/pydantic/pydantic-ai/blob/579fd6f966e470249c1a68bc4a12d94c38f9178c/docs/models/ollama.md#L50-L68); [LiteLLM Ollama](https://docs.litellm.ai/docs/providers/ollama); [LangChain ChatOllama](https://docs.langchain.com/oss/python/integrations/chat/ollama); [VS Code model providers](https://code.visualstudio.com/docs/agent-customization/model-providers).
[^26]: Companion report: [Builder–evaluator loop](./2026-12-24-builder-evaluator-loop.md) (agents, plan-folder handoff, test stack).
[^27]: [GitHub Models (retired 30 Jul 2026)](https://docs.github.com/en/github-models); [historical limits table](https://github.com/github/docs/blob/4834f680c877eceffc69c664ff1936977ef5c368/content/github-models/use-github-models/prototyping-with-ai-models.md#L140-L255); [Foundry Models migration](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/how-to/quickstart-github-models).
