"""Offline selected-endpoint checks using real SDK clients with fake transports."""

import json
from pathlib import Path

import httpx
import pytest
from openai import OpenAI

import docprep.check_endpoint as checker
from docprep.check_endpoint import CheckRequest, CheckResult, check_endpoint, main

MODEL = "fixture/model:free"


def chat_response(**changes: object) -> dict[str, object]:
    return {
        "id": "fixture",
        "object": "chat.completion",
        "created": 0,
        "model": "local-model",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}
        ],
        "usage": {"prompt_tokens": 8, "completion_tokens": 1, "total_tokens": 9},
    } | changes


def free_catalog(
    completion: object = "0",
    *,
    parameters: list[str] | None = None,
    reasoning: dict[str, bool] | None = None,
) -> dict[str, object]:
    return {
        "data": [
            {
                "id": MODEL,
                "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                "supported_parameters": ["max_tokens"] if parameters is None else parameters,
                "pricing": {"prompt": "0", "completion": completion},
                "reasoning": reasoning,
            }
        ]
    }


def free_endpoints(
    request_price: object = None,
    *,
    parameters: list[str] | None = None,
    extra_endpoint: dict[str, object] | None = None,
) -> dict[str, object]:
    pricing: dict[str, object] = {"prompt": "0", "completion": "0"}
    if request_price is not None:
        pricing["request"] = request_price
    endpoints: list[dict[str, object]] = [
        {
            "status": 0,
            "supported_parameters": ["max_tokens"] if parameters is None else parameters,
            "pricing": pricing,
        }
    ]
    if extra_endpoint is not None:
        endpoints.append(extra_endpoint)
    return {"data": {"id": MODEL, "endpoints": endpoints}}


def test_selected_local_dispatch_and_client_ownership() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=chat_response())

    with (
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as http,
        OpenAI(api_key="unused", base_url="http://localhost:11434/v1", http_client=http) as client,
    ):
        request = CheckRequest(
            profile="ollama",
            model="local-model",
            query="A custom synthetic query",
            timeout=7,
            max_tokens=32,
        )
        result = check_endpoint(request, client=client)
        assert not client.is_closed()
        assert result.outcome == "success"
        assert (result.input_tokens, result.output_tokens) == (8, 1)
        assert result.cost is None and result.cost_evidence == "unavailable"
    assert len(calls) == 1
    assert calls[0].url == "http://localhost:11434/v1/chat/completions"
    payload = json.loads(calls[0].content)
    assert payload["model"] == "local-model"
    assert payload["messages"] == [{"role": "user", "content": request.query}]
    assert payload["max_tokens"] == 32
    assert calls[0].extensions["timeout"]["read"] == 7
    assert request.query not in result.model_dump_json()


def test_openrouter_free_preflight_and_zero_price_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-token")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/api/v1/models":
            assert "authorization" not in request.headers
            return httpx.Response(200, json=free_catalog())
        if request.method == "GET":
            return httpx.Response(200, json=free_endpoints())
        return httpx.Response(
            200,
            json=chat_response(
                model=MODEL,
                usage={
                    "prompt_tokens": 8,
                    "completion_tokens": 1,
                    "total_tokens": 9,
                    "cost": 0,
                },
            ),
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as http,
        OpenAI(
            api_key="placeholder-token",
            base_url="https://openrouter.ai/api/v1",
            http_client=http,
            max_retries=4,
        ) as client,
    ):
        result = check_endpoint(
            CheckRequest(profile="openrouter_free", model=MODEL, allow_hosted=True),
            client=client,
            metadata_client=http,
        )
    assert result.outcome == "success" and result.cost == 0
    assert result.cost_evidence == "reported"
    assert [request.method for request in calls] == ["GET", "GET", "POST"]
    payload = json.loads(calls[-1].content)
    assert payload["provider"] == {
        "max_price": {"prompt": 0, "completion": 0, "request": 0},
        "require_parameters": True,
        "allow_fallbacks": False,
    }
    assert payload["plugins"] == []
    assert "models" not in payload and "tools" not in payload


@pytest.mark.parametrize("price", ["0.01", "-1", "NaN", "Infinity", "unknown", None])
def test_openrouter_rejects_nonzero_or_invalid_prices_before_inference(
    price: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-token")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(200, json=free_catalog(price))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        result = check_endpoint(
            CheckRequest(profile="openrouter_free", model=MODEL, allow_hosted=True),
            metadata_client=http,
        )
    assert result.outcome == "refused" and result.code == "free_route_unverified"
    assert calls == ["GET"]


def test_openrouter_rejects_paid_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-token")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.url.path == "/api/v1/models":
            return httpx.Response(200, json=free_catalog())
        return httpx.Response(200, json=free_endpoints("0.1"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        result = check_endpoint(
            CheckRequest(profile="openrouter_free", model=MODEL, allow_hosted=True),
            metadata_client=http,
        )
    assert result.code == "free_route_unverified" and calls == ["GET", "GET"]


def test_openrouter_rejects_missing_capability(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-token")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(200, json=free_catalog(parameters=[]))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        result = check_endpoint(
            CheckRequest(profile="openrouter_free", model=MODEL, allow_hosted=True),
            metadata_client=http,
        )
    assert result.code == "free_route_unverified" and calls == ["GET"]


@pytest.mark.parametrize(
    "payload,code",
    [
        ({"profile": "openrouter_free", "model": MODEL}, "hosted_permission_required"),
        ({"profile": "openrouter_free", "allow_hosted": True}, "explicit_model_required"),
        ({"profile": "groq_free", "allow_hosted": True}, "groq_free_tier_confirmation_required"),
        ({"profile": "ollama"}, "invalid_configuration"),
        ({"profile": "unknown"}, "invalid_configuration"),
        ({"profile": "ollama", "model": "fixture:cloud"}, "local_cloud_model_refused"),
    ],
)
def test_refusals_before_network(payload: dict[str, object], code: str) -> None:
    result = check_endpoint(CheckRequest.model_validate(payload))
    assert result.outcome == "refused" and result.code == code


def test_misleading_hosted_flag_and_unverified_provider_refused(tmp_path: Path) -> None:
    yaml = tmp_path / "checker.yaml"
    yaml.write_text(
        "profiles:\n  remote:\n    name: remote\n    base_url: https://example.invalid/v1\n"
        "    model: fixture\n    hosted: false\n",
        encoding="utf-8",
    )
    result = check_endpoint(CheckRequest(profile="remote", config=yaml, allow_hosted=True))
    assert result.outcome == "refused" and result.code == "unverified_hosted_provider"


def test_groq_attestation_and_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("GROQ_API_KEY=placeholder-file-token\n", encoding="utf-8")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["authorization"] == "Bearer placeholder-file-token"
        return httpx.Response(200, json=chat_response())

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(
            api_key="placeholder-file-token",
            base_url="https://api.groq.com/openai/v1",
            http_client=http,
        ) as client,
    ):
        result = check_endpoint(
            CheckRequest(
                profile="groq_free",
                allow_hosted=True,
                confirm_groq_free_tier=True,
                env_file=env,
            ),
            client=client,
        )
    assert result.outcome == "success" and result.billing_assurance == "manual_free_tier"
    assert len(calls) == 1
    assert json.loads(calls[0].content)["model"] == "openai/gpt-oss-120b"
    assert "placeholder-file-token" not in result.model_dump_json()


@pytest.mark.parametrize(
    "status,code",
    [(401, "authentication_failed"), (429, "rate_limited"), (503, "provider_unavailable")],
)
def test_provider_errors_do_not_retry_or_leak(status: int, code: str) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(status, json={"error": {"message": "placeholder-sensitive-query"}})

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(
            api_key="unused",
            base_url="http://localhost:11434/v1",
            http_client=http,
            max_retries=4,
        ) as client,
    ):
        result = check_endpoint(
            CheckRequest(profile="ollama", model="local-model"),
            client=client,
        )
    assert result.outcome == "failed" and result.code == code
    assert calls == ["POST"] and "placeholder-sensitive-query" not in result.model_dump_json()


@pytest.mark.parametrize("content", ["", " ", None])
def test_empty_or_reasoning_only_reply_fails(content: str | None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=chat_response(
                choices=[
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": content,
                            "reasoning": "placeholder-reasoning",
                        },
                    }
                ],
                usage=None,
            ),
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(api_key="unused", base_url="http://localhost:11434/v1", http_client=http) as client,
    ):
        result = check_endpoint(
            CheckRequest(profile="ollama", model="local-model"),
            client=client,
        )
    assert result.outcome == "failed" and result.code == "reasoning_only_response"
    assert "placeholder-reasoning" not in result.model_dump_json()


@pytest.mark.parametrize(
    "finish,reasoning_tokens,expected",
    [("length", 128, "output_limit_reached"), ("stop", 0, "empty_response")],
)
def test_empty_response_retains_safe_budget_evidence(
    finish: str,
    reasoning_tokens: int,
    expected: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=chat_response(
                choices=[
                    {
                        "index": 0,
                        "finish_reason": finish,
                        "message": {
                            "role": "assistant",
                            "content": None,
                        },
                    }
                ],
                usage={
                    "prompt_tokens": 22,
                    "completion_tokens": 128,
                    "total_tokens": 150,
                    "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
                    "cost": 0,
                },
            ),
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(api_key="unused", base_url="http://localhost:11434/v1", http_client=http) as client,
    ):
        result = check_endpoint(CheckRequest(profile="ollama", model="local-model"), client=client)
    assert result.outcome == "failed" and result.code == expected
    assert result.finish_reason == finish
    assert result.actual_model == "local-model"
    assert (result.input_tokens, result.output_tokens, result.reasoning_tokens) == (
        22,
        128,
        reasoning_tokens,
    )
    assert result.cost == 0 and result.cost_evidence == "reported"


@pytest.mark.parametrize("mandatory", [False, True])
def test_openrouter_disables_optional_reasoning_without_changing_budget(
    mandatory: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-token")
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/api/v1/models":
            return httpx.Response(
                200,
                json=free_catalog(
                    parameters=["max_tokens", "reasoning"],
                    reasoning={"mandatory": mandatory},
                ),
            )
        if request.method == "GET":
            return httpx.Response(200, json=free_endpoints(parameters=["max_tokens", "reasoning"]))
        return httpx.Response(200, json=chat_response(model=MODEL))

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(
            api_key="placeholder-token", base_url="https://openrouter.ai/api/v1", http_client=http
        ) as client,
    ):
        result = check_endpoint(
            CheckRequest(profile="openrouter_free", model=MODEL, allow_hosted=True),
            client=client,
            metadata_client=http,
        )
    assert result.outcome == "success"
    payload = json.loads(calls[-1].content)
    if mandatory:
        assert "reasoning" not in payload
    else:
        assert payload["reasoning"] == {"enabled": False}
    assert payload["max_tokens"] == 128
    assert [request.method for request in calls] == ["GET", "GET", "POST"]


@pytest.mark.parametrize("support", ["catalog_only", "endpoint_only", "paid", "inactive"])
def test_reasoning_is_not_disabled_without_eligible_end_to_end_support(
    support: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-token")
    calls: list[httpx.Request] = []
    catalog_parameters = (
        ["max_tokens"] if support == "endpoint_only" else ["max_tokens", "reasoning"]
    )
    endpoint_parameters = (
        ["max_tokens", "reasoning"] if support == "endpoint_only" else ["max_tokens"]
    )
    extra: dict[str, object] | None = None
    if support in {"paid", "inactive"}:
        extra = {
            "status": 1 if support == "inactive" else 0,
            "pricing": {"prompt": "0.1" if support == "paid" else "0", "completion": "0"},
            "supported_parameters": ["max_tokens", "reasoning"],
        }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/api/v1/models":
            return httpx.Response(200, json=free_catalog(parameters=catalog_parameters))
        if request.method == "GET":
            return httpx.Response(
                200,
                json=free_endpoints(
                    parameters=endpoint_parameters,
                    extra_endpoint=extra,
                ),
            )
        return httpx.Response(200, json=chat_response(model=MODEL))

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(
            api_key="placeholder-token", base_url="https://openrouter.ai/api/v1", http_client=http
        ) as client,
    ):
        result = check_endpoint(
            CheckRequest(profile="openrouter_free", model=MODEL, allow_hosted=True),
            client=client,
            metadata_client=http,
        )
    assert result.outcome == "success"
    payload = json.loads(calls[-1].content)
    assert "reasoning" not in payload and payload["max_tokens"] == 128
    assert [request.method for request in calls] == ["GET", "GET", "POST"]


@pytest.mark.parametrize("failure", ["timeout", "malformed"])
def test_timeout_and_malformed_response_fail_safely(failure: str) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if failure == "timeout":
            raise httpx.ReadTimeout("placeholder-sensitive-error", request=request)
        return httpx.Response(
            200, json={"model": "placeholder-sensitive-error", "choices": "invalid"}
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(api_key="unused", base_url="http://localhost:11434/v1", http_client=http) as client,
    ):
        result = check_endpoint(CheckRequest(profile="ollama", model="local-model"), client=client)
    assert result.outcome == "failed"
    assert result.code == ("timeout" if failure == "timeout" else "invalid_response")
    assert calls == ["POST"] and "placeholder-sensitive-error" not in result.model_dump_json()


def test_actual_model_does_not_leak_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "placeholder-secret")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=chat_response(
                model="placeholder-secret",
                usage=None,
            ),
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(
            api_key="placeholder-secret",
            base_url="https://api.groq.com/openai/v1",
            http_client=http,
        ) as client,
    ):
        result = check_endpoint(
            CheckRequest(profile="groq_free", allow_hosted=True, confirm_groq_free_tier=True),
            client=client,
        )
    assert result.outcome == "success"
    assert result.actual_model is None and result.input_tokens is None
    assert "placeholder-secret" not in result.model_dump_json()


@pytest.mark.parametrize("label", ["privatequery", "privatereply", "privatereasoning"])
def test_unverified_actual_model_cannot_echo_private_text(label: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=chat_response(
                model=label,
                choices=[
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": "privatereply",
                            "reasoning": "privatereasoning",
                        },
                    }
                ],
            ),
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(api_key="unused", base_url="http://localhost:11434/v1", http_client=http) as client,
    ):
        result = check_endpoint(
            CheckRequest(profile="ollama", model="local-model", query="privatequery"),
            client=client,
        )
    assert result.outcome == "success"
    assert result.actual_model is None and result.model_evidence == "unverified"
    assert label not in result.model_dump_json()


@pytest.mark.parametrize("failure", [False, True])
def test_owned_clients_and_metadata_close_on_success_and_failure(
    failure: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-token")
    clients: list[httpx.Client] = []
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.url.path == "/api/v1/models":
            return httpx.Response(200, json=free_catalog())
        if request.method == "GET":
            return httpx.Response(200, json=free_endpoints())
        if failure:
            return httpx.Response(503, json={"error": {"message": "private-error"}})
        return httpx.Response(200, json=chat_response(model=MODEL))

    def create_http(**kwargs: object) -> httpx.Client:
        assert kwargs == {"follow_redirects": False, "trust_env": False}
        http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
        clients.append(http)
        return http

    monkeypatch.setattr(checker, "DefaultHttpxClient", create_http)
    result = check_endpoint(
        CheckRequest(profile="openrouter_free", model=MODEL, allow_hosted=True),
    )
    assert result.outcome == ("failed" if failure else "success")
    assert len(clients) == 2 and all(client.is_closed for client in clients)
    assert calls == ["GET", "GET", "POST"]


@pytest.mark.parametrize("outcome,exit_code", [("success", 0), ("failed", 1)])
def test_cli_success_and_provider_failure_exit_codes(
    outcome: str,
    exit_code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    requests: list[CheckRequest] = []

    def fake_check(request: CheckRequest) -> CheckResult:
        requests.append(request)
        return CheckResult.model_validate({"outcome": outcome, "code": "fixture-result"})

    monkeypatch.setattr(checker, "check_endpoint", fake_check)
    assert main(["--profile", "ollama", "--model", "local-model"]) == exit_code
    assert len(requests) == 1 and requests[0].model == "local-model"
    assert json.loads(capsys.readouterr().out)["outcome"] == outcome


def test_existing_named_dotenv_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    dotenv = tmp_path / ".env"
    original = b"# Existing local configuration\nGROQ_API_KEY=placeholder-token\nUNRELATED=value\n"
    dotenv.write_bytes(original)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_response())

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as http,
        OpenAI(
            api_key="placeholder-token",
            base_url="https://api.groq.com/openai/v1",
            http_client=http,
        ) as client,
    ):
        result = check_endpoint(
            CheckRequest(
                profile="groq_free",
                allow_hosted=True,
                confirm_groq_free_tier=True,
                env_file=dotenv,
            ),
            client=client,
        )
    assert result.outcome == "success"
    assert dotenv.read_bytes() == original


def test_missing_credentials_refuse_before_inference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    result = check_endpoint(
        CheckRequest(
            profile="groq_free",
            allow_hosted=True,
            confirm_groq_free_tier=True,
            env_file=tmp_path / "absent.env",
        )
    )
    assert result.outcome == "refused" and result.code == "missing_credentials"
    assert result.request_count == 0


def test_safe_cli_output_and_offline_help_list(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("offline help/list must not read credentials or perform network I/O")

    monkeypatch.setattr("docprep.check_endpoint.lookup_credential", forbidden)
    monkeypatch.setattr(httpx.Client, "send", forbidden)
    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    assert main(["--list-profiles"]) == 0
    output = capsys.readouterr().out
    assert "ollama" in output and "openrouter_free" in output
    assert main([]) == 2
    assert main(["--profile", "ollama"]) == 2
    assert "invalid_configuration" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments",
    [
        ["--profile", "ollama", "--query", ""],
        ["--profile", "ollama", "--query", " "],
        ["--profile", "ollama", "--query", "x" * 4001],
        ["--profile", "ollama", "--timeout", "0"],
        ["--profile", "ollama", "--max-tokens", "-1"],
        ["--profile", "ollama", "--timeout", "placeholder-secret"],
    ],
)
def test_invalid_cli_values_are_safe(
    arguments: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    try:
        code = main(arguments)
    except SystemExit as error:
        code = error.code
    assert code == 2
    output = capsys.readouterr()
    assert "placeholder-secret" not in output.out + output.err
