"""Display-only view of the agent loop, built live or from a validated saved trace."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from pydantic import JsonValue

from docprep.agent.trace import SavedTrace, Trace, load_trace
from docprep.output.writer import safe_value

Kind = Literal[
    "query", "attempt", "wait", "switch", "discovery", "response", "tool_call", "tool_result"
]


@dataclass(frozen=True)
class Progress:
    """One visible moment in the loop; never persisted and never fed back to the model."""

    kind: Kind
    step: int
    data: dict[str, JsonValue]
    at: float = field(default_factory=time.time, compare=False)


ProgressCallback = Callable[[Progress], None]


class Display:
    """Sanitizes events like the trace; a broken display never affects the run."""

    def __init__(self, trace: Trace, callback: ProgressCallback | None = None) -> None:
        self.trace, self.callback = trace, callback
        self.step = 0

    def send(self, kind: Kind, data: dict[str, JsonValue]) -> None:
        if self.callback is None:
            return
        safe = cast(dict[str, JsonValue], safe_value(data, self.trace.secrets))
        try:
            self.callback(Progress(kind, self.step, safe))
        except Exception:
            # Recorded, then reported by the API as event_callback_failed.
            self.trace.callback_failed = True


def tool_failed(result: dict[str, JsonValue]) -> bool:
    """Tools report errors at the registry boundary or inside their own result."""
    nested = result.get("result")
    return "error" in result or (isinstance(nested, dict) and "error" in nested)


def guidance(result: dict[str, JsonValue]) -> tuple[str, str]:
    """Error code and the tool's advice on how to correct the call."""
    nested = result.get("result")
    source = result if "error" in result else nested if isinstance(nested, dict) else {}
    return str(source.get("error", "")), str(source.get("next", ""))


def result_data(call_id: str, tool: str, result: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return {"call_id": call_id, "tool": tool, "failed": tool_failed(result), "result": result}


def _plain(value: object, limit: int = 300) -> str:
    """One printable ASCII line: untrusted text must not control a terminal."""
    text = value if isinstance(value, str) else json.dumps(value)
    text = " ".join(text.split())
    text = "".join(c if c.isprintable() else "?" for c in text)
    text = text.encode("ascii", "backslashreplace").decode("ascii")
    return text if len(text) <= limit else text[:limit] + "..."


def describe(event: Progress) -> list[str]:
    """Readable terminal lines for one event."""
    data = event.data
    lines: list[str]
    if event.kind == "query":
        total = len(cast(list[JsonValue], data["messages"]))
        lines = [f"query: sending {total} messages ({max(0, total - 2)} from earlier steps)"]
    elif event.kind == "wait":
        seconds = float(cast(float, data["seconds"]))
        lines = [f"waiting {seconds:.0f}s for {_plain(data['provider'])} quota"]
    elif event.kind == "attempt":
        lines = [f"asking {_plain(data['provider'])} {_plain(data['model'])}"]
    elif event.kind == "discovery":
        lines = [f"checking free models on {_plain(data['provider'])}"]
    elif event.kind == "switch":
        lines = [f"{_plain(data['provider'])} attempt failed: {_plain(data['code'])}"]
    elif event.kind == "response":
        calls = cast(list[JsonValue], data["calls"])
        chosen = ", ".join(_plain(name, 80) for name in calls)
        lines = [f"LLM response: {'use ' + chosen if chosen else 'text only, no tool call'}"]
        if data["content"]:
            lines.append(f"LLM says: {_plain(data['content'])}")
    elif event.kind == "tool_call":
        arguments = {
            k: v for k, v in cast(dict[str, JsonValue], data["arguments"]).items() if k != "why"
        }
        lines = [
            f"reason: {_plain(data['why'])}",
            f"tool call: {_plain(data['tool'])} {_plain(arguments)}",
        ]
    else:
        result = cast(dict[str, JsonValue], data["result"])
        if data["failed"]:
            code, advice = guidance(result)
            lines = [f"tool result: ERROR {_plain(code)}. {_plain(advice)}"]
        else:
            lines = [f"tool result: ok {_plain(result.get('result'))}"]
    return [f"[step {event.step}] {line}" for line in lines]


def saved_progress(path: Path) -> tuple[SavedTrace, list[Progress]]:
    """Rebuild the visible loop from saved histories; waits and switches are not saved."""
    saved = load_trace(path)
    answered = [
        a
        for a in (saved.acceptance.attempts if saved.acceptance else [])
        if a.stage == "inference" and a.outcome == "success"
    ]
    events: list[Progress] = []

    def add(kind: Kind, step: int, data: dict[str, JsonValue]) -> None:
        events.append(Progress(kind, step, cast(dict[str, JsonValue], safe_value(data, ())), 0))

    for step in range(1, len(saved.histories) + 1):
        history = saved.histories[str(step)]
        add("query", step, {"messages": cast(JsonValue, history)})
        actions = [event for event in saved.events if event.step == step]
        # The next query repeats this response; the newest one is saved separately.
        following = saved.histories.get(str(step + 1), [])[len(history) :]
        if following:
            calls = cast(list[dict[str, JsonValue]], following[0].get("tool_calls") or [])
            names = [cast(dict[str, JsonValue], call["function"])["name"] for call in calls]
            content = following[0].get("content") or ""
        elif saved.last_response and saved.last_response.step == step:
            names = cast(list[JsonValue], saved.last_response.calls)
            content = saved.last_response.content
        elif actions:
            # Traces saved before last_response existed.
            names = [cast(JsonValue, event.tool) for event in actions]
            content = actions[0].assistant_content
        elif step <= len(answered) and "last_response" not in saved.model_fields_set:
            names, content = [], "(This older recording did not save the response text.)"
        else:
            continue
        response: dict[str, JsonValue] = {"content": content, "calls": names}
        if step <= len(answered):
            attempt = answered[step - 1]
            response |= {
                "provider": attempt.provider,
                "model": attempt.model,
                "input_tokens": attempt.input_tokens,
                "output_tokens": attempt.output_tokens,
            }
        add("response", step, response)
        for event in actions:
            add(
                "tool_call",
                step,
                {
                    "call_id": event.call_id,
                    "tool": event.tool,
                    "why": event.why,
                    "arguments": event.arguments,
                },
            )
            add("tool_result", step, result_data(event.call_id, event.tool, event.result))
    return saved, events
