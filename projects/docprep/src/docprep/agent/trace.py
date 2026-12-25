"""Sanitized public decision events, never provider reasoning or removed values."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from pydantic import Field, JsonValue, StrictBool, StrictInt

from docprep.models import AcceptanceManifest, BoundaryModel, RunResult
from docprep.output.writer import safe_value

EventCallback = Callable[[dict[str, JsonValue]], None]


@dataclass
class Trace:
    """Same sanitized tool-call/result history sent to the model can be replayed."""

    run_id: str
    secrets: tuple[str, ...] = ()
    on_event: EventCallback | None = None
    events: list[dict[str, JsonValue]] = field(default_factory=list)
    callback_failed: bool = False
    histories: dict[str, list[dict[str, JsonValue]]] = field(default_factory=dict)
    last_response: dict[str, JsonValue] | None = None

    def emit(self, value: dict[str, JsonValue]) -> None:
        event = cast(
            dict[str, JsonValue], safe_value({"run_id": self.run_id, **value}, self.secrets)
        )
        self.events.append(event)
        if self.on_event:
            try:
                self.on_event(event.copy())
            except Exception:
                # UI/application callbacks cannot falsify committed publication.
                self.callback_failed = True


class TraceEvent(BoundaryModel):
    """Bounded replayable action, not executable commands or free-form provider records."""

    run_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    step: StrictInt = Field(gt=0)
    tool: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    call_id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    why: str = Field(min_length=1, max_length=400)
    result: dict[str, JsonValue]
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    assistant_content: str = Field(default="", max_length=1000)


class SavedResponse(BoundaryModel):
    """The newest visible reply; earlier ones are already part of the next history."""

    step: StrictInt = Field(gt=0)
    content: str = Field(max_length=1000)
    calls: list[str] = Field(max_length=20)


class SavedTrace(BoundaryModel):
    schema_version: Literal[1]
    run_id: str
    events: list[TraceEvent]
    outcome: Literal["done", "partial", "failed", "refused"]
    published: StrictBool
    requests: StrictInt = Field(ge=0)
    tokens: StrictInt = Field(ge=0)
    result: RunResult
    missing: dict[str, list[str]]
    acceptance: AcceptanceManifest | None = None
    last_response: SavedResponse | None = None
    histories: dict[str, list[dict[str, JsonValue]]] = Field(default_factory=dict)


class HistoryFunction(BoundaryModel):
    """Visible function request preserved exactly, never executed during replay."""

    name: str = Field(max_length=80)
    arguments: str = Field(max_length=10000)


class HistoryCall(BoundaryModel):
    id: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    type: Literal["function"]
    function: HistoryFunction


class HistoryMessage(BoundaryModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = Field(default=None, max_length=16000)
    tool_calls: list[HistoryCall] | None = None
    tool_call_id: str | None = None


def load_trace(path: Path) -> SavedTrace:
    """Validate a saved trace's identity, histories and actions; reject malformed records."""
    value = SavedTrace.model_validate_json(path.read_text(encoding="utf-8"))
    if (
        not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value.run_id)
        or value.result.run_id != value.run_id
        or value.result.outcome != value.outcome
        or value.result.published != value.published
        or (value.acceptance and value.acceptance.run_id != value.run_id)
    ):
        raise ValueError("trace_identity_mismatch")
    if value.acceptance != value.result.acceptance:
        raise ValueError("trace_acceptance_mismatch")
    if (value.events and not value.histories) or set(value.histories) != {
        str(i) for i in range(1, len(value.histories) + 1)
    }:
        raise ValueError("trace_history_missing")
    for history in value.histories.values():
        pending: set[str] = set()
        for message in history:
            typed = HistoryMessage.model_validate(message)
            if typed.tool_calls:
                if typed.role != "assistant" or pending:
                    raise ValueError("invalid_trace_history")
                pending = {call.id for call in typed.tool_calls}
                if len(pending) != len(typed.tool_calls):
                    raise ValueError("invalid_trace_history")
            if typed.role == "tool":
                if typed.tool_call_id is None or typed.tool_call_id not in pending:
                    raise ValueError("invalid_trace_history")
                pending.remove(typed.tool_call_id)
            elif typed.tool_call_id is not None:
                raise ValueError("invalid_trace_history")
        if pending:
            raise ValueError("incomplete_trace_history")
    seen: set[str] = set()
    previous = 0
    for event in value.events:
        if (
            event.run_id != value.run_id
            or event.call_id in seen
            or event.step < previous
            or not event.why.strip()
            or len(json.dumps(event.result)) > 16000
        ):
            raise ValueError("invalid_trace_event")
        if str(event.step) not in value.histories:
            raise ValueError("trace_history_missing")
        previous = event.step
        seen.add(event.call_id)
    return value


def replay(path: Path, *, secrets: tuple[str, ...] = ()) -> list[dict[str, JsonValue]]:
    """Validate and sanitize saved trace actions before UI display."""
    value = load_trace(path)
    return cast(
        list[dict[str, JsonValue]],
        safe_value([e.model_dump(mode="json") for e in value.events], secrets),
    )
