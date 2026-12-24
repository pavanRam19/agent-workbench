# Copilot setup and test/eval framework for `agent-workbench`: checking the Anthropic/Meta builder–evaluator claims

*Research date: 24 Dec 2026. Point-in-time research; recommendations are not adopted until reflected in the guides. Companion: [token efficiency report](./2026-12-24-token-efficiency.md).*

## Executive summary

The proposed setup has a sound core: one agent builds, a separate skeptical agent reviews, test results are fed back into the next attempt, the number of retries is capped, and every verdict must cite evidence. Several of the claims behind it are **wrong or overstated**, though:

- Anthropic's `cwc-long-running-agents` repo is a set of example parts, not a ready-to-use harness[^1]. Its evaluator can still run Bash, so it is **not hard read-only**[^2].
- Anthropic's evaluator-optimizer cookbook loops `while True` until the result is `PASS`. It has **no `max_iters` limit**[^5].
- MetaGPT is **not a Meta project**. DeepWisdom/FoundationAgents built it. The Meta work is TestGen-LLM, ACH and ARE[^8].
- In VS Code, you pick custom agents from the **Agent dropdown**, not with `@architect`. `copilot --agent evaluator -p ...` is a valid CLI command[^13][^16].

`agent-workbench` is still empty: it has one well-written `.github/copilot-instructions.md` and two guides, but no projects, scoped instructions, agents, test harness or CI[^19]. The best fit is to keep the current global instructions and add:

1. Per-project `.instructions.md` files once each project's commands are known.
2. Three small, generic custom agents: planner, test-first implementer, and read-only evaluator.
3. One reusable skill for the build-test-evaluate loop.
4. A deterministic per-project test stack: uv, pytest, Ruff and mocked LLM calls.
5. One CI workflow that tests only affected projects and ends in an aggregate `ci-gate` job.

Leave out the root-level `evals/run_loop.py`, `golden.json` and `.eval-artifacts/` from the pasted prompt. They conflict with this repo's project-isolation rules.

---

## 1. Checking each claim in the pasted prompt

| Claim | Verdict | Evidence |
|---|---|---|
| `cwc-long-running-agents` separates a Builder agent from a read-only Evaluator | **Partly true.** Only `evaluator.md` ships; there is no builder or planner agent file. The README calls the repo "ingredients, not a turnkey harness." | [^1][^2] |
| The Evaluator has no write permissions | **Partly true.** It has no `Write`/`Edit` tools, but it has `Bash`. Its own frontmatter says Bash "is NOT a hard read-only boundary (drop it from tools if you need one)." | [^2] |
| The Evaluator inspects `git diff` and runtime/log evidence | **True, with a caveat.** It runs `git diff` and opens the builder's screenshots and logs. It does **not** run the app itself. | [^3] |
| It returns a strict `PASS`/`NEEDS_WORK` verdict | **True as an instruction.** The verdict must be on line 1 "so a wrapper script can read the verdict." Nothing enforces this mechanically. | [^3] |
| The Evaluator-Optimizer loop is bounded at `max_iters = 3–5` | **False for the cookbook.** It runs `while True` until `PASS`; `FAIL` does not stop it. Anthropic's general agent guidance does recommend a "maximum number of iterations." | [^4][^5] |
| The critic scores against explicit XML/JSON rubrics | **Partly true.** The criteria are prose (correctness, complexity, style). XML tags only structure the output: `<evaluation>PASS/NEEDS_IMPROVEMENT/FAIL</evaluation>` plus `<feedback>`. | [^5] |
| "Meta's" MetaGPT SOP pattern | **Wrong attribution.** MetaGPT is from DeepWisdom/FoundationAgents. The SOP / structured-handoff / executable-feedback ideas are real; the paper retries up to **3** times. | [^8][^9] |
| MetaGPT runs tests and feeds tracebacks back | **True in the paper and code, but off by default.** `RunCode` → `DebugError` → `QaEngineer` (`test_round_allowed = 5`). The current default `generate_repo` sets `run_tests=False`. | [^9][^10] |
| Meta's LLM unit-test improvement | **Real (TestGen-LLM, FSE 2024).** Generated tests must build, pass, pass repeatedly (5 runs), and raise coverage. | [^11] |
| `facebookresearch/meta-agents-research-environments` | **Real (ARE / Gaia2).** It is a heavyweight benchmark platform with verifiers. Useful as a reference, but overkill for small projects. | [^12] |
| "select `@architect`, `@builder`, `@evaluator`" | **Wrong mechanism.** Custom agents are chosen from the Agent dropdown, or handed off to. | [^13] |
| "`copilot --agent evaluator`" | **Valid.** Add `-p "..."` for a non-interactive run. Output is JSONL with `--output-format=json`, but the *verdict inside it* follows no schema. | [^16][^17] |
| Evaluator tools limited to `git diff`/`cat` and writing only `eval-verdict.json` | **Can't be done exactly.** The `tools` field picks whole tools, not paths. Per-command and per-path limits exist only through CLI permission flags or hooks. Instructions alone are not a security boundary. | [^14][^16] |

**What still holds up:**
- The builder and the evaluator run in separate contexts.
- The evaluator distrusts the builder's own summary.
- Missing evidence counts as `NEEDS_WORK`.
- Retries are capped.
- Test runs, not the model reviewing its own code, are the primary signal.
- Only results that build, pass and pass again are accepted (the TestGen-LLM rule).

---

## 2. Current state of `agent-workbench`

The repo already has strong rules. They are:

- Projects live in `projects/<name>/` with their own dependencies, lockfiles and docs, and may not import each other's code (`README.md:6-12`; `docs/repository-guide.md:47-54`)[^19].
- Intermediate plans go in `projects/<name>/docs/plan/<task>/` (project work) or root `docs/plan/` (repo-wide work), both Git-ignored (`docs/repository-guide.md:31-37`; `.gitignore:225-227`)[^19].
- Ordinary tests use mocked model calls. Live evals need explicit authorization, documented credentials, a budget and cleanup. CI must not depend on paid APIs (`.github/copilot-instructions.md:20-26`; `docs/repository-guide.md:92-103`)[^19].
- Instructions are layered: global → `.github/instructions/<project>.instructions.md` with `applyTo` → personal. Commands must not be invented before a project exists (`docs/repository-guide.md:105-136`)[^19].
- Discovery must be checked: "Discovery is not proof of inclusion, and inclusion is not proof of compliance" (`docs/repository-guide.md:152-165`)[^19].
- The project guide asks for `docs/evaluations.md` per project, with offline checks kept separate from live runs (`docs/project-guide.md:26,32-42`)[^19].

**What's missing:** no `projects/`, no scoped instructions, no custom agents or skills, no hooks, no test/eval harness, no CI workflow[^19].

**Implication:** most of the pasted prompt (root `evals/`, root `golden.json`, a single `run_loop.py`, "detect the repository's test runner") assumes **one application**. This repo is a **catalog of independent projects**, so everything stack-specific belongs inside each project, and the shared layer stays generic.

---

## 3. Recommended architecture

```mermaid
graph TD
    subgraph Shared["Shared layer: generic, no stack commands"]
        CI[".github/copilot-instructions.md<br/>(existing global rules)"]
        AG[".github/agents/<br/>planner · implementer · evaluator"]
        SK[".github/skills/build-test-evaluate/SKILL.md"]
        HK[".github/hooks/*.json<br/>(optional, preview)"]
        WF[".github/workflows/ci.yml<br/>affected-project matrix + ci-gate"]
    end
    subgraph Project["Project layer: projects/&lt;name&gt;/"]
        PI[".github/instructions/&lt;name&gt;.instructions.md<br/>applyTo: projects/&lt;name&gt;/**"]
        PY["pyproject.toml + uv.lock<br/>pytest · ruff · pyright"]
        T["tests/: mocked, offline (default)"]
        E["evals/: golden cases + opt-in live runner"]
        D["docs/evaluations.md"]
    end
    subgraph Local["Local only, ignored by Git"]
        P["projects/&lt;name&gt;/docs/plan/&lt;task&gt;/<br/>spec.md · check.log · verdict.json"]
    end
    CI --> AG
    AG --> SK
    PI --> AG
    SK --> P
    PY --> T
    T --> WF
    E -. "workflow_dispatch + environment approval" .-> WF
```

### The loop: deterministic checks first, then the evaluator, with a retry cap

```mermaid
sequenceDiagram
    participant U as You
    participant PL as Planner (read + search, writes projects/<name>/docs/plan)
    participant IM as Implementer (read/edit/execute)
    participant GATE as Deterministic gate (ruff · pyright · pytest)
    participant EV as Evaluator (read + search only)
    U->>PL: feature/bug request
    PL->>PL: projects/<name>/docs/plan/<task>/spec.md (acceptance criteria, edge cases, test list)
    PL-->>IM: handoff "Implement spec"
    loop max 3 iterations
        IM->>IM: write failing test → implement → refactor
        IM->>GATE: run project's real commands
        GATE-->>IM: exit code + raw log → projects/<name>/docs/plan/<task>/check.log
        alt gate fails
            IM->>IM: fix using exact traceback (executable feedback)
        else gate passes
            IM-->>EV: handoff "Evaluate"
            EV->>EV: read spec, git diff, check.log
            EV-->>IM: PASS or NEEDS_WORK + findings
        end
    end
    EV-->>U: final verdict (PASS, or NEEDS_WORK after the cap = escalate to you)
```

Why each design choice:

| Choice | Reason |
|---|---|
| Tests run before the LLM evaluator | Following MetaGPT's executable feedback and TestGen-LLM's filters, real test output is a much stronger signal than model self-review[^9][^11]. Anthropic also recommends code-based graders first and calibrated model graders second[^6]. |
| Cap of 3 iterations, then escalate | Matches MetaGPT's paper and Anthropic's agent guidance. It also fixes the cookbook's unbounded loop[^4][^5][^9]. |
| Evaluator gets `tools: ['read','search']`, with no `execute` | This is the only setup that is truly read-only. Anthropic itself says to drop Bash if you need a hard boundary[^2][^14]. The implementer, the skill or the hook writes `git diff` and logs to files the evaluator then reads. |
| Use `projects/<name>/docs/plan/<task>/` for artifacts, not a new `.eval-artifacts/` | Plans stay with the project they belong to; root `docs/plan/` is reserved for repo-wide/cross-project work. Both are Git-ignored[^19]. |
| Golden cases and evals live per project | Keeps the repo's project-isolation rule (`docs/repository-guide.md:47-54`)[^19]. |
| Three agents, not five | The "architect" role fits inside the planner, and "test-gen" fits inside a test-first implementer. awesome-copilot's red/green/refactor and plan→implement→review examples point the same way[^22][^23]. Fewer agents means less context for you to manage on small learning projects. |

---

## 4. Copilot customization: what to use and how

### 4.1 The instruction layers (keep the existing design)

- **Global** `.github/copilot-instructions.md`: applies to every request in the repo. Keep it short, specific and actionable. It guides behavior but does not enforce it[^13].
- **Per project**: `.github/instructions/<name>.instructions.md` with `applyTo: "projects/<name>/**"`. When both global and project files match, "the instructions from both files are used"[^13]. Put verified commands here, and only here.
- **Code-review-only rules**: add `excludeAgent: "cloud-agent"` (older docs say `"coding-agent"`; test which one your setup accepts)[^18].
- **Nested `AGENTS.md` / `CLAUDE.md`**: whether these are read depends on the harness and settings. The repo guide already advises against a duplicate root `AGENTS.md`[^13][^19].

**Suggested additions to the global file**, which fill gaps the loop needs:

```markdown
- A task is done only when the project's documented lint, typecheck, and test
  commands pass and the result is reported with the command and outcome.
- For non-trivial changes, write the spec and evidence to `projects/<name>/docs/plan/<task>/`
  (spec.md, check.log). Do not claim a check passed without its log.
- Write or update a failing test before implementing a behavior change.
```

**Template for each project's instruction file**, created only once the project exists:

```markdown
---
applyTo: "projects/<name>/**"
---
Read projects/<name>/README.md and docs/evaluations.md before changing this project.
Run commands from projects/<name>/:
- Lint/format: `uv run ruff check . && uv run ruff format --check .`
- Typecheck: `uv run pyright`
- Tests (offline, mocked): `uv run --locked pytest`
- Live evals (needs explicit approval + budget): `uv run --locked pytest --run-live -m live`
Mock all model calls in tests (e.g. pydantic-ai TestModel / FunctionModel).
```

### 4.2 Custom agents (`.github/agents/*.agent.md`)

Supported frontmatter fields:

| Field | What it does |
|---|---|
| `name`, `description` | Required. |
| `tools` | Aliases such as `read`, `search`, `edit`, `execute`, `web`. |
| `model` | Which model the agent uses. |
| `target` | Which harness the file is written for. |
| `user-invocable` | Whether the agent appears in the dropdown. |
| `disable-model-invocation` | Whether other agents can call it as a subagent. |
| `handoffs` | Buttons that pass work to another agent. |

`infer` is retired, and `.chatmode.md` files should be renamed to `.agent.md`[^14].

Handoffs work in the Local harness. In the Copilot harness they only work behind `chat.agentHost.handoffs.enabled`, and the cloud agent ignores them[^14]. In the Copilot harness, an agent delegates to subagents with the `task` tool. Local's `runSubagent` and `agents:` allowlist only work in Local, which is deprecated and scheduled for removal in February 2027[^20].

**Evaluator** (adapted from Anthropic's `evaluator.md`[^3], made truly read-only):

```markdown
---
name: evaluator
description: Skeptical read-only reviewer. Checks the diff and recorded evidence against the spec and returns PASS or NEEDS_WORK.
tools: ['read', 'search']
user-invocable: true
---
Do not trust the implementer's summary. Read, in order:
1. projects/<name>/docs/plan/<task>/spec.md — acceptance criteria.
2. projects/<name>/docs/plan/<task>/diff.patch — the change under review.
3. projects/<name>/docs/plan/<task>/check.log — raw lint/typecheck/test output and exit codes.
For each acceptance criterion, cite the test or log line that proves it.
Missing, unreadable, or failing evidence for any criterion is NEEDS_WORK.
Also flag: unmocked model calls in tests, secrets or traces in files, cross-project imports, undocumented commands.
Begin your reply with the bare word PASS or NEEDS_WORK on its own line.
Then output JSON: {"status": ..., "findings": [{"severity": "blocker|major|minor", "file": "...", "issue": "...", "fix_hint": "..."}]}
```

**Planner**: `tools: ['read','search','edit']`. Its instructions say to write only under `projects/<name>/docs/plan/` and list acceptance criteria, edge cases and planned tests. Add a handoff to `implementer`. The `tools` field can't limit edits to one path, so rely on the instruction plus your own review[^14].

**Implementer**: `tools: ['read','search','edit','execute']`. Work order: write a failing test, implement, refactor. Run the project's commands and save raw output plus `git diff` to `projects/<name>/docs/plan/<task>/`. Retry from the exact traceback, at most 3 times. Then hand off to `evaluator`. awesome-copilot's `tdd-red`, `tdd-green` and `tdd-refactor` agents are good wording references[^22].

### 4.3 Skill, not prompt file

Prompt files (`.github/prompts/*.prompt.md`) **only run in the deprecated Local harness**. Use a skill at `.github/skills/build-test-evaluate/SKILL.md` instead (`name` and `description` frontmatter, scripts can sit beside it). VS Code and Copilot CLI both support skills[^15]. The skill holds the loop recipe: spec → test → implement → gate → evaluate, at most 3 times. The agents stay short.

### 4.4 Hooks (optional, preview)

Hooks in `.github/hooks/*.json` can run checks without relying on the model to ask for them. An `agentStop` hook can return `{"decision":"block","reason":"..."}` to make the agent take another turn when tests fail[^17]. Limitations:

- The CLI overrides a block after **8 consecutive blocks**.
- Timeouts fail open (the agent continues).
- VS Code support is in preview.
- The cloud agent runs hooks only with `bash`/`command`.

So hooks are a convenience, not the gate. CI is the gate[^17].

### 4.5 Scripting the loop from the CLI (optional)

```bash
copilot -p "Evaluate projects/<name>/docs/plan/<task>/ per your instructions" \
  --agent=evaluator --no-ask-user --available-tools=read,search \
  --output-format=json -s
```

`--available-tools` controls which tools the model can see at all. `--allow-tool`/`--deny-tool` only decide approval[^16]. The JSONL output does not guarantee a stable verdict schema, so treat output that is missing, malformed or ambiguous as `NEEDS_WORK`[^16].

A `run_loop.py` orchestrator is only worth adding once a project actually needs unattended runs. The interactive handoff flow plus CI covers the learning use case.

---

## 5. Default test and eval stack per project

### 5.1 Python (default)

| Concern | Tool |
|---|---|
| Environment and lockfile | `uv`. Commit `uv.lock`; run `uv sync --locked` in CI[^24]. |
| Lint and format | Ruff |
| Type checking | Pyright or mypy |
| Tests | pytest with a `live` marker excluded by default, plus `--block-network` (pytest-recording) as a second guard[^24] |
| LLM mocking | pydantic-ai `TestModel`/`FunctionModel` + `ALLOW_MODEL_REQUESTS=False`; LangChain `FakeListChatModel`; LiteLLM `mock_response`; or inject your own client wrapper[^25] |
| HTTP replay | pytest-recording/VCR.py (redact secrets in cassettes) or RESPX. The current OpenAI SDK moved to HTTPX2, so check that RESPX still intercepts its requests[^24][^25]. |
| Snapshots | inline-snapshot or Syrupy. Review snapshot diffs; don't auto-accept them[^24]. |

```toml
[tool.pytest.ini_options]
addopts = "-m 'not live' --strict-markers --block-network"
markers = ["live: calls a live model (requires explicit approval)"]
```

```python
# tests/conftest.py
def pytest_addoption(parser):
    parser.addoption("--run-live", action="store_true", default=False)

def pytest_collection_modifyitems(config, items):
    if not config.getoption("--run-live"):
        import pytest
        skip = pytest.mark.skip(reason="requires --run-live")
        for item in items:
            if "live" in item.keywords:
                item.add_marker(skip)
```
[^24]

```python
from pydantic_ai import Agent, models
from pydantic_ai.models.test import TestModel
models.ALLOW_MODEL_REQUESTS = False
agent = Agent("openai:example-model")
with agent.override(model=TestModel(custom_output_text="Paris")):
    assert agent.run_sync("Capital of France?").output == "Paris"
```
[^25]

### 5.2 Evals (add only when a project needs them)

| Framework | Best fit | Notes |
|---|---|---|
| **Pydantic Evals** | Typed Python agents | Deterministic scorers need no judge model; works with pytest[^26]. |
| **promptfoo** | Comparing prompts or models, any language | YAML config, `contains` and `llm-rubric` assertions. The judge model costs money[^26]. |
| **DeepEval** | When you want its built-in metrics or `GEval` | Integrates with pytest; judge calls cost extra[^26]. |
| **Inspect AI** | Richer agent or research evals | From the UK AI Security Institute; heavier[^26]. |
| Evalite | — | **Deprecated; avoid**[^26]. |

Guidelines for golden datasets:
- Version the cases, expected outcomes, rubric, and model/prompt configuration together.
- Include typical cases, edge cases and past failures.
- Prefer deterministic checks (schema, which tools were called, facts).
- Report pass@1. Also report pass^k when consistency matters.
- Calibrate any LLM judge against examples you have labeled yourself[^6][^26].

Record all of this in each project's `docs/evaluations.md`, as the project guide already asks[^19].

### 5.3 TypeScript projects

Use Vitest with MSW (`onUnhandledRequest: "error"`), and promptfoo for opt-in evals[^26].

---

## 6. CI for a catalog of independent projects

- **Run one workflow on every PR, without `paths:` filters.** GitHub says a workflow skipped by a path filter leaves its required checks **"Pending"**, while a job skipped by a condition reports success[^27].
- **Choose projects inside the workflow.** A `select` job looks at changed files and builds a JSON matrix of affected projects. If anything outside `projects/*` changed, it tests every project.
- **Make `ci-gate` the only required check.** It is an `if: always()` aggregate job that checks the results of `select` and `test`[^27].
- **Use `astral-sh/setup-uv` with caching keyed on each project's `uv.lock`**, then run `uv sync --locked && uv run --locked pytest`[^27].
- **Lock down permissions.** Pin every action to a full commit SHA (tj-actions/changed-files was compromised in 2025, CVE-2025-30066). Set `permissions: contents: read`. Run untrusted PR code with `pull_request`, never `pull_request_target`[^27].
- **Keep live evals as a separate job, outside `ci-gate`.** Trigger it with `workflow_dispatch` on `main`, behind a `live-evals` environment with required reviewers and its own secrets, a `timeout-minutes`, and a spending cap set at the model provider[^27].
- **Optional:** if you'll use the Copilot cloud agent, add `.github/workflows/copilot-setup-steps.yml` with one `copilot-setup-steps` job that installs uv and Node[^21].

The research produced a complete reference workflow (select → matrix test → `ci-gate` → `live-evals`)[^27].

---

## 7. Suggested rollout, matching the repo's "no empty scaffolding" rule

| Phase | When | Add |
|---|---|---|
| 0 | Now | Extend `.github/copilot-instructions.md` with the three loop rules from §4.1. Add a short "Development loop" section to `docs/repository-guide.md` linking to the skill. |
| 1 | Now (generic) | `.github/agents/planner.agent.md`, `implementer.agent.md`, `evaluator.agent.md`, and `.github/skills/build-test-evaluate/SKILL.md`. Check that they're discovered via **Chat: Open Customizations** (`docs/repository-guide.md:152-165`)[^19]. |
| 2 | With the first project | Its `pyproject.toml`/`uv.lock`, mocked tests, `conftest.py` live guard, `docs/evaluations.md`, `.github/instructions/<name>.instructions.md`, and the README catalog entry. |
| 3 | With the first project | `.github/workflows/ci.yml` with the affected-project matrix and `ci-gate`. Set branch protection to require `ci-gate`. |
| 4 | When a project needs it | Golden dataset and Pydantic Evals or promptfoo; a `live-evals` environment and job. |
| 5 | Optional | `.github/hooks/` `agentStop` test hook; a CLI-driven `run_loop` for unattended runs; `copilot-setup-steps.yml`. |

### A revised version of the pasted prompt

> Read `.github/copilot-instructions.md`, `docs/repository-guide.md`, and `docs/project-guide.md`. Create generic, stack-agnostic `.github/agents/planner.agent.md` (read/search/edit; writes only `projects/<name>/docs/plan/<task>/spec.md`, then hands off to implementer), `implementer.agent.md` (read/search/edit/execute; test-first; runs the project's documented commands from its scoped instructions; saves raw output and `git diff` to `projects/<name>/docs/plan/<task>/`; at most 3 fix attempts driven by real tracebacks; hands off to evaluator) and `evaluator.agent.md` (tools: read, search only; never trusts summaries; requires cited evidence per acceptance criterion; replies `PASS`/`NEEDS_WORK` first, then JSON findings). Add `.github/skills/build-test-evaluate/SKILL.md` describing the loop. Do not add stack-specific commands, root-level eval folders, or new ignored directories. Update docs/repository-guide.md with a short "Development loop" section linking these files.

---

## Key repositories

| Repository | Use for | Pinned commit |
|---|---|---|
| [anthropics/cwc-long-running-agents](https://github.com/anthropics/cwc-long-running-agents) | Evaluator prompt, hooks, `PROGRESS.md` handoff | `ad107a9` |
| [anthropics/claude-cookbooks](https://github.com/anthropics/claude-cookbooks) | Evaluator-optimizer loop (add your own cap) | `6456e20` |
| [FoundationAgents/MetaGPT](https://github.com/FoundationAgents/MetaGPT) | SOP handoffs, RunCode/DebugError/QaEngineer | `11cdf46` |
| [facebookresearch/meta-agents-research-environments](https://github.com/facebookresearch/meta-agents-research-environments) | Dynamic agent benchmarks/verifiers (reference) | `e51adc1` |
| [github/awesome-copilot](https://github.com/github/awesome-copilot) | TDD agents, planner, reviewer, handoff examples, eval skills | `72b50b3` |
| [github/copilot-cli](https://github.com/github/copilot-cli) | CLI docs/README | `49a60cb` |

---

## Confidence assessment

- **High:** the claim checks in §1, which come from files pinned to specific commits and from Anthropic, Meta and arXiv sources; the current state of the local repo; the existence of the CLI `--agent`/`-p`/`--output-format=json` flags; skills being supported; prompt files being limited to the Local harness; the CI pattern for path-skipped required checks.
- **Medium:** Copilot-harness specifics such as handoff behavior behind `chat.agentHost.handoffs.enabled`, the 8-block override for hooks, and `excludeAgent` values. These come from VS Code and GitHub docs dated December 2026 and are marked preview or experimental, so they may change. Check them in your own setup.
- **Inferred (my recommendations, not from the sources):**
  - three agents instead of five;
  - using project-scoped `projects/<name>/docs/plan/` instead of `.eval-artifacts/`;
  - the evaluator having no `execute` tool;
  - the phase ordering.
  
  These follow from the repo's existing rules plus the cited patterns.
- **Assumptions:** projects will mostly be Python, with some TypeScript. You use VS Code's Copilot harness, not the deprecated Local one. Paid live evals stay opt-in.

---

## Footnotes

[^1]: [anthropics/cwc-long-running-agents README.md:11-19, 122-132](https://github.com/anthropics/cwc-long-running-agents/blob/ad107a974bced5244f74dd283dbf2bfd3baee3a1/README.md#L11-L19) — "not a turnkey harness"; planner described as an extension only.
[^2]: [claude-code-config/.claude/agents/evaluator.md:1-5](https://github.com/anthropics/cwc-long-running-agents/blob/ad107a974bced5244f74dd283dbf2bfd3baee3a1/claude-code-config/.claude/agents/evaluator.md#L1-L5) — `tools: Read, Glob, Grep, Bash`; Bash "is NOT a hard read-only boundary".
[^3]: [claude-code-config/.claude/agents/evaluator.md:9-25](https://github.com/anthropics/cwc-long-running-agents/blob/ad107a974bced5244f74dd283dbf2bfd3baee3a1/claude-code-config/.claude/agents/evaluator.md#L9-L25) — run `git diff`, open every screenshot/log, "Missing evidence … is NEEDS_WORK", bare verdict on line 1. See also [CLAUDE.md:6-24](https://github.com/anthropics/cwc-long-running-agents/blob/ad107a974bced5244f74dd283dbf2bfd3baee3a1/claude-code-config/.claude/CLAUDE.md#L6-L24) and [verify-gate.sh:5-29](https://github.com/anthropics/cwc-long-running-agents/blob/ad107a974bced5244f74dd283dbf2bfd3baee3a1/claude-code-config/.claude/hooks/verify-gate.sh#L5-L29).
[^4]: [Anthropic — Building effective agents](https://www.anthropic.com/research/building-effective-agents) — evaluator-optimizer description; stopping conditions such as a maximum number of iterations; sandbox testing; agent-computer interface design.
[^5]: [anthropics/claude-cookbooks patterns/agents/evaluator_optimizer.ipynb:61-81](https://github.com/anthropics/claude-cookbooks/blob/6456e20168a6041444f863c702f8b742497b27a1/patterns/agents/evaluator_optimizer.ipynb#L61-L81) (`while True` … `if evaluation == "PASS"`) and [:239-253](https://github.com/anthropics/claude-cookbooks/blob/6456e20168a6041444f863c702f8b742497b27a1/patterns/agents/evaluator_optimizer.ipynb#L239-L253) (PASS/NEEDS_IMPROVEMENT/FAIL XML output).
[^6]: [Anthropic — Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) — code/model/human graders, judge calibration, pass@k vs pass^k.
[^7]: [Anthropic — Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents) — initializer, `feature_list.json`, `claude-progress.txt`, one feature per session, end-to-end testing.
[^8]: [MetaGPT paper arXiv 2308.00352](https://arxiv.org/abs/2308.00352) (DeepWisdom authors); [TestGen-LLM arXiv 2402.09171](https://arxiv.org/abs/2402.09171) (Meta).
[^9]: [MetaGPT §3.3 executable feedback](https://arxiv.org/html/2308.00352#S3.SS3) — "until the test is passed or a maximum of 3 retries is reached"; code: [run_code.py:29-146](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/actions/run_code.py#L29-L146), [debug_error.py:55-77](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/actions/debug_error.py#L55-L77), [write_test.py:19-70](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/actions/write_test.py#L19-L70).
[^10]: [MetaGPT qa_engineer.py:39-195](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/roles/qa_engineer.py#L39-L195) (`test_round_allowed: int = 5`); [software_company.py:14-61](https://github.com/FoundationAgents/MetaGPT/blob/11cdf466d042aece04fc6cfd13b28e1a70341b1f/metagpt/software_company.py#L14-L61) (`run_tests=False`, QA hiring commented out).
[^11]: [TestGen-LLM (FSE 2024)](https://arxiv.org/html/2402.09171) — builds / passes / passes reliably (5 runs) / improves coverage; 75%/57%/25% Reels & Stories results; [ACH arXiv 2501.12862](https://arxiv.org/abs/2501.12862) — mutation-guided tests, 571 tests, 73% acceptance.
[^12]: [facebookresearch/meta-agents-research-environments README.md:7-36](https://github.com/facebookresearch/meta-agents-research-environments/blob/e51adc1c22a5fd3a1f047292fe13b4024f28dfbe/README.md#L7-L36); [docs/foundations/scenarios.rst:111-153](https://github.com/facebookresearch/meta-agents-research-environments/blob/e51adc1c22a5fd3a1f047292fe13b4024f28dfbe/docs/foundations/scenarios.rst#L111-L153).
[^13]: [GitHub — Add repository instructions](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/add-custom-instructions/add-repository-instructions); [VS Code custom instructions](https://code.visualstudio.com/docs/agent-customization/custom-instructions); [instructions reference (nested AGENTS.md, CLAUDE.md)](https://code.visualstudio.com/docs/agents/reference/custom-instructions-reference); [using a custom agent (dropdown)](https://code.visualstudio.com/docs/agent-customization/custom-agents#_use-a-custom-agent).
[^14]: [VS Code custom agent file reference](https://code.visualstudio.com/docs/agents/reference/custom-agent-file-reference) (fields, tools, handoffs, conversion limits); [GitHub custom agents configuration / tool aliases](https://docs.github.com/en/copilot/reference/custom-agents-configuration).
[^15]: [VS Code prompt files (Local harness only)](https://code.visualstudio.com/docs/agent-customization/prompt-files); [VS Code agent skills](https://code.visualstudio.com/docs/agent-customization/agent-skills); [skills reference](https://code.visualstudio.com/docs/agents/reference/agent-skills-reference).
[^16]: [Copilot CLI — custom agents](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/create-custom-agents-for-cli) (`copilot --agent … --prompt …`); [CLI programmatic reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference) (`-p`, `--available-tools`, `--output-format=json`, exit codes); [allowing tools](https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/allowing-tools).
[^17]: [GitHub hooks reference](https://docs.github.com/en/copilot/reference/hooks-reference) (schema, events, `agentStop` block, 8-block override, fail-open timeouts, cloud differences); [VS Code hooks (preview)](https://code.visualstudio.com/docs/agent-customization/hooks).
[^18]: [Path-specific instructions / excludeAgent](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/add-custom-instructions/add-repository-instructions#creating-path-specific-custom-instructions); [2025 changelog ("coding-agent")](https://github.blog/changelog/2025-11-12-copilot-code-review-and-coding-agent-now-support-agent-specific-instructions/); [customize code review](https://docs.github.com/en/copilot/tutorials/customize-code-review).
[^19]: Local repo `pavanRam19/agent-workbench` (working tree, uncommitted): `README.md:6-29`; `docs/repository-guide.md:31-35, 47-54, 92-103, 105-165`; `docs/project-guide.md:3-13, 26, 32-42`; `.github/copilot-instructions.md:1-28`; `.gitignore:225-226`.
[^20]: [VS Code subagents by harness](https://code.visualstudio.com/docs/agents/run/subagents#_subagents-by-harness) — `task` tool in the Copilot harness; `runSubagent`/`agents:` Local-only.
[^21]: [Customize the cloud agent environment (copilot-setup-steps.yml)](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/customize-the-agent-environment).
[^22]: [github/awesome-copilot agents/tdd-red.agent.md:1-32](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/agents/tdd-red.agent.md#L1-L32), [tdd-green.agent.md:43-50](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/agents/tdd-green.agent.md#L43-L50), [tdd-refactor.agent.md:72-78](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/agents/tdd-refactor.agent.md#L72-L78), [planner.agent.md:1-17](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/agents/planner.agent.md#L1-L17), [gem-reviewer.agent.md:1-27](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/agents/gem-reviewer.agent.md#L1-L27).
[^23]: [awesome-copilot instructions/agents.instructions.md:171-229](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/instructions/agents.instructions.md#L171-L229) (plan→implement→review handoff example); [skills/agentic-eval/SKILL.md:157-165](https://github.com/github/awesome-copilot/blob/72b50b3a8e3730d0d4f715cb8202740894414f74/skills/agentic-eval/SKILL.md#L157-L165); [Claude Code subagents docs](https://code.claude.com/docs/en/sub-agents#quickstart-create-your-first-subagent).
[^24]: [uv sync/lock](https://docs.astral.sh/uv/concepts/projects/sync/); [pytest markers](https://docs.pytest.org/en/stable/how-to/mark.html); [pytest-recording README](https://github.com/kiwicom/pytest-recording/blob/caac84cfb46e644fa3955642e78f346fada19039/README.md); [RESPX examples](https://github.com/lundberg/respx/blob/57d8c29705fdbbaeb5cd216f1ea3bb0386d7ba16/docs/examples.md); [inline-snapshot](https://15r10nk.github.io/inline-snapshot/latest/); [Syrupy](https://syrupy-project.github.io/syrupy/).
[^25]: [pydantic-ai testing docs](https://github.com/pydantic/pydantic-ai/blob/579fd6f966e470249c1a68bc4a12d94c38f9178c/docs/testing.md); [openai-python httpx2.md](https://github.com/openai/openai-python/blob/3e432ed070623e8b2ea7e131d06b297ca0d36b73/httpx2.md#request-mocking-and-tests); [LangChain FakeListChatModel](https://github.com/langchain-ai/langchain/blob/5abfa68b15867ecdec53418d0234bfcf88245d6f/libs/core/langchain_core/language_models/fake_chat_models.py#L59-L91); [LiteLLM mock requests](https://docs.litellm.ai/docs/completion/mock_requests.md).
[^26]: [promptfoo README](https://github.com/promptfoo/promptfoo/blob/48d7fa5a499cc085656485c9461fc1e28ec352ba/README.md); [DeepEval](https://deepeval.com/docs/metrics-llm-evals); [Inspect AI](https://github.com/UKGovernmentBEIS/inspect_ai/blob/e63307ec9dac5d7857b2741a3f7941b121663f77/README.md); [Pydantic Evals](https://github.com/pydantic/pydantic-ai/blob/579fd6f966e470249c1a68bc4a12d94c38f9178c/docs/evals/quick-start.md); [OpenAI eval best practices](https://developers.openai.com/api/docs/guides/evaluation-best-practices); [human-eval pass@k](https://github.com/openai/human-eval/blob/b9453e8f1865df0a0057a1383767caa400acfbcf/human_eval/evaluation.py#L13-L37); [Vitest request mocking](https://vitest.dev/guide/mocking/requests); [Evalite (deprecated)](https://www.evalite.dev/).
[^27]: [GitHub docs — troubleshooting required status checks:88-94](https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/content/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks.md#L88-L94); [dorny/paths-filter README:270-300](https://github.com/dorny/paths-filter/blob/0e4a8c6effa4802afeda77dc8d303f8176d7dfad/README.md#L270-L300); [CVE-2025-30066 advisory](https://github.com/advisories/GHSA-mrrh-fwg8-r2c3); [setup-uv action.yml:33-44](https://github.com/astral-sh/setup-uv/blob/d0cc045d04ccac9d8b7881df0226f9e82c39688e/action.yml#L33-L44); [pull_request_target security:18-22](https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/content/actions/reference/security/securely-using-pull_request_target.md#L18-L22); [deployment environments](https://docs.github.com/actions/reference/deployments-and-environments).
