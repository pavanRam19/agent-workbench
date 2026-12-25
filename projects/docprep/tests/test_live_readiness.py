"""Offline behavior a real model depends on: failover, output limits, tool guidance."""

import json
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from docprep.agent.scripted import ScriptedClient
from docprep.agent.trace import replay
from docprep.api import run_hygiene
from docprep.chunking.structure import token_count
from docprep.cli import app
from docprep.config import Profile, Settings, load_settings
from docprep.llm import (
    Budget,
    LiteTransport,
    Message,
    Reply,
    RoutedClient,
    RouteUnavailable,
    ToolCall,
)
from docprep.models import RunRequest
from docprep.probe import probe
from docprep.samples import generate_samples
from docprep.tools.corpus_tools import build_registry
from docprep.workspace import Workspace

HISTORY: list[Message] = [{"role": "user", "content": "Inspect synthetic collection"}]
FREE = {"prompt": "0", "completion": "0"}


class Provider:
    """Fake OpenRouter/Groq wire: scripted chat responses keyed by requested model."""

    def __init__(self, replies, parameters=("tools", "max_tokens"), reasoning=None):
        self.replies = {model: list(items) for model, items in replies.items()}
        self.parameters = list(parameters)
        self.reasoning = reasoning
        self.gets, self.posts = [], []
        self.unusable: set[str] = set()

    def __call__(self, request):
        if request.method == "GET":
            self.gets.append(request.url.path)
            entry = {"pricing": FREE, "supported_parameters": self.parameters}
            if request.url.path.endswith("/endpoints"):
                model = request.url.path.split("/models/")[1].removesuffix("/endpoints")
                route = {**entry, "status": -2 if model in self.unusable else 0}
                return httpx.Response(200, json={"data": {"id": model, "endpoints": [route]}})
            data = [{"id": m, "reasoning": self.reasoning, **entry} for m in self.replies]
            return httpx.Response(200, json={"data": data})
        body = json.loads(request.content)
        self.posts.append(body)
        items = self.replies[body["model"]]
        item = items.pop(0) if len(items) > 1 else items[0]
        return item(request) if callable(item) else item

    def models(self):
        return [body["model"] for body in self.posts]


def ok(content=None, finish="tool_calls", name="scan", call_id="c1", arguments=None):
    calls = [
        {
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": arguments or '{"why":"look"}'},
        }
    ]
    return httpx.Response(
        200,
        json={
            "id": "x",
            "object": "chat.completion",
            "created": 1,
            "model": "synthetic",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish,
                    "message": {
                        "role": "assistant",
                        "content": content,
                        "tool_calls": calls if finish == "tool_calls" else None,
                    },
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


def limited(message="Provider returned error", **headers):
    return httpx.Response(429, headers=headers, json={"error": {"message": message}})


def client(monkeypatch, provider, *, models, groq=False, budget=None, **profile):
    monkeypatch.setenv("SYNTHETIC_KEY", "opaque_synthetic_value")
    profiles = {
        "router": Profile(
            name="router",
            base_url="https://openrouter.ai/api/v1",
            model="auto_free_tools",
            free_models=models,
            api_key_env="SYNTHETIC_KEY",
            **profile,
        )
    }
    if groq:
        profiles["groq"] = Profile(
            name="groq",
            base_url="https://api.groq.com/openai/v1",
            model="groq-model",
            api_key_env="SYNTHETIC_KEY",
            free_eligible=True,
            tpm=8000,
            max_output_tokens=1024,
            max_quota_wait=65,
        )
    now = [0.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    transport = httpx.MockTransport(provider)
    routed = RoutedClient(
        Settings(profiles=profiles, routes=list(profiles)),
        budget or Budget(),
        allow_hosted=True,
        transport=LiteTransport(http_transport=transport),
        http=httpx.Client(transport=transport),
        clock=lambda: now[0],
        sleep=sleep,
    )
    return routed, sleeps


def test_preferred_order_beats_alphabetical_and_working_model_is_kept(monkeypatch):
    provider = Provider({"a/first:free": [ok()], "z/best:free": [ok()]})
    routed, _ = client(monkeypatch, provider, models=["z/best:free"])
    routed.complete(HISTORY, [])
    routed.complete(HISTORY, [])
    assert provider.models() == ["z/best:free"] * 2
    assert len(provider.gets) == 2


def test_rate_limited_model_switches_without_waiting_or_losing_history(monkeypatch):
    provider = Provider({"a/one:free": [limited()], "a/two:free": [ok()]})
    routed, sleeps = client(monkeypatch, provider, models=["a/one:free", "a/two:free"])
    assert routed.complete(HISTORY, []).calls[0].name == "scan"
    routed.complete(HISTORY, [])
    assert provider.models() == ["a/one:free", "a/two:free", "a/two:free"]
    assert all(body["messages"] == HISTORY for body in provider.posts)
    assert sleeps == []
    failed = [r for r in routed.attempt_records if r.outcome == "failed"]
    assert [(r.model, r.error_code) for r in failed] == [("a/one:free", "rate_limited")]
    assert routed.budget.requests == len(provider.gets) + len(provider.posts)


def test_account_wide_limit_skips_remaining_models_and_uses_groq(monkeypatch):
    message = "Rate limit exceeded: free-models-per-day opaque_private_text"
    provider = Provider(
        {"a/one:free": [limited(message)], "a/two:free": [ok()], "groq-model": [ok()]}
    )
    routed, _ = client(monkeypatch, provider, models=["a/one:free", "a/two:free"], groq=True)
    routed.complete(HISTORY, [])
    routed.complete(HISTORY, [])
    assert provider.models() == ["a/one:free", "groq-model", "groq-model"]
    assert routed.attempt_records[2].error_code == "account_rate_limited"
    assert "opaque_private_text" not in str(routed.attempt_records)


def test_provider_retry_after_survives_the_library(monkeypatch):
    provider = Provider({"groq-model": [limited(**{"Retry-After": "7"}), ok()]})
    routed, sleeps = client(monkeypatch, provider, models=[], groq=True)
    routed.settings.routes.remove("router")
    routed.complete(HISTORY, [])
    assert sleeps == [7]


def test_token_per_minute_quota_waits_a_bounded_minute(monkeypatch):
    provider = Provider({"groq-model": [ok()]})
    routed, sleeps = client(monkeypatch, provider, models=[], groq=True)
    routed.settings.routes.remove("router")
    large: list[Message] = [{"role": "user", "content": "word " * 4000}]
    routed.complete(large, [])
    routed.complete(large, [])
    assert sleeps == [60]


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (lambda _: ok(content="partial", finish="length"), "output_limit_reached"),
        (lambda _: ok(content="", finish="stop"), "empty_response"),
    ],
)
def test_truncated_or_empty_reply_is_a_named_failure(monkeypatch, reply, code):
    provider = Provider({"a/one:free": [reply], "a/two:free": [ok()]})
    routed, _ = client(monkeypatch, provider, models=["a/one:free", "a/two:free"])
    assert routed.complete(HISTORY, []).calls
    failed = next(r for r in routed.attempt_records if r.outcome == "failed")
    assert failed.error_code == code and failed.output_tokens == 5


@pytest.mark.parametrize(
    ("parameters", "reasoning", "disabled"),
    [
        (("tools", "reasoning"), {"mandatory": False}, True),
        (("tools", "reasoning"), {"mandatory": True}, False),
        (("tools",), None, False),
    ],
)
def test_output_cap_and_optional_reasoning_on_the_wire(
    monkeypatch, parameters, reasoning, disabled
):
    provider = Provider({"a/one:free": [ok()]}, parameters, reasoning)
    routed, _ = client(
        monkeypatch, provider, models=["a/one:free"], max_output_tokens=2048, timeout=45
    )
    routed.complete(HISTORY, [])
    body = provider.posts[0]
    assert body["max_tokens"] == 2048
    assert (body.get("reasoning") == {"enabled": False}) is disabled
    assert body["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}


def test_all_models_failing_is_bounded_and_refused(monkeypatch):
    provider = Provider({f"a/m{i}:free": [limited()] for i in range(8)})
    routed, _ = client(monkeypatch, provider, models=[f"a/m{i}:free" for i in range(8)])
    with pytest.raises(RouteUnavailable):
        routed.complete(HISTORY, [])
    assert len(provider.posts) == 4


def test_unusable_endpoints_do_not_end_failover_early(monkeypatch):
    models = ["a/one:free", "a/two:free", "a/three:free"]
    provider = Provider({model: [ok()] for model in models})
    provider.unusable = set(models[:2])
    routed, _ = client(monkeypatch, provider, models=models)
    assert routed.complete(HISTORY, []).calls
    assert provider.models() == ["a/three:free"]
    assert routed.budget.requests == len(provider.gets) + len(provider.posts) == 5


def test_repeated_lookup_failure_renews_the_cooldown(monkeypatch):
    provider = Provider({"a/one:free": [ok()], "a/two:free": [ok()]})
    routed, _ = client(monkeypatch, provider, models=["a/one:free", "a/two:free"])
    verify = routed.verify

    def flaky(profile, model):
        if model == "a/one:free":
            raise httpx.ConnectError("synthetic")
        verify(profile, model)

    monkeypatch.setattr(routed, "verify", flaky)
    routed.model_cooldowns["a/one:free"] = -1.0
    routed.complete(HISTORY, [])
    assert routed.model_cooldowns["a/one:free"] == 120
    assert provider.models() == ["a/two:free"]


def corpus(tmp_path):
    inputs, key = generate_samples(tmp_path / "samples")
    workspace = Workspace(inputs, load_settings())
    return workspace, build_registry(workspace, tmp_path / "out", "r", False, lambda: None), key


def call(registry, tool, **arguments) -> Any:
    return registry.execute(tool, json.dumps({"why": "test", **arguments}))


def test_tool_schemas_describe_purpose_and_arguments(tmp_path):
    _, registry, _ = corpus(tmp_path)
    for schema in registry.schemas():
        function: Any = schema["function"]
        assert len(function["description"]) > 40 and "Validated corpus" not in str(function)
        for name, detail in function["parameters"]["properties"].items():
            assert detail.get("description"), (function["name"], name)


def test_hints_follow_evidence_through_every_stage(tmp_path):
    workspace, registry, _ = corpus(tmp_path)
    assert "scan" in str(workspace.status()["next"])
    result = call(registry, "scan")["result"]
    assert "parse" in result["next"] and "missing" not in result
    garbled = next(
        key for key, i in workspace.items.items() if "garbled" in i.document.path.as_posix()
    )
    result = call(registry, "parse")["result"]
    assert garbled in result["next"] and "pdfium" in result["next"]
    result = call(registry, "parse", doc_ids=[garbled], parser="pdfium")["result"]
    assert "clean" in result["next"] and "pdfium" not in result["next"]
    assert "find_duplicates" in call(registry, "clean")["result"]["next"]
    result = call(registry, "find_duplicates")["result"]
    near = next(g for g in result["groups"] if not g["exact"] and g["similarity"] >= 0.9)
    assert near["id"] in result["next"] and "inspect" in result["next"]
    call(registry, "inspect", group_id=near["id"])
    result = call(registry, "resolve_duplicate", group_id=near["id"], keeper=near["keeper"])
    assert "check" in result["result"]["next"]


def test_status_pages_every_document_id(tmp_path):
    workspace, registry, _ = corpus(tmp_path)
    call(registry, "scan")
    first = call(registry, "status", list_documents=True)["result"]
    second = call(registry, "status", list_documents=True, offset=first["next_offset"])["result"]
    listed = [d["doc_id"] for d in first["listing"] + second["listing"]]
    assert sorted(listed) == sorted(workspace.items) and second["next_offset"] is None


def test_argument_errors_name_the_field_not_the_value(tmp_path):
    _, registry, _ = corpus(tmp_path)
    error = registry.execute("parse", '{"why":"x","doc_ids":"opaque_private_value","extra":1}')
    assert error["error"] == "invalid_arguments"
    assert "doc_ids" in str(error) and "extra" in str(error)
    assert "opaque_private_value" not in str(error)
    call(registry, "scan")
    assert "omit" in str(call(registry, "parse", doc_ids=[]))


def test_foreign_call_ids_execute_and_replay(tmp_path):
    """Some providers send `functions.scan:0` and reuse it on later turns."""

    class Foreign(ScriptedClient):
        def complete(self, messages, tools):
            reply = super().complete(messages, tools)
            return Reply(
                calls=[
                    ToolCall(id="functions.tool:0", name=c.name, arguments=c.arguments)
                    for c in reply.calls
                ]
            )

    inputs = tmp_path / "in"
    inputs.mkdir()
    (inputs / "a.txt").write_text("Synthetic guidance " * 100, encoding="utf-8")
    result = run_hygiene(
        RunRequest(task="prepare", input_dir=inputs, output_dir=tmp_path / "out"), client=Foreign()
    )
    assert result.outcome == "done"
    events = replay(result.output_paths["trace"])
    assert len({str(e["call_id"]) for e in events}) == len(events) == 9


def test_complete_corpus_run_fits_groq_token_quota(tmp_path):
    inputs, _ = generate_samples(tmp_path / "samples")
    groq = load_settings().profiles["groq_free"]
    assert groq.tpm
    sizes = []

    class Measured(ScriptedClient):
        def complete(self, messages, tools):
            sizes.append(token_count(str(messages) + str(tools)) + groq.max_output_tokens)
            return super().complete(messages, tools)

    result = run_hygiene(
        RunRequest(task="prepare", input_dir=inputs, output_dir=tmp_path / "out"),
        client=Measured(),
    )
    assert result.outcome == "done"
    assert max(sizes) <= groq.tpm, sizes


def test_groq_needs_explicit_free_tier_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "opaque_synthetic_value")
    (tmp_path / "in").mkdir()
    seen = []

    def refuse(self, messages, tools):
        seen.append(self.settings.profiles["groq_free"].free_eligible)
        raise RouteUnavailable("no_available_permitted_free_route")

    monkeypatch.setattr(RoutedClient, "complete", refuse)
    for confirmed in (False, True):
        run_hygiene(
            RunRequest(
                task="prepare",
                input_dir=tmp_path / "in",
                output_dir=tmp_path / "out",
                profile="groq_free",
                allow_hosted=True,
                confirm_groq_free_tier=confirmed,
            )
        )
    assert seen == [True]


def test_cli_env_file_is_opt_in_and_never_printed(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("DOCPREP_UNUSED", "x")
    (tmp_path / "in").mkdir()
    env = tmp_path / "local.env"
    env.write_text("OPENROUTER_API_KEY=opaque_dotenv_value\n", encoding="utf-8")
    seen = []

    def refuse(self, messages, tools):
        seen.append("opaque_dotenv_value" in self.secrets)
        raise RouteUnavailable("no_available_permitted_free_route")

    monkeypatch.setattr(RoutedClient, "complete", refuse)
    base = ["run", str(tmp_path / "in"), str(tmp_path / "out"), "--allow-hosted"]
    without = CliRunner().invoke(app, base)
    with_file = CliRunner().invoke(app, [*base, "--env-file", str(env)])
    assert seen == [True]
    assert "opaque_dotenv_value" not in without.output + with_file.output
    saved = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "out/runs").iterdir())
    assert "opaque_dotenv_value" not in saved


def test_probe_tests_each_model_once_with_tool_history(monkeypatch):
    provider = Provider(
        {
            "a/good:free": [ok(name="parse")],
            "a/unknown:free": [ok(name="made_up")],
            "a/limited:free": [limited()],
        }
    )
    models = ["a/good:free", "a/unknown:free", "a/limited:free"]
    routed, _ = client(monkeypatch, provider, models=models, budget=Budget(max_requests=10))
    results = probe(routed)
    assert [(r.model, r.usable, r.code) for r in results] == [
        ("a/good:free", True, "ok"),
        ("a/unknown:free", False, "unusable_tool_call"),
        ("a/limited:free", False, "rate_limited"),
    ]
    assert provider.models() == models and routed.budget.requests == 7
    assert any(m["role"] == "tool" for m in provider.posts[0]["messages"])


def test_probe_stops_at_request_budget(monkeypatch):
    provider = Provider({"a/one:free": [ok(name="parse")], "a/two:free": [ok(name="parse")]})
    routed, _ = client(
        monkeypatch, provider, models=["a/one:free", "a/two:free"], budget=Budget(max_requests=4)
    )
    results = probe(routed)
    assert [r.code for r in results] == ["ok", "budget_exhausted"]
    assert len(provider.gets) + len(provider.posts) == 4


def test_probe_does_not_blame_the_next_provider_for_an_account_limit(monkeypatch):
    provider = Provider({"a/one:free": [limited("free-models-per-day")], "groq-model": [ok()]})
    routed, _ = client(monkeypatch, provider, models=["a/one:free"], groq=True)
    routed.settings.profiles["groq"].api_key_env = "SYNTHETIC_ABSENT_KEY"
    assert [r.code for r in probe(routed)] == [
        "account_rate_limited",
        "hosted_credential_required",
    ]
    assert "groq" not in routed.cooldowns


def test_provider_reply_never_reaches_background_logging(monkeypatch):
    """A background handler outlives the diagnostic filter and can print private reasoning."""
    monkeypatch.setenv("LITELLM_MODE", "PRODUCTION")
    import litellm.utils  # noqa: PLC0415 - import only in production mode

    submitted = []

    class Recorder:
        def submit(self, *args, **kwargs):
            submitted.append(args)

    recorder = Recorder()
    monkeypatch.setattr(litellm.utils, "executor", recorder)
    provider = Provider({"a/one:free": [ok()]})
    routed, _ = client(monkeypatch, provider, models=["a/one:free"])
    assert routed.complete(HISTORY, []).calls
    assert submitted == []
    assert getattr(litellm.utils, "executor") is recorder  # noqa: B009 - untyped export
