# Copilot conventions

Instructions guide behavior; tests, CI, and reviews enforce outcomes.

## Layers

| Layer | File | Loaded |
| --- | --- | --- |
| Repository-wide | [`.github/copilot-instructions.md`](../../.github/copilot-instructions.md) | Every request; keep under about 2.5 KB |
| Project | `.github/instructions/<project>.instructions.md` with `applyTo: "projects/<project>/**"` | Only when working on matching files; keep under about 2 KB |
| Language | `.github/instructions/python.instructions.md` with `applyTo: "projects/**/*.py"` | Only when working on Python files |
| Agents | `.github/agents/*.agent.md` | When selected in the Agent dropdown or delegated to |
| Skills | `.github/skills/<name>/SKILL.md` | Name and description up front; body only when used |
| Hooks | `.github/hooks/*.json` | At lifecycle events (preview) |
| Personal | User-level customizations | Outside this repository |

Global and matching project instructions are combined; neither overrides the
other, so keep them consistent. Put verified commands only in project files.
Patterns use `/` separators and are relative to the repository root; open the
repository root in VS Code.

Do not add a duplicate root `AGENTS.md` just for Copilot. If another agent tool
needs one, make it a short pointer to the README, `docs/README.md`, and the
Copilot instructions.

## Agents

| Agent | Tools | Effort | Role |
| --- | --- | --- | --- |
| [planner](../../.github/agents/planner.agent.md) | read, search, edit | high | Writes `spec.md` in the task plan folder; no code |
| [implementer](../../.github/agents/implementer.agent.md) | read, search, edit, execute | medium | Test-first implementation, runs checks, records evidence |
| [evaluator](../../.github/agents/evaluator.agent.md) | read, search | medium | Read-only verdict from spec, diff, and logs |

Agent files set `reasoning-effort` but not model IDs: available models and prices
change, so choose with the picker or Auto. Prefer a strong model for planning, a
mid-tier coding model for implementation, and a lighter model for evaluation,
escalating for hard reviews. See [model usage](model-usage.md).

The `tools` field selects whole tools, not paths. Path limits such as "write only
under the plan folder" are instructions, not enforcement. The evaluator has no
`execute` tool, which is the only reliable read-only setup.

Handoff buttons work in the Local harness, and in the Copilot harness when
`chat.agentHost.handoffs.enabled` is on. The cloud agent ignores them.

## Skills

- [`build-test-evaluate`](../../.github/skills/build-test-evaluate/SKILL.md)
  holds the [development loop](development-loop.md) recipe.
- Prefer skills over prompt files: prompt files run only in the deprecated Local
  harness.

### Project-specific skills (future)

None exist yet. When a project needs one, Copilot discovers skills only under
`.github/skills/`, not inside `projects/`. Recommended pattern:

1. Author the source in `projects/<name>/skills/<skill>/SKILL.md`, beside the
   references it uses.
2. Register it as `.github/skills/<name>-<skill>/` with a small sync script.
3. Add a CI drift check that fails when the registered copy differs from the
   source.

Until that tooling exists, author repository-discoverable skills directly in
`.github/skills/<name>-<skill>/` and link to them from the project README.

## Hooks (preview)

[`agent-stop.json`](../../.github/hooks/agent-stop.json) runs
[`agent_stop_check.py`](../../scripts/agent_stop_check.py) when an agent tries to
finish. It finds projects with uncommitted changes and runs their fast offline
checks (and repository checks when tooling or docs change). On failure it asks
the agent to continue with a bounded failure summary. After one forced
continuation it lets the agent stop, to avoid long, costly loops. Node projects
are checked only after `npm install`; missing tools are skipped.

Limits: the CLI overrides a hook after eight consecutive blocks, timeouts fail
open, and repository hooks require a trusted folder. CI remains the gate.

## Copilot CLI

```bash
copilot --agent=evaluator -p "Evaluate projects/<name>/docs/plan/<task-id>/" --no-ask-user
```

Treat missing, malformed, or ambiguous verdict output as `NEEDS_WORK`.

## Verify discovery and behavior

After changing instructions, agents, skills, or hooks:

1. Open **Chat: Open Customizations** and check the files are discovered.
2. Start a new chat and request a small representative task without restating
   the rules.
3. Check instruction references or Agent Debug Logs.
4. Confirm behavior: correct project scope, relevant docs read, checks run.
5. For scoped rules, test a matching project and an unrelated one.

Discovery is not proof of inclusion, and inclusion is not proof of compliance.

## References

- [VS Code custom instructions](https://code.visualstudio.com/docs/agent-customization/custom-instructions)
- [Custom agent file reference](https://code.visualstudio.com/docs/agents/reference/custom-agent-file-reference)
- [Agent skills](https://code.visualstudio.com/docs/agent-customization/agent-skills)
- [Hooks reference](https://docs.github.com/en/copilot/reference/hooks-reference)
- Research: [builder–evaluator loop](../research/2026-12-24-builder-evaluator-loop.md)
