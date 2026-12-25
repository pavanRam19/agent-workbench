"""Exercise installed LiteLLM Router with fake HTTP: actual tool-call wire boundary."""

import json

import httpx
import pytest
from pydantic import JsonValue

from docprep.config import Profile
from docprep.llm import LiteTransport, Message, adapt


@pytest.mark.parametrize("status", [200, 429])
def test_installed_router_actual_tool_call_and_no_hidden_retry(
    monkeypatch, status, recwarn, capsys
):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LITELLM_TELEMETRY", "False")
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    # Import after local-only flags, and fake the native SDK transport, not Router itself.
    from litellm.exceptions import RateLimitError  # noqa: PLC0415 - after privacy flags

    seen = []

    def handle(request):
        seen.append(json.loads(request.content))
        if status == 429:
            return httpx.Response(429, json={"error": {"message": "synthetic quota"}})
        return httpx.Response(
            200,
            json={
                "id": "synthetic-completion",
                "object": "chat.completion",
                "created": 1,
                "model": "existing",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "reasoning_content": "DO_NOT_RETAIN",
                            "tool_calls": [
                                {
                                    "id": "scan-1",
                                    "type": "function",
                                    "function": {
                                        "name": "scan",
                                        "arguments": '{"why":"Inspect collection"}',
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    profile = Profile(
        name="local", base_url="http://localhost:1234/v1", model="existing", hosted=False
    )
    transport = LiteTransport(http_transport=httpx.MockTransport(handle))
    history: list[Message] = [{"role": "user", "content": "Inspect synthetic collection"}]
    tools: list[dict[str, JsonValue]] = [
        {
            "type": "function",
            "function": {
                "name": "scan",
                "parameters": {
                    "type": "object",
                    "properties": {"why": {"type": "string"}},
                    "required": ["why"],
                },
            },
        }
    ]
    if status == 429:
        with pytest.raises(RateLimitError):
            transport.chat(profile, "existing", "local-no-key", history, tools, 64)
    else:
        reply = adapt(transport.chat(profile, "existing", "local-no-key", history, tools, 64))
        assert reply.calls[0].name == "scan" and reply.calls[0].id == "scan-1"
        assert "DO_NOT_RETAIN" not in reply.model_dump_json()
    assert len(seen) == 1
    assert seen[0]["messages"] == history and seen[0]["tools"] == tools
    assert not recwarn
    assert "DO_NOT_RETAIN" not in capsys.readouterr().err
