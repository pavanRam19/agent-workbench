"""Offline demonstration client; not used or substituted for autonomous live acceptance."""

import json
from typing import cast

from pydantic import JsonValue, TypeAdapter

from docprep.llm import Message, Reply, ToolCall


class ScriptedClient:
    """Deterministic sensible tool sequence for onboarding and offline integration tests."""

    def __init__(self) -> None:
        self.index = 0
        self.pending: list[tuple[str, dict[str, JsonValue]]] = []
        self.fallback_seen: set[str] = set()
        self.actions = [
            "scan",
            "parse",
            "clean",
            "find_duplicates",
            "check",
            "enrich",
            "chunk",
            "export",
            "finish",
        ]

    def complete(self, messages: list[Message], tools: list[dict[str, JsonValue]]) -> Reply:
        if messages and messages[-1].get("role") == "tool":
            content = messages[-1].get("content")
            if isinstance(content, str):
                value = TypeAdapter(dict[str, JsonValue]).validate_json(content)
                state = value.get("result", {})
                if isinstance(state, dict):
                    if self.index == 2 and not self.pending:
                        flags = cast(list[dict[str, JsonValue]], state.get("parser_flags", []))
                        for flag in flags:
                            identity = str(flag["doc_id"])
                            if (
                                float(str(flag["quality"])) < 0.5
                                and "needs_ocr" not in str(flag["observations"])
                                and identity not in self.fallback_seen
                            ):
                                self.fallback_seen.add(identity)
                                self.pending.extend(
                                    [
                                        ("inspect", {"doc_id": identity}),
                                        ("parse", {"doc_ids": [identity], "parser": "pdfium"}),
                                    ]
                                )
                    if self.index == 4 and not self.pending:
                        groups = cast(list[dict[str, JsonValue]], state.get("groups", []))
                        for group in groups:
                            if (
                                not group["exact"]
                                and not group["resolved"]
                                and (float(str(group["similarity"])) >= 0.90)
                            ):
                                self.pending.extend(
                                    [
                                        ("inspect", {"group_id": group["id"]}),
                                        (
                                            "resolve_duplicate",
                                            {"group_id": group["id"], "keeper": group["keeper"]},
                                        ),
                                    ]
                                )
        if self.pending:
            action, arguments = self.pending.pop(0)
            arguments["why"] = "Inspect and resolve evidenced quality or direct duplicates safely."
            return Reply(
                calls=[
                    ToolCall(
                        id=f"extra-{len(messages)}", name=action, arguments=json.dumps(arguments)
                    )
                ]
            )
        action = self.actions[min(self.index, len(self.actions) - 1)]
        self.index += 1
        return Reply(
            calls=[
                ToolCall(
                    id=f"call-{self.index}",
                    name=action,
                    arguments=json.dumps({"why": f"Complete {action} safely."}),
                )
            ]
        )
