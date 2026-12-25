"""Independent-review regressions: real Router on fake HTTP, never live."""

import copy
import json
import warnings

import httpx
import pytest
from openai import OpenAIError

from docprep.config import Profile, Settings, load_settings
from docprep.llm import (
    Budget,
    BudgetExhausted,
    LiteTransport,
    Message,
    RoutedClient,
    RouteUnavailable,
)
from docprep.parsing.html import parse_html
from docprep.workspace import Workspace


@pytest.mark.parametrize(
    "error",
    [
        "Conversation roles must alternate user/assistant",
        "user and assistant roles should be alternating",
        "last message must be a user message",
        "redirect307",
        "redirect308",
        "second-pass-retry",
    ],
)
def test_actual_router_every_send_guarded_and_history_unchanged(error):
    seen = []
    history: list[Message] = [
        {"role": "user", "content": "Inspect"},
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "a",
                    "type": "function",
                    "function": {"name": "scan", "arguments": '{"why":"inspect"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "a", "content": "{}"},
    ]
    saved = copy.deepcopy(history)

    def handle(request):
        seen.append(json.loads(request.content))
        if error.startswith("redirect"):
            return httpx.Response(
                int(error[-3:]),
                headers={"Location": "https://openrouter.ai/api/v1/chat/completions"},
            )
        message = (
            "Conversation roles must alternate user/assistant"
            if error == "second-pass-retry" and len(seen) == 1
            else error
        )
        return httpx.Response(400 if len(seen) == 1 else 429, json={"error": {"message": message}})

    budget = Budget(max_requests=1)
    transport = LiteTransport(budget=budget, http_transport=httpx.MockTransport(handle))
    profile = Profile(
        name="local", base_url="http://localhost:1234/v1", model="existing", hosted=False
    )
    with pytest.raises((BudgetExhausted, RouteUnavailable, OpenAIError)):
        transport.chat(profile, "existing", "synthetic-key", history, [], 64)
    assert len(seen) == budget.requests == 1
    assert seen[0]["messages"] == history == saved


def test_actual_router_warning_and_debug_do_not_leak_hidden_fields(capsys, recwarn):
    import io  # noqa: PLC0415 - deliberately installed provider integration
    import logging  # noqa: PLC0415

    from docprep.llm import adapt  # noqa: PLC0415

    secret = "opaque_synthetic_credential"
    marker = "DO_NOT_RETAIN"
    payload = {
        "id": "safe",
        "object": "chat.completion",
        "created": 1,
        "model": "synthetic",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "visible",
                    "reasoning_content": marker + " " + secret,
                },
            }
        ],
        "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
    }
    wire = httpx.MockTransport(lambda request: httpx.Response(200, json=payload, request=request))
    transport = LiteTransport(http_transport=wire)
    profile = Profile(
        name="local", base_url="http://localhost:8181/v1", model="synthetic", hosted=False
    )
    root = logging.getLogger()
    level = root.level
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        reply = adapt(
            transport.chat(
                profile, "synthetic", secret, [{"role": "user", "content": "safe"}], [], 32
            ),
            (secret,),
        )
        root.warning("ordinary diagnostic remains visible")
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    assert reply.content == "visible" and transport.diagnostic_count > 0
    assert not recwarn
    captured = capsys.readouterr()
    logs = output.getvalue() + captured.out + captured.err
    assert marker not in logs and secret not in logs
    assert "ordinary diagnostic remains visible" in logs


@pytest.mark.parametrize(
    "url,hosted,model",
    [
        ("http://openrouter.ai/api/v1", True, "x:free"),
        ("https://user@openrouter.ai/api/v1", True, "x:free"),
        ("https://openrouter.ai:444/api/v1", True, "x:free"),
        ("https://openrouter.ai/other", True, "x:free"),
        ("http://localhost:1234/v1", False, "MODEL:CLOUD"),
        ("http://localhost:1234/v1", False, "model@GROQ"),
        ("http://localhost:1234/v1", False, "model@OPENROUTER"),
    ],
)
def test_unsafe_routes_refused_before_send(url, hosted, model):
    p = Profile(name="a", base_url=url, hosted=hosted, model=model, free_eligible=True)
    r = RoutedClient(Settings(profiles={"a": p}, routes=["a"]), Budget(), allow_hosted=True)
    with pytest.raises(RouteUnavailable):
        r.complete([], [])
    assert r.budget.requests == 0


def test_html_pre_code_inline_coordinates():
    parsed = parse_html(
        b"<h1>Guide</h1><p>Hello <b>world</b>!</p>"
        b"<pre><code>    x = 1\n        y = 2\n</code></pre>"
    )
    assert "Hello world!" in parsed.text
    assert "    x = 1\n        y = 2\n" in parsed.text
    block = next(b for b in parsed.blocks if b.kind == "code")
    assert parsed.text[block.span.start : block.span.end].startswith("    x")


def test_mandatory_scanned_quarantine_cannot_be_disabled(tmp_path):
    from docprep.parsing.base import Parsed  # noqa: PLC0415

    (tmp_path / "a.txt").write_text("placeholder", encoding="utf-8")
    w = Workspace(tmp_path, Settings())
    w.scan()
    w.parse()
    w.clean()
    w.find_duplicates()
    item = w.active()[0]
    item.parsed = Parsed("", [], "pdfplumber", ["needs_ocr"], pages=1, quality=0)
    from docprep.tools.corpus_tools import build_registry  # noqa: PLC0415

    registry = build_registry(w, tmp_path.parent / "output", "synthetic", False, lambda: None)
    result = registry.execute(
        "check", '{"why":"Try optional quality bypass","quarantine_quality":false}'
    )
    assert result["ok"] is True
    assert item.document.quarantine_reason == "needs_ocr"


def test_local_credentials_preflight_before_discovery(monkeypatch):
    monkeypatch.delenv("SYNTHETIC_MISSING_KEY", raising=False)
    p = Profile(
        name="a",
        base_url="https://openrouter.ai/api/v1",
        model="auto_free_tools",
        api_key_env="SYNTHETIC_MISSING_KEY",
    )
    seen = []
    http = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: (seen.append(req), httpx.Response(200, json={"data": []}))[1]
        )
    )
    r = RoutedClient(
        Settings(profiles={"a": p}, routes=["a"]), Budget(), allow_hosted=True, http=http
    )
    with pytest.raises(RouteUnavailable):
        r.complete([], [])
    assert seen == [] and r.budget.requests == 0


def test_explicit_api_preset_pins_final_policy():
    settings = load_settings(overrides={"chunk_preset": "small"})
    assert settings.chunking_pinned and settings.chunking.target_tokens == 250


def test_unrelated_warnings_not_globally_suppressed():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warnings.warn("unrelated application diagnostic", UserWarning, stacklevel=1)
    assert len(caught) == 1


@pytest.mark.parametrize("present", [True, False])
def test_no_tool_reply_accepts_null_or_absent_calls(present):
    from docprep.llm import adapt  # noqa: PLC0415 - typed inward boundary

    message: dict[str, object] = {"role": "assistant", "content": "visible"}
    if present:
        message["tool_calls"] = None
    reply = adapt({"choices": [{"message": message}]})
    assert reply.content == "visible" and reply.calls == []


@pytest.mark.parametrize("calls", ["not-a-list", {}, [None], [{"id": "bad"}]])
def test_no_tool_normalization_still_rejects_malformed_calls(calls):
    from pydantic import ValidationError  # noqa: PLC0415 - boundary assertion

    from docprep.llm import adapt  # noqa: PLC0415

    with pytest.raises(ValidationError):
        adapt({"choices": [{"message": {"content": "visible", "tool_calls": calls}}]})
