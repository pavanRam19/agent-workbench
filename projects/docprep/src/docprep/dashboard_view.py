"""Pure view models for the dashboard's agent run, replay and tools tabs."""

import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

from docprep.agent.progress import Progress, guidance, saved_progress, tool_failed
from docprep.agent.trace import SavedTrace
from docprep.config import load_settings
from docprep.tools.corpus_tools import build_registry
from docprep.tools.registry import Registry
from docprep.workspace import Workspace

OFFLINE = "Offline demo (scripted, no LLM)"


@dataclass(frozen=True)
class LiveChoice:
    """Provider profiles in the order the router tries them."""

    profile: str
    fallbacks: tuple[str, ...] = ()


LIVE_CHOICES = {
    "OpenRouter free, then Groq": LiveChoice("openrouter_free", ("groq_free",)),
    "OpenRouter free only": LiveChoice("openrouter_free"),
    "Groq only": LiveChoice("groq_free"),
}


def run_problem(source: Path) -> str | None:
    """Explain a refusal before anything starts; None means the run may start."""
    if not source.is_dir():
        return "The input folder does not exist. Create the sample documents or change the path."
    return None


@dataclass
class Action:
    call: dict[str, JsonValue]
    result: dict[str, JsonValue] | None = None


@dataclass
class Step:
    """One loop iteration: query, response and its tool calls."""

    number: int
    messages: list[dict[str, JsonValue]]
    response: dict[str, JsonValue] | None = None
    actions: list[Action] = field(default_factory=list[Action])
    switches: list[dict[str, JsonValue]] = field(default_factory=list[dict[str, JsonValue]])


def group_steps(events: list[Progress]) -> list[Step]:
    """Group progress for display; an unfinished step stays partially filled."""
    steps: list[Step] = []
    for event in events:
        if event.kind == "query":
            messages = cast(list[dict[str, JsonValue]], event.data["messages"])
            steps.append(Step(event.step, messages))
        elif not steps:
            continue
        elif event.kind == "response":
            steps[-1].response = event.data
        elif event.kind == "switch":
            steps[-1].switches.append(event.data)
        elif event.kind == "tool_call":
            steps[-1].actions.append(Action(event.data))
        elif event.kind == "tool_result":
            steps[-1].actions[-1].result = event.data
    return steps


@dataclass(frozen=True)
class QueryParts:
    """One query split for display; joined in order, the parts are the messages sent."""

    system: list[dict[str, JsonValue]]
    task: list[dict[str, JsonValue]]
    earlier: list[dict[str, JsonValue]]
    new: list[dict[str, JsonValue]]


def query_parts(steps: list[Step], index: int) -> QueryParts:
    """Separate what the LLM already saw from what this query adds."""
    messages = steps[index].messages
    known = len(steps[index - 1].messages) if index else 2
    return QueryParts(messages[:1], messages[1:2], messages[2:known], messages[known:])


def reached(step: Step) -> int:
    """Newest block with content: 1 query, 2 response, 3 tool, 4 result."""
    if step.response is None:
        return 1
    if not step.response["calls"]:
        return 4
    if not step.actions:
        return 2
    return 4 if step.actions[-1].result else 3


def frames(steps: list[Step]) -> list[tuple[int, int]]:
    """Replay order as (step index, block); a text-only reply has no tool block."""
    return [
        (index, block)
        for index, step in enumerate(steps)
        for block in range(1, reached(step) + 1)
        if block != 3 or step.actions
    ]


def loop_label(step: Step) -> str:
    """Short name for a loop: the tool the LLM chose and whether it failed."""
    if step.response is None:
        return "no answer"
    if not step.actions:
        return "text reply" if not step.response["calls"] else "not finished"
    name = str(step.actions[0].call["tool"])
    if len(step.actions) > 1:
        name += f" + {len(step.actions) - 1} more"
    failed = any(action.result and action.result["failed"] for action in step.actions)
    if failed:
        return name + ", error"
    return name + ("" if step.actions[-1].result and not unfinished(step) else ", not finished")


def unfinished(step: Step) -> list[str]:
    """Tools the LLM chose that never ran because the run stopped first."""
    calls = cast(list[JsonValue], step.response["calls"]) if step.response else []
    return [str(name) for name in calls[len(step.actions) :]]


def block_key(view: str, number: int, shown: bool) -> str:
    """Container key; the dashboard's styles colour each block and dim `-off` ones."""
    return f"{view}-block{number}{'' if shown else '-off'}"


def outcome(result: dict[str, JsonValue]) -> str:
    """One plain sentence for a tool result; the full JSON stays available."""
    if tool_failed(result):
        return ": ".join(part for part in guidance(result) if part)
    value = result.get("result")
    if not isinstance(value, dict):
        return "Tool completed"
    if value.get("done"):
        return "Run finished"
    if value.get("published"):
        return "Collection published"
    documents = value.get("documents")
    if isinstance(documents, list):
        return f"{len(documents)} document previews"
    if {"documents", "active", "quarantine", "reviews"} <= value.keys():
        return (
            f"{documents} documents: {value['active']} active, {value['quarantine']} set aside, "
            f"{value['reviews']} for human review"
        )
    return "Tool completed"


def added_text(step: Step, new: list[dict[str, JsonValue]]) -> str:
    """Plain summary of the messages a finished loop added to the next query."""
    if not step.actions:
        reminder = str(new[-1].get("content") or "") if new else ""
        return f"LLM: replied with text\nDocPrep: {reminder}"
    lines: list[str] = []
    for action in step.actions:
        lines.append(f"LLM: chose {action.call['tool']}")
        if action.result:
            result = cast(dict[str, JsonValue], action.result["result"])
            prefix = "Tool error" if action.result["failed"] else "Tool result"
            lines.append(f"{prefix}: {outcome(result)}")
    return "\n".join(lines)


@dataclass(frozen=True)
class Stage:
    title: str
    tools: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Overview:
    """Facts for the overview tab, read from the shipped settings."""

    stages: list[Stage]
    first_models: list[str]
    fallback_model: str


def overview() -> Overview:
    settings = load_settings()
    limits, chunking = settings.thresholds, settings.chunking
    first, fallback = settings.profiles["openrouter_free"], settings.profiles["groq_free"]
    return Overview(
        stages=[
            Stage(
                "Identify",
                ("scan",),
                "Finds every file, identifies its type (Markdown, text, HTML or PDF) from the "
                "extension and takes a fingerprint.",
            ),
            Stage(
                "Parse",
                ("parse",),
                "Extracts the text and repairs its encoding. A badly extracted PDF is tried "
                "again with a second parser.",
            ),
            Stage(
                "Clean",
                ("clean",),
                "Removes boilerplate such as menus and footers, and remembers where each piece "
                "of text came from.",
            ),
            Stage(
                "Find duplicates",
                ("find_duplicates", "inspect", "resolve_duplicate"),
                f"Drops exact copies. From {limits.near_dup_auto:.0%} similar, the LLM inspects "
                f"and resolves the pair. From {limits.near_dup_review:.0%}, a person decides.",
            ),
            Stage(
                "Check",
                ("check",),
                "Redacts emails, phone numbers, card numbers and secrets. Sets aside scanned "
                f"or empty files and texts under {limits.min_chars} characters.",
            ),
            Stage(
                "Chunk",
                ("chunk",),
                f"Splits text into searchable pieces of about {chunking.target_tokens} tokens "
                f"({chunking.overlap_tokens} overlap), each linked to its source.",
            ),
            Stage(
                "Export",
                ("export", "finish"),
                "Checks that no stage was skipped, then publishes the documents, chunks and "
                "report.",
            ),
        ],
        first_models=first.free_models,
        fallback_model=str(fallback.model),
    )


def status_line(events: list[Progress], now: float | None = None) -> str:
    """What the agent is doing now, without model names: those are untrusted text."""
    if not events:
        return "Starting"
    event = events[-1]
    data = event.data
    if event.kind == "wait":
        current = time.time() if now is None else now
        left = event.at + float(cast(float, data["seconds"])) - current
        return f"Waiting {max(0, round(left))} s for {data['provider']} quota"
    if event.kind == "attempt":
        return f"Query {event.step} sent. Waiting for the LLM to answer"
    if event.kind == "tool_call":
        return f"Running tool {data['tool']}"
    return {
        "query": f"Sending query {event.step} to the LLM",
        "discovery": "Checking which free models are available",
        "switch": "That attempt failed",
        "response": f"LLM answered query {event.step}",
        "tool_result": "Adding the tool result to the history",
    }[event.kind]


_SPEAKERS = {
    "system": "System prompt",
    "user": "User",
    "assistant": "LLM",
    "tool": "Tool result",
}


def history_text(messages: list[dict[str, JsonValue]], start: int = 1) -> str:
    """Messages as plain text, numbered by their position in the query."""
    blocks: list[str] = []
    for number, message in enumerate(messages, start):
        lines = [f"[{number}] {_SPEAKERS.get(str(message.get('role')), 'Other')}"]
        if message.get("content"):
            lines.append(str(message["content"]))
        for call in cast(list[dict[str, JsonValue]], message.get("tool_calls") or []):
            function = cast(dict[str, JsonValue], call["function"])
            lines.append(f"Calls {function['name']} {function['arguments']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


@dataclass(frozen=True)
class SavedRun:
    path: Path
    saved: SavedTrace
    events: list[Progress]
    modified: float


def saved_runs(root: Path) -> tuple[list[SavedRun], int]:
    """Valid runs in this folder or its direct subfolders, newest first, and unreadable count."""
    paths = {*root.glob("runs/*.json"), *root.glob("*/runs/*.json")}
    runs: list[SavedRun] = []
    unreadable = 0
    for path in paths:
        try:
            runs.append(SavedRun(path, *saved_progress(path), path.stat().st_mtime))
        except (ValueError, KeyError, TypeError, OSError):
            unreadable += 1
    return sorted(runs, key=lambda run: run.modified, reverse=True), unreadable


class LogLine(BaseModel):
    """One operational log entry; unknown fields are ignored and never shown."""

    model_config = ConfigDict(allow_inf_nan=False)

    timestamp: AwareDatetime
    event: str = Field(max_length=100)
    step: int | None = None
    tool: str = ""
    stage: str = ""
    provider: str = ""
    model: str = ""
    error_code: str = ""
    duration_ms: float = 0
    counts: dict[str, float] = Field(default_factory=dict)


@dataclass(frozen=True)
class HistoryRun:
    """One past run, read from its log and, when it exists, its recording."""

    run_id: str
    folder: str
    started: datetime
    seconds: int
    llm: str
    result: str
    tool_calls: int
    errors: int
    requests: int
    documents: int | None
    lines: list[LogLine]
    replay: SavedRun | None


def _log_lines(path: Path) -> list[LogLine]:
    """Readable entries only; an interrupted write can leave a damaged last line."""
    lines: list[LogLine] = []
    for text in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            line = LogLine.model_validate_json(text)
            line.timestamp = line.timestamp.astimezone()
        except (ValueError, OSError, OverflowError):
            # Damaged text, or a date this computer cannot show in local time.
            continue
        lines.append(line)
    return lines


def run_history(root: Path, recordings: list[SavedRun]) -> list[HistoryRun]:
    """Every run that left a log in this folder or its direct subfolders, newest first."""
    replays = {(run.path.parent, run.saved.run_id): run for run in recordings}
    history: list[HistoryRun] = []
    for path in {*root.glob("runs/*.log.jsonl"), *root.glob("*/runs/*.log.jsonl")}:
        try:
            lines = _log_lines(path)
        except OSError:
            continue
        if not lines:
            continue
        run_id = path.name.removesuffix(".log.jsonl")
        replay = replays.get((path.parent, run_id))
        tools = [line for line in lines if line.event in ("tool_completed", "tool_failed")]
        asked = [line for line in lines if line.event == "provider_attempt"]
        models = {f"{line.provider} {line.model}": None for line in asked if line.model}
        ending = next((line for line in lines if line.event == "run_finished"), None)
        if replay:
            result = str(replay.saved.outcome)
            documents = replay.saved.result.document_count
        else:
            # The log does not say whether an ended run succeeded; only recordings do.
            if (path.parent / f"{run_id}.json").exists():
                result = "recording unreadable"
            else:
                result = "ended, result not saved" if ending else "no ending in the log"
            documents = int(ending.counts.get("documents", 0)) if ending else None
        history.append(
            HistoryRun(
                run_id=run_id,
                folder=path.parent.parent.name,
                started=lines[0].timestamp,
                seconds=round((lines[-1].timestamp - lines[0].timestamp).total_seconds()),
                llm=", ".join(models) or "none",
                result=result,
                tool_calls=len(tools),
                errors=sum(line.event == "tool_failed" for line in tools),
                requests=len(asked),
                documents=documents,
                lines=lines,
                replay=replay,
            )
        )
    return sorted(history, key=lambda run: run.started, reverse=True)


def _log_text(line: LogLine) -> str:
    if line.event == "provider_attempt":
        if line.stage == "discovery":
            return "Checked which free models are available"
        return f"Asked {line.model} ({line.provider})"
    if line.event == "quota_wait":
        return f"Waited {line.duration_ms / 1000:.0f} s for quota"
    if line.event == "provider_retry":
        return f"{line.model or line.provider} failed: {line.error_code}. Tried again"
    if line.event == "provider_fallback":
        return f"{line.model or line.provider} failed: {line.error_code}. Left {line.provider}"
    return {
        "run_started": "Run started",
        "tool_completed": f"{line.tool}: ok",
        "tool_failed": f"{line.tool}: error",
        "publication_committed": "Clean collection published",
        "run_finished": "Run ended",
    }.get(line.event, line.event)


def log_rows(run: HistoryRun) -> list[dict[str, str]]:
    """The run's log in plain words, one row per entry."""
    return [
        {
            "Time": line.timestamp.strftime("%H:%M:%S"),
            "Loop": str(line.step or ""),
            "What happened": _log_text(line),
        }
        for line in run.lines
    ]


def recording_label(saved: SavedTrace) -> tuple[str, str]:
    """How a recording was produced: a fixed title, then untrusted detail."""
    if saved.acceptance is None:
        return "Recording", "How it was produced was not saved"
    if saved.acceptance.mode != "routed":
        return "Recording of an offline demo", "No live LLM was used"
    models = {
        f"{a.provider} {a.model}": None
        for a in saved.acceptance.attempts
        if a.stage == "inference" and a.outcome == "success"
    }
    return "Recording of a real run", ", ".join(models) or "No LLM call succeeded"


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str
    parameters: list[dict[str, str]]
    schema: dict[str, JsonValue]


def _registry() -> Registry:
    """The real tools on an empty workspace, for schemas and validation only."""
    workspace = Workspace(Path(), load_settings())
    return build_registry(workspace, Path(), "catalog", False, lambda: None)


def _type_name(schema: dict[str, JsonValue]) -> str:
    options = schema.get("anyOf")
    if isinstance(options, list):
        return " or ".join(_type_name(cast(dict[str, JsonValue], option)) for option in options)
    values = schema.get("enum")
    if isinstance(values, list):
        return "one of " + ", ".join(str(value) for value in values)
    return str(schema.get("type", "value"))


def tool_catalog() -> list[ToolInfo]:
    """Exactly the names, descriptions and schemas sent to the LLM."""
    catalog: list[ToolInfo] = []
    for entry in _registry().schemas():
        function = cast(dict[str, JsonValue], entry["function"])
        schema = cast(dict[str, JsonValue], function["parameters"])
        required = cast(list[JsonValue], schema.get("required", []))
        properties = cast(dict[str, dict[str, JsonValue]], schema["properties"])
        rows = [
            {
                "Parameter": name,
                "Type": _type_name(value),
                "Required": "yes" if name in required else "no",
                "Description": str(value.get("description", "")),
            }
            for name, value in properties.items()
        ]
        catalog.append(ToolInfo(str(function["name"]), str(function["description"]), rows, schema))
    return catalog


def refused_call(name: str) -> dict[str, object]:
    """Real validation error for a call with no arguments; the tool itself cannot run."""
    registry = _registry()
    if registry.accepts(name, "{}"):
        raise ValueError("expected_invalid_call")
    return registry.execute(name, "{}")
