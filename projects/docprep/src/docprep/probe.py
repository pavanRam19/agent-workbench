"""Small live check that each configured model returns a usable DocPrep tool call."""

from pathlib import Path

from docprep.config import Settings
from docprep.llm import BudgetExhausted, Message, RoutedClient
from docprep.models import BoundaryModel
from docprep.tools.corpus_tools import build_registry
from docprep.workspace import Workspace

_MAX_UNCONFIGURED = 4

# Synthetic and already past the first step, so tool-result history is exercised too.
_HISTORY: list[Message] = [
    {"role": "system", "content": "Act only by calling one tool. Follow the next recommendation."},
    {"role": "user", "content": "Prepare this synthetic collection."},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "probe-1",
                "type": "function",
                "function": {"name": "scan", "arguments": '{"why":"Find the documents."}'},
            }
        ],
    },
    {
        "role": "tool",
        "tool_call_id": "probe-1",
        "content": '{"ok":true,"result":{"documents":3,"active":3,"next":"Call parse without '
        'doc_ids to extract every active document."}}',
    },
]


class ProbeResult(BoundaryModel):
    """Safe outcome only: no reply text, arguments or provider messages."""

    provider: str
    model: str | None = None
    usable: bool = False
    code: str = "ok"
    tool: str | None = None
    elapsed_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None


def probe(client: RoutedClient) -> list[ProbeResult]:
    """Send one inference per model, without retries, until done or out of budget."""
    client.preflight()
    registry = build_registry(
        Workspace(Path(), Settings()), Path(), "probe", False, on_publish=lambda: None
    )
    results: list[ProbeResult] = []
    for profile in client.routes():
        try:
            credential = client.credential(profile)
            models = client.candidates(profile)
        except BudgetExhausted:
            results.append(ProbeResult(provider=profile.name, code="budget_exhausted"))
            return results
        except Exception as error:
            code = client.fail(profile, None, error)
            results.append(ProbeResult(provider=profile.name, code=code))
            continue
        for model in models[: len(profile.free_models) or _MAX_UNCONFIGURED]:
            result = ProbeResult(provider=profile.name, model=model)
            results.append(result)
            started = client.clock()
            try:
                client.verify(profile, model)
                reply = client.send(profile, model, credential, _HISTORY, registry.schemas())
            except BudgetExhausted:
                result.code = "budget_exhausted"
                return results
            except Exception as error:
                result.code = client.fail(profile, model, error)
                if result.code == "account_rate_limited":
                    break
                continue
            finally:
                result.elapsed_ms = round((client.clock() - started) * 1000)
            if reply.usage_available:
                result.input_tokens, result.output_tokens = reply.input_tokens, reply.output_tokens
            if reply.calls and all(registry.accepts(c.name, c.arguments) for c in reply.calls):
                result.usable, result.tool = True, reply.calls[0].name
            else:
                result.code = "unusable_tool_call"
    return results
