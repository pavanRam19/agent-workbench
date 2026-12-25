"""Hand-written bounded tool-calling loop with full history and code-enforced finish."""

import copy
import json
import logging
import re
from typing import cast

from pydantic import JsonValue

from docprep.agent.progress import Display, result_data, tool_failed
from docprep.agent.prompts import SYSTEM
from docprep.agent.trace import Trace
from docprep.checks.pii import sanitize
from docprep.llm import Budget, BudgetExhausted, ChatClient, Message, RoutedClient, adapt
from docprep.logging import OperationalLog
from docprep.output.writer import safe_value
from docprep.tools.registry import Registry


def run_loop(
    client: ChatClient,
    registry: Registry,
    task: str,
    trace: Trace,
    budget: Budget,
    max_steps: int,
    log: OperationalLog,
    display: Display | None = None,
) -> bool:
    """Isolated malformed calls recover; three consecutive tool errors terminate."""
    messages: list[Message] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": sanitize(task, trace.secrets)},
    ]
    display = display or Display(trace)
    errors = 0
    seen: set[str] = set()
    for step in range(1, max_steps + 1):
        if not isinstance(client, RoutedClient):
            budget.admit()
        trace.histories[str(step)] = copy.deepcopy(messages)
        display.step = step
        display.send("query", {"messages": cast(JsonValue, trace.histories[str(step)])})
        reply = adapt(client.complete(messages, registry.schemas()), trace.secrets)
        if isinstance(client, RoutedClient):
            trace.secrets = tuple({*trace.secrets, *client.secrets})
        else:
            budget.add_usage(reply)
        if budget.max_tokens is not None and budget.tokens > budget.max_tokens:
            raise BudgetExhausted("token_budget_exceeded")
        response: dict[str, JsonValue] = {
            "content": reply.content[:1000],
            "calls": [call.name[:80] for call in reply.calls[:20]],
        }
        trace.last_response = {"step": step, **response}
        if isinstance(client, RoutedClient):
            provider, model = client.used[-1]
            response |= {
                "provider": provider,
                "model": model,
                "input_tokens": reply.input_tokens if reply.usage_available else None,
                "output_tokens": reply.output_tokens if reply.usage_available else None,
            }
        display.send("response", response)
        if not reply.calls:
            messages.append({"role": "assistant", "content": reply.content[:1000]})
            messages.append(
                {"role": "user", "content": "Use a tool; completion requires export/finish."}
            )
            errors += 1
            if errors >= 3:
                return False
            continue
        # One assistant message holds every call, preserving provider history semantics.
        calls: list[JsonValue] = []
        for index, call in enumerate(reply.calls[:20]):
            identity = call.id
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", identity) or identity in seen:
                # Some providers send IDs like `scan:0` or reuse them; history needs unique ones.
                identity = f"renamed-{step}-{index}"
            seen.add(identity)
            calls.append(
                {
                    "id": identity,
                    "type": "function",
                    "function": {
                        "name": call.name[:80],
                        "arguments": sanitize(call.arguments[:10000], trace.secrets),
                    },
                }
            )
        messages.append({"role": "assistant", "content": reply.content[:1000], "tool_calls": calls})
        done = False
        for raw in calls:
            assert isinstance(raw, dict) and isinstance(raw["function"], dict)
            function = raw["function"]
            name, arguments = str(function["name"]), str(function["arguments"])
            why = "invalid call: use tool schema with nonempty rationale"
            action_arguments: dict[str, JsonValue] = {"invalid_json": True}
            try:
                data = cast(object, json.loads(arguments))
                if isinstance(data, dict):
                    action_arguments = cast(dict[str, JsonValue], data)
                    rationale = cast(dict[str, object], data).get("why")
                    if isinstance(rationale, str) and rationale.strip():
                        why = sanitize(rationale, trace.secrets)[:400]
            except json.JSONDecodeError:
                pass
            shown = name if name in registry.tools else "unknown"
            call_id = cast(str, raw["id"])
            display.send(
                "tool_call",
                {"call_id": call_id, "tool": shown, "why": why, "arguments": action_arguments},
            )
            result = registry.execute(name, arguments)
            nested = result.get("result")
            failed = tool_failed(cast(dict[str, JsonValue], result))
            if failed:
                errors += 1
            else:
                errors = 0
            safe_result = cast(dict[str, JsonValue], safe_value(result, trace.secrets))
            text = json.dumps(safe_result, ensure_ascii=False)
            if len(text) > 16000:
                text = json.dumps({"error": "result_limit", "next": "use bounded batch or status"})
            messages.append({"role": "tool", "tool_call_id": raw["id"], "content": text})
            display.send("tool_result", result_data(call_id, shown, json.loads(text)))
            trace.emit(
                {
                    "step": step,
                    "tool": shown,
                    "call_id": call_id,
                    "why": why,
                    "result": json.loads(text),
                    "arguments": action_arguments,
                    "assistant_content": reply.content[:1000],
                }
            )
            log.event(
                "tool_failed" if failed else "tool_completed",
                level=logging.WARNING if failed else logging.INFO,
                step=step,
                tool=shown,
                counts={"errors": errors},
            )
            # Later mutations in this assistant batch invalidate an earlier finish.
            done = (
                name == "finish"
                and isinstance(nested, dict)
                and (cast(dict[str, object], nested).get("done") is True)
            )
            if errors >= 3:
                return False
        if done:
            return True
    return False
