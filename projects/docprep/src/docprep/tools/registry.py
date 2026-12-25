"""Pydantic tool schemas and recoverable actionable boundary errors."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar, cast

from pydantic import Field, JsonValue, ValidationError, field_validator

from docprep.models import BoundaryModel


class Arguments(BoundaryModel):
    """Every actual tool action requires a concise public rationale."""

    why: str = Field(
        min_length=1, max_length=400, description="One short public sentence: why this action now."
    )

    @field_validator("why")
    @classmethod
    def nonempty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("why must be nonempty")
        return value


T = TypeVar("T", bound=Arguments)


@dataclass
class _Tool(Generic[T]):
    schema: type[T]
    handler: Callable[[T], object]
    description: str = ""

    def execute(self, data: object) -> object:
        return self.handler(self.schema.model_validate(data))


def _compact(schema: dict[str, object]) -> dict[str, JsonValue]:
    """Drop generated titles and class docstrings; every request resends these schemas."""

    def strip(value: object) -> object:
        if isinstance(value, dict):
            return {
                key: strip(item)
                for key, item in cast(dict[str, object], value).items()
                if not (key == "title" and isinstance(item, str))
            }
        if isinstance(value, list):
            return [strip(item) for item in cast(list[object], value)]
        return value

    result = cast(dict[str, JsonValue], strip(schema))
    result.pop("description", None)
    return result


class Registry:
    """Typed registration; fatal provenance/OSError failures are deliberately not caught."""

    def __init__(self) -> None:
        self.tools: dict[str, _Tool[Arguments]] = {}

    def register(
        self, name: str, schema: type[T], handler: Callable[[T], object], description: str = ""
    ) -> None:
        self.tools[name] = cast(_Tool[Arguments], _Tool(schema, handler, description))

    def schemas(self) -> list[dict[str, JsonValue]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": tool.description or "Run " + name + ".",
                    "parameters": _compact(tool.schema.model_json_schema()),
                },
            }
            for name, tool in self.tools.items()
        ]

    def accepts(self, name: str, arguments: str) -> bool:
        """Validate a proposed call without running it."""
        try:
            self.tools[name].schema.model_validate_json(arguments)
        except (KeyError, ValidationError):
            return False
        return True

    def execute(self, name: str, arguments: str) -> dict[str, object]:
        if name not in self.tools:
            return {
                "error": "unknown_tool",
                "next": "choose a registered tool",
                "options": list(self.tools),
            }
        try:
            data = json.loads(arguments)
            result = self.tools[name].execute(data)
            return {"ok": True, "result": result}
        except json.JSONDecodeError:
            return {"error": "invalid_arguments", "next": "send arguments as one JSON object"}
        except ValidationError as error:
            # Field names and error types only: input values stay out of the history.
            return {
                "error": "invalid_arguments",
                "fields": [
                    {
                        "field": ".".join(str(part) for part in item["loc"])[:80],
                        "problem": item["type"],
                    }
                    for item in error.errors(include_input=False, include_context=False)[:5]
                ],
                "next": "correct these fields; why is always required",
            }
        except ValueError as error:
            # Workspace messages are code-owned actionable contracts, not parser/provider text.
            return {"error": "prerequisite_or_selection", "next": str(error)[:300]}
