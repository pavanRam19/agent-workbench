# Development loop

For non-trivial changes, use a bounded build → test → evaluate loop. Real check
output is the primary signal; the evaluator reviews evidence, not summaries.

```mermaid
flowchart LR
    P[Planner: spec.md] --> I[Implementer: test-first change]
    I --> G{Fast checks pass?}
    G -- no, retry with exact output --> I
    G -- yes --> E[Evaluator: verdict.json]
    E -- NEEDS_WORK, under 3 iterations --> I
    E -- PASS --> D[Done]
    E -- NEEDS_WORK after 3 --> H[Escalate to a human]
```

## Task plan folder

Each task gets its own folder named by a **task ID**, `YYYY-MM-DD-<slug>`: the
date the task was planned plus a short kebab-case slug, for example
`2026-12-25-scan-tool`. Folders sort by date, so many plans stay easy to scan.
Use `projects/<name>/docs/plan/<task-id>/` (Git-ignored), or
`docs/plan/<task-id>/` for repository-wide work. If a slug is reused on the same
day, add a suffix such as `-2`.

| File | Written by | Content |
| --- | --- | --- |
| `plan.md` | you or planner | The approved plan from `/plan` or grilling, saved verbatim (optional) |
| `spec.md` | planner | Status, goal, acceptance criteria, edge cases, planned tests, out of scope |
| `check.log` | implementer | Exact commands, exit codes, and bounded output (failures plus summary) |
| `diff.patch` | implementer | `git diff` of the change, including new files |
| `verdict.json` | evaluator, or captured from its reply | Verdict and findings |

`spec.md` starts with a status line: `Status: draft | ready | in-progress |
done | dropped`. The planner sets `ready`, the implementer sets `in-progress`,
and `done` follows a `PASS`. To list a project's tasks, list
`projects/<name>/docs/plan/`; to find open work, search those `spec.md` files
for `Status: ready`.

## Rules

1. **Spec first.** Acceptance criteria must be checkable by a test or command.
2. **Test first.** Add or update a failing test before changing behavior.
3. **Run real checks.** Use the commands in the project's scoped instructions or
   `project.json`. Keep output bounded, such as `pytest -q --tb=short`; save long
   output to `check.log` and read the tail.
4. **Retry from evidence.** Fix using the exact failure output. At most three
   build–evaluate iterations; then stop and report.
5. **Independent evaluation.** The evaluator reads `spec.md`, `diff.patch`, and
   `check.log`. Missing or failing evidence for any criterion is `NEEDS_WORK`.
6. **Done means:** fast checks pass, the evaluator returns `PASS`, docs are
   updated, and the report lists the commands run and their results.

Ordinary checks are offline. Live model runs need explicit approval; see
[testing](testing.md#live-evaluations).

## Verdict format

The evaluator's reply begins with `PASS` or `NEEDS_WORK` alone on the first line,
followed by:

```json
{
  "status": "PASS",
  "findings": [
    {"severity": "blocker", "file": "src/x.py", "issue": "…", "fix_hint": "…"}
  ]
}
```

Severities are `blocker`, `major`, and `minor`. Any blocker or major finding
means `NEEDS_WORK`.

## Small changes

Typos, docs-only edits, and one-line fixes skip the planner and evaluator. Still
run the relevant fast checks and report them.

## Running the loop

Agents hand off through the plan folder files, not chat history, so each step
can start in a fresh chat with less context and an independent view.

1. **Grill (optional, same chat).** Use the `grilling` skill to stress-test the
   idea before committing to scope.
2. **Plan → `plan.md` + `spec.md`.** Either:
   - select **planner** in the same chat; it turns the discussion into
     `projects/<name>/docs/plan/<task-id>/spec.md`; or
   - use the harness's plan mode, then after approval select **planner** and
     ask: *"Save the approved plan as task `<task-id>` in `<project>`."* It saves
     the plan verbatim as `plan.md` and converts it into `spec.md`. Plan-mode
     files live in the session folder, which repository agents cannot see.
   - For a plan saved earlier, ask the planner: *"Convert
     `projects/<name>/docs/plan/<task-id>/plan.md`."*
3. **New chat → implementer:** *"Implement
   `projects/<name>/docs/plan/<task-id>/spec.md`."* It writes tests, code,
   `check.log`, and `diff.patch`.
4. **New chat → evaluator:** *"Evaluate `projects/<name>/docs/plan/<task-id>/`."*
   Save its reply as `verdict.json` (it cannot write files).
5. **NEEDS_WORK →** implementer: *"Address `verdict.json` in …/<task-id>/."* Repeat
   steps 3–4 at most three times, then decide yourself.

Where to select agents:

| Surface | How |
| --- | --- |
| VS Code Chat | Agent dropdown; handoff buttons appear in the Local harness or with `chat.agentHost.handoffs.enabled` |
| Copilot CLI | `/agent` interactively, or `copilot --agent=implementer -p "Implement …/spec.md"` |
| Skill | Loads when relevant, or `/build-test-evaluate` |

Task folders are Git-ignored and local. Move durable outcomes into the project's
`docs/decisions/` or other tracked docs before deleting them.

See the [`build-test-evaluate` skill](../../.github/skills/build-test-evaluate/SKILL.md)
for the step-by-step recipe.

## Note: starting development in VS Code with `/grill-me` and `/plan`

`/grill-me` is a personal (user-level) grilling skill and `/plan` is the
harness's plan mode; neither is defined in this repository. If either is
unavailable, use the **planner** agent for step 3 directly.

1. **Open the repository root** in VS Code and start a new Chat. Keep the
   default agent selected.
2. **Grill the idea.** Type `/grill-me` followed by the feature and target
   project, for example: `/grill-me add a scan tool to docprep`. Answer until
   scope, edge cases, acceptance criteria, and live-cost impact are settled.
3. **Plan.** In the same chat, type `/plan` (or choose Plan mode) and ask for an
   implementation plan from the grilled outcome. Review and approve it. The plan
   is saved in the session folder, not the repository.
4. **Persist the plan and convert it to a spec.** Still in the same chat, select
   **planner** in the Agent dropdown and send: *"Save the approved plan as task
   `2026-12-25-scan-tool` in docprep."* The planner saves it verbatim as
   `projects/docprep/docs/plan/2026-12-25-scan-tool/plan.md`, converts it into
   `spec.md` beside it without re-planning, and lists any open questions;
   resolve them now. To convert a plan saved earlier, give the planner the
   `plan.md` path instead.
5. **Implement.** Start a **new chat**, select **implementer**, and send:
   *"Implement `projects/docprep/docs/plan/2026-12-25-scan-tool/spec.md`."* It writes tests
   first, implements, runs the fast checks, and saves `check.log` and
   `diff.patch`.
6. **Evaluate.** Start a **new chat**, select **evaluator**, and send:
   *"Evaluate `projects/docprep/docs/plan/2026-12-25-scan-tool/`."* Save its reply as
   `verdict.json` in that folder.
7. **Iterate or finish.** On `NEEDS_WORK`, return to an implementer chat:
   *"Address `verdict.json` in `projects/docprep/docs/plan/2026-12-25-scan-tool/`."* Stop
   after three rounds. On `PASS`, review the diff yourself and commit.

If handoff buttons are enabled, steps 5–7 can use **Implement spec**,
**Evaluate**, and **Fix findings** instead of switching the dropdown, but
continuing in one chat carries more context and tokens.
