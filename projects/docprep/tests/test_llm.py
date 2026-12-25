"""Fake transport/HTTP routing tests; no keys or real provider calls."""

import copy
import json

import httpx
import pytest

from docprep.config import Profile, Settings
from docprep.llm import Budget, BudgetExhausted, Reply, RoutedClient, RouteUnavailable, adapt
from docprep.logging import OperationalLog


def local(name, **kwargs):
    return Profile(
        name=name, base_url="http://localhost:1234/v1", model="existing", hosted=False, **kwargs
    )


class FakeTransport:
    def __init__(self, failures=0):
        self.failures = failures
        self.calls = []

    def chat(self, profile, model, credential, messages, tools, max_tokens):
        self.calls.append((profile.name, copy.deepcopy(messages)))
        if len(self.calls) <= self.failures:
            raise TimeoutError("untrusted private error")
        return Reply(content="visible", input_tokens=5, output_tokens=3)


def test_local_only_run_cannot_fallback_hosted():
    transport = FakeTransport(10)
    profiles = {
        "local": local("local"),
        "hosted": Profile(
            name="hosted",
            base_url="https://api.groq.com/openai/v1",
            model="test",
            free_eligible=True,
        ),
    }
    client = RoutedClient(
        Settings(profiles=profiles, routes=list(profiles)),
        Budget(),
        allow_hosted=False,
        transport=transport,
    )
    with pytest.raises(RouteUnavailable):
        client.complete([], [])
    assert all(name == "local" for name, _ in transport.calls)


def test_failover_preserves_tool_history():
    transport = FakeTransport(2)
    profiles = {"a": local("a"), "b": local("b")}
    budget = Budget()
    client = RoutedClient(
        Settings(profiles=profiles, routes=list(profiles)),
        budget,
        allow_hosted=False,
        transport=transport,
    )
    history = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "id": "one",
                    "type": "function",
                    "function": {"name": "scan", "arguments": '{"why":"inspect"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "one", "content": '{"ok":true}'},
    ]
    client.complete(history, [])
    assert budget.requests == 3
    assert all(messages == history for _, messages in transport.calls)
    assert transport.calls[-1][0] == "b"


def test_budget_exhaustion_prevents_forced_finish():
    transport = FakeTransport(20)
    client = RoutedClient(
        Settings(profiles={"a": local("a")}, routes=["a"]),
        Budget(max_requests=1),
        allow_hosted=False,
        transport=transport,
    )
    with pytest.raises(BudgetExhausted):
        client.complete([], [])
    assert len(transport.calls) == 1


def test_retry_after_and_shared_quota_bucket():
    now = [0.0]
    sleeps = []

    class RateTransport(FakeTransport):
        def chat(self, profile, model, credential, messages, tools, max_tokens):
            if not self.calls:
                self.calls.append(("a", []))
                response = httpx.Response(
                    429,
                    headers={"Retry-After": "7"},
                    request=httpx.Request("POST", "http://localhost"),
                )
                raise httpx.HTTPStatusError("private", request=response.request, response=response)
            return super().chat(profile, model, credential, messages, tools, max_tokens)

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    profiles = {"a": local("a", quota_bucket="shared"), "b": local("b", quota_bucket="shared")}
    transport = RateTransport()
    client = RoutedClient(
        Settings(profiles=profiles, routes=list(profiles)),
        Budget(),
        allow_hosted=False,
        transport=transport,
        clock=lambda: now[0],
        sleep=sleep,
    )
    client.complete([], [])
    assert sleeps == [7]
    assert len(client.attempts["shared"]) == 2


def test_unknown_free_eligibility_or_paid_route_refused():
    for free, price in [(None, None), (True, 1), (False, 0)]:
        profile = Profile(
            name="a",
            base_url="https://api.groq.com/openai/v1",
            model="test",
            free_eligible=free,
            price_in=price,
        )
        transport = FakeTransport()
        client = RoutedClient(
            Settings(profiles={"a": profile}, routes=["a"]),
            Budget(),
            allow_hosted=True,
            transport=transport,
        )
        with pytest.raises(RouteUnavailable):
            client.complete([], [])
        assert not transport.calls


def test_discovery_retries_and_failovers_share_budget(monkeypatch):
    monkeypatch.setenv("SYNTHETIC_KEY", "opaque_synthetic_value")
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={"data": []})

    profile = Profile(
        name="a",
        base_url="https://openrouter.ai/api/v1",
        model="auto_free_tools",
        api_key_env="SYNTHETIC_KEY",
    )
    budget = Budget(max_requests=2)
    client = RoutedClient(
        Settings(profiles={"a": profile}, routes=["a"]),
        budget,
        allow_hosted=True,
        transport=FakeTransport(),
        http=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(RouteUnavailable):
        client.complete([], [])
    assert len(seen) == budget.requests == 2


def test_untrusted_errors_and_replies_cannot_leak_credentials():
    reply = adapt(
        {
            "choices": [
                {
                    "message": {
                        "content": "opaque_value jane@example.test",
                        "reasoning": "hidden",
                        "reasoning_content": "secret",
                    }
                }
            ]
        },
        ("opaque_value",),
    )
    assert reply.content == "[SECRET] [EMAIL]"
    assert "hidden" not in reply.model_dump_json()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (401, "authentication_failed"),
        (403, "provider_rejected"),
        (404, "provider_unavailable"),
        (429, "rate_limited"),
        (500, "provider_unavailable"),
        ("timeout", "timeout"),
        ("connection", "connection_failed"),
        ("malformed", "invalid_response"),
        ("hidden_send", "hidden_send_or_history_rewrite_refused"),
        ("route_dict", "route_unavailable"),
        ("route_list", "route_unavailable"),
    ],
)
def test_failed_attempts_retain_safe_cause_in_manifest_and_log(tmp_path, failure, expected):
    class FailingTransport:
        def chat(self, profile, model, credential, messages, tools, max_tokens):
            if isinstance(failure, int):
                response = httpx.Response(
                    failure, request=httpx.Request("POST", "http://localhost")
                )
                raise httpx.HTTPStatusError(
                    "opaque_private_error", request=response.request, response=response
                )
            if failure == "timeout":
                raise TimeoutError("opaque_private_error")
            if failure == "connection":
                raise httpx.ConnectError("opaque_private_error")
            if failure == "hidden_send":
                raise RouteUnavailable("hidden_send_or_history_rewrite_refused")
            if failure == "route_dict":
                raise RouteUnavailable({"cause": "opaque_private_error"})
            if failure == "route_list":
                raise RouteUnavailable(["opaque_private_error"])
            return {"choices": "opaque_private_error"}

    settings = Settings(profiles={"a": local("a")}, routes=["a"])
    log_path = tmp_path / "run.log.jsonl"
    now = [0.0]
    with OperationalLog(log_path, "synthetic_run", settings.logging) as log:
        client = RoutedClient(
            settings,
            Budget(max_requests=2),
            allow_hosted=False,
            transport=FailingTransport(),
            log=log,
            clock=lambda: now[0],
            sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        )
        with pytest.raises(RouteUnavailable):
            client.complete([], [])
    assert len(client.attempt_records) == 2
    assert all(record.error_code == expected for record in client.attempt_records)
    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert [record["error_code"] for record in records if "error_code" in record] == [
        expected,
        expected,
    ]
    assert "opaque_private_error" not in log_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"opaque_private_error", "invalid_response"),
        (b'{"data":"opaque_private_error"}', "invalid_discovery"),
        (b'["opaque_private_error"]', "invalid_discovery"),
    ],
)
def test_invalid_discovery_never_records_success(tmp_path, monkeypatch, payload, expected):
    monkeypatch.setenv("SYNTHETIC_KEY", "opaque_synthetic_value")
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, content=payload)

    profile = Profile(
        name="a",
        base_url="https://openrouter.ai/api/v1",
        model="auto_free_tools",
        api_key_env="SYNTHETIC_KEY",
    )
    settings = Settings(profiles={"a": profile}, routes=["a"])
    log_path = tmp_path / "run.log.jsonl"
    transport = FakeTransport()
    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OperationalLog(log_path, "synthetic_run", settings.logging) as log,
    ):
        client = RoutedClient(
            settings,
            Budget(max_requests=2),
            allow_hosted=True,
            transport=transport,
            http=http,
            log=log,
        )
        with pytest.raises(RouteUnavailable):
            client.complete([], [])
    assert len(seen) == len(client.attempt_records) == 2
    assert not transport.calls
    assert all(record.stage == "discovery" for record in client.attempt_records)
    assert all(record.outcome == "failed" for record in client.attempt_records)
    assert all(record.error_code == expected for record in client.attempt_records)
    text = log_path.read_text(encoding="utf-8")
    records = [json.loads(line) for line in text.splitlines()]
    assert [record["error_code"] for record in records if "error_code" in record] == [
        expected,
        expected,
    ]
    assert "opaque_private_error" not in text
