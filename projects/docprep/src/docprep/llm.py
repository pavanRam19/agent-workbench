"""Typed chat boundary and budgeted zero-spend routing; no provider work at import."""

import copy
import datetime
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from urllib.parse import urlparse

import httpx
from openai import APIConnectionError, APITimeoutError
from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError, field_validator

from docprep.checks.pii import sanitize
from docprep.chunking.structure import token_count
from docprep.config import ConfigurationError, Profile, Settings, lookup_credential
from docprep.logging import OperationalLog
from docprep.models import BoundaryModel, ProviderAttempt
from docprep.provider_boundary import (
    WireFailure,
    WireGate,
    diagnostics,
    without_background_logging,
)

_DAY = 86400.0
_MAX_MODELS_PER_CALL = 4
# Another model on the same account cannot succeed after these.
_STOP_ROUTE = {
    "account_rate_limited",
    "daily_quota_exhausted",
    "request_exceeds_token_quota",
    "cooldown_exceeds_bounded_wait",
    "hosted_credential_required",
}


class ToolCall(BoundaryModel):
    id: str
    name: str
    arguments: str


class Reply(BoundaryModel):
    """Visible response only; unknown provider fields (especially reasoning) are not adapted."""

    content: str = ""
    calls: list[ToolCall] = Field(default_factory=list)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    usage_available: bool = False
    truncated: bool = False


Message = dict[str, JsonValue]


class ChatClient(Protocol):
    def complete(self, messages: list[Message], tools: list[dict[str, JsonValue]]) -> Reply: ...


class BudgetExhausted(RuntimeError):  # noqa: N818 - public budget boundary
    """No further underlying attempts or forced-final calls are permitted."""


class RouteUnavailable(RuntimeError):  # noqa: N818 - public routing boundary
    """Safe routing refusal; no untrusted provider error message is exposed."""


def _failure_code(error: Exception) -> str:
    """Retain actionable bounded diagnostics without echoing provider error text."""
    if isinstance(error, (APITimeoutError, httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(error, (APIConnectionError, httpx.TransportError)):
        return "connection_failed"
    status = (
        error.response.status_code
        if isinstance(error, httpx.HTTPStatusError)
        else getattr(error, "status_code", None)
    )
    if isinstance(status, int) and not isinstance(status, bool) and 400 <= status <= 599:
        if status == 401:
            return "authentication_failed"
        if status == 429:
            return "rate_limited"
        if status == 404 or status >= 500:
            return "provider_unavailable"
        return "provider_rejected"
    if isinstance(error, (ValidationError, json.JSONDecodeError)):
        return "invalid_response"
    if isinstance(error, RouteUnavailable):
        controlled = {
            "hidden_send_or_history_rewrite_refused",
            "unsafe_provider_endpoint",
            "daily_quota_exhausted",
            "request_exceeds_token_quota",
            "cooldown_exceeds_bounded_wait",
            "invalid_discovery",
            "no_free_tool_model",
            "unknown_free_eligibility",
            "no_free_tool_endpoint",
            "discovery_unavailable",
            "hosted_credential_required",
            "all_free_models_cooling",
            "output_limit_reached",
            "empty_response",
        }
        if error.args and isinstance(error.args[0], str) and error.args[0] in controlled:
            return error.args[0]
        return "route_unavailable"
    return "provider_failure"


@dataclass
class Budget:
    max_requests: int = 30
    max_tokens: int | None = None
    max_seconds: float | None = None
    clock: Callable[[], float] = time.monotonic
    requests: int = 0
    tokens: int = 0
    actual_tokens: int = 0
    known_usage_attempts: int = 0
    start: float = field(init=False)

    def __post_init__(self) -> None:
        self.start = self.clock()

    def admit(self) -> None:
        """Admit discovery, inference, retry and fallback through this same counter."""
        if (
            self.requests >= self.max_requests
            or (self.max_tokens is not None and self.tokens >= self.max_tokens)
            or (self.max_seconds is not None and self.clock() - self.start >= self.max_seconds)
        ):
            raise BudgetExhausted("execution_budget_exhausted")
        self.requests += 1

    def add_usage(self, reply: Reply, reserved: int = 0) -> None:
        """Returned usage is separate from conservative per-attempt token admission."""
        actual = reply.input_tokens + reply.output_tokens
        if reply.usage_available:
            self.known_usage_attempts += 1
        self.actual_tokens += actual
        self.tokens += max(0, actual - reserved)


class Transport(Protocol):
    def chat(
        self,
        profile: Profile,
        model: str,
        credential: str,
        messages: list[Message],
        tools: list[dict[str, JsonValue]],
        max_tokens: int,
    ) -> object: ...


class LiteTransport:
    """Owned no-proxy/no-redirect client; wire gate bounds even SDK compatibility passes."""

    def __init__(
        self, *, budget: Budget | None = None, http_transport: httpx.BaseTransport | None = None
    ) -> None:
        self.budget = budget or Budget()
        self.http_transport = http_transport
        self.before_send: Callable[[], None] | None = None
        self.disable_reasoning = False
        self.last_failure: WireFailure | None = None
        self.diagnostic_count = 0

    def chat(
        self,
        profile: Profile,
        model: str,
        credential: str,
        messages: list[Message],
        tools: list[dict[str, JsonValue]],
        max_tokens: int,
    ) -> object:
        """Scope the entire installed-library invocation, including Router initialization."""
        # LiteLLM DEV mode auto-loads dotenv. Production mode is mandatory here:
        # no implicit local files, cost-map downloads or telemetry on library import.
        os.environ["LITELLM_MODE"] = "PRODUCTION"
        os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
        os.environ["LITELLM_TELEMETRY"] = "False"
        self.last_failure = None
        diagnostic = None
        imported_diagnostic = None
        try:
            with diagnostics() as imported_diagnostic:
                import_module("openai")
                import_module("litellm")
                # Refresh the scoped logger set after imports create SDK loggers.
                with diagnostics() as diagnostic, without_background_logging():
                    return self._chat(profile, model, credential, messages, tools, max_tokens)
        finally:
            if diagnostic is not None:
                self.diagnostic_count += diagnostic.count
            if imported_diagnostic is not None:
                self.diagnostic_count += imported_diagnostic.count

    def _chat(
        self,
        profile: Profile,
        model: str,
        credential: str,
        messages: list[Message],
        tools: list[dict[str, JsonValue]],
        max_tokens: int,
    ) -> object:
        # Avoid import-time telemetry/configuration. No remote tokenizers or callbacks.
        os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
        os.environ["LITELLM_TELEMETRY"] = "False"
        if not endpoint_eligible(profile, allow_hosted=True):
            raise RouteUnavailable("unsafe_provider_endpoint")
        import litellm  # noqa: PLC0415 - initialize only after explicit provider dispatch
        from openai import OpenAI  # noqa: PLC0415 - owned runtime client

        library = cast(Any, litellm)
        library.telemetry = False
        library.callbacks = []
        library.success_callback = []
        library.failure_callback = []
        library.suppress_debug_info = True
        library.set_verbose = False
        router = library.Router(
            model_list=[
                {
                    "model_name": "docprep_route",
                    "litellm_params": {
                        "model": "openai/" + model,
                        "api_base": profile.base_url,
                        "api_key": credential,
                        "max_retries": 0,
                        "timeout": profile.timeout,
                        "num_retries": 0,
                    },
                }
            ],
            num_retries=0,
            timeout=profile.timeout,
            fallbacks=[],
            context_window_fallbacks=[],
            allowed_fails=0,
            disable_cooldowns=True,
        )
        extra: dict[str, object] = {}
        body: dict[str, object] = {}
        if profile.reasoning_effort:
            body["reasoning_effort"] = profile.reasoning_effort
        if urlparse(profile.base_url).hostname == "openrouter.ai":
            body |= {
                "provider": {
                    "allow_fallbacks": False,
                    "require_parameters": True,
                    "max_price": {"prompt": 0, "completion": 0, "request": 0},
                },
                "plugins": [],
            }
            if self.disable_reasoning:
                body["reasoning"] = {"enabled": False}
        if body:
            extra["extra_body"] = body
        saved = copy.deepcopy(messages)

        def refused() -> Exception:
            if self.budget.requests >= self.budget.max_requests:
                return BudgetExhausted("underlying_request_budget_exhausted")
            return RouteUnavailable("hidden_send_or_history_rewrite_refused")

        wire = WireGate(
            self.http_transport or httpx.HTTPTransport(retries=0, trust_env=False),
            profile.base_url.rstrip("/") + "/chat/completions",
            saved,
            tools,
            self.before_send or self.budget.admit,
            refused,
        )
        with httpx.Client(
            transport=wire, timeout=profile.timeout, follow_redirects=False, trust_env=False
        ) as http:
            sdk = OpenAI(
                api_key=credential,
                base_url=profile.base_url,
                max_retries=0,
                timeout=profile.timeout,
                http_client=http,
            )
            try:
                return router.completion(
                    model="docprep_route",
                    messages=copy.deepcopy(saved),
                    tools=tools,
                    tool_choice="auto",
                    max_tokens=max_tokens,
                    num_retries=0,
                    client=sdk,
                    **extra,
                )
            except Exception:
                self.last_failure = wire.response_failure
                if wire.failure:
                    raise wire.failure from None
                raise


def endpoint_eligible(profile: Profile, *, allow_hosted: bool) -> bool:
    """Strict configured origins, no userinfo/queries and no local cloud shortcuts."""
    if profile.model is None or profile.free_eligible is False:
        return False
    if any(p is not None and p > 0 for p in (profile.price_in, profile.price_out)):
        return False
    parsed = urlparse(profile.base_url)
    try:
        port = parsed.port
    except ValueError:
        return False
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    if profile.hosted:
        paths = {"openrouter.ai": "/api/v1", "api.groq.com": "/openai/v1"}
        return (
            allow_hosted
            and parsed.scheme == "https"
            and port in (None, 443)
            and parsed.hostname in paths
            and parsed.path.rstrip("/") == paths[parsed.hostname]
            and (parsed.hostname == "openrouter.ai" or profile.free_eligible is True)
        )
    model = profile.model.strip().casefold()
    return (
        parsed.scheme in ("http", "https")
        and parsed.hostname in ("localhost", "127.0.0.1", "::1")
        and port != 0
        and parsed.path.rstrip("/") == "/v1"
        and model != "auto_free_tools"
        and "cloud" not in model
        and "@" not in model
        and "://" not in model
    )


class _Function(BaseModel):
    name: str
    arguments: str


class _Call(BaseModel):
    id: str
    function: _Function


class _Visible(BaseModel):
    content: str | None = None
    tool_calls: list[_Call] = Field(default_factory=list)

    @field_validator("tool_calls", mode="before")
    @classmethod
    def normalize_no_calls(cls, value: object) -> object:
        """OpenAI uses null for no tools; all other values retain typed validation."""
        return [] if value is None else value


class _Choice(BaseModel):
    message: _Visible
    finish_reason: str | None = None


class _Usage(BaseModel):
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)


class _Completion(BaseModel):
    choices: list[_Choice]
    usage: _Usage | None = None


def _zero_prices(pricing: dict[str, JsonValue]) -> bool:
    """Require known token prices and reject any additional nonzero/unknown charge."""
    if not {"prompt", "completion"} <= pricing.keys():
        return False
    try:
        return all(
            Decimal(str(value)).is_finite() and Decimal(str(value)) == 0
            for value in pricing.values()
        )
    except InvalidOperation:
        return False


def adapt(value: object, secrets: tuple[str, ...] = ()) -> Reply:
    """Drop all fields outside the visible typed boundary before any persistence."""
    if isinstance(value, Reply):
        return Reply(
            content=sanitize(value.content, secrets),
            calls=[
                ToolCall(id=c.id, name=c.name, arguments=sanitize(c.arguments, secrets))
                for c in value.calls
            ],
            input_tokens=value.input_tokens,
            output_tokens=value.output_tokens,
            usage_available=value.usage_available
            or {"input_tokens", "output_tokens"} <= value.model_fields_set,
            truncated=value.truncated,
        )
    if isinstance(value, BaseModel):
        # Serializer warnings can embed private provider fields; do not render them.
        value = value.model_dump(warnings=False)
    completion = _Completion.model_validate(value)
    if not completion.choices:
        raise RouteUnavailable("empty_provider_response")
    visible = completion.choices[0].message
    usage = completion.usage
    known_usage = bool(
        usage is not None
        and usage.prompt_tokens is not None
        and usage.completion_tokens is not None
    )
    return Reply(
        content=sanitize(visible.content or "", secrets),
        calls=[
            ToolCall(
                id=sanitize(c.id, secrets),
                name=sanitize(c.function.name, secrets),
                arguments=sanitize(c.function.arguments, secrets),
            )
            for c in visible.tool_calls
        ],
        input_tokens=(usage.prompt_tokens or 0) if known_usage and usage else 0,
        output_tokens=(usage.completion_tokens or 0) if known_usage and usage else 0,
        usage_available=known_usage,
        truncated=completion.choices[0].finish_reason == "length",
    )


def _retry_seconds(raw: str | None) -> float | None:
    """Parse Retry-After seconds or an HTTP date; None when absent or malformed."""
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        try:
            until = parsedate_to_datetime(raw) - datetime.datetime.now(datetime.UTC)
        except (ValueError, TypeError):
            return None
        return max(0.0, until.total_seconds())


def _is_openrouter(profile: Profile) -> bool:
    return urlparse(profile.base_url).hostname == "openrouter.ai"


def _supports(value: dict[str, JsonValue], parameter: str) -> bool:
    parameters = value.get("supported_parameters")
    return isinstance(parameters, list) and parameter in parameters


RouteEvent = Literal["attempt", "wait", "switch", "discovery"]
RouteProgress = Callable[[RouteEvent, dict[str, JsonValue]], None]


class RoutedClient:
    """Ordered free routes; switches model, then provider, inside one shared budget."""

    def __init__(
        self,
        settings: Settings,
        budget: Budget,
        *,
        allow_hosted: bool,
        transport: Transport | None = None,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        log: OperationalLog | None = None,
        env_file: Path | None = None,
    ) -> None:
        self.settings, self.budget = settings, budget
        self.allow_hosted = allow_hosted
        self.transport = transport or LiteTransport()
        self.http = http
        self.clock, self.sleep, self.log = clock, sleep, log
        self.env_file = env_file
        self.cooldowns: dict[str, float] = {}
        self.model_cooldowns: dict[str, float] = {}
        self.attempts: dict[str, list[tuple[float, int]]] = {}
        self.models: dict[str, str] = {}
        self.catalogs: dict[str, dict[str, dict[str, JsonValue]]] = {}
        self.disable_reasoning: dict[str, bool] = {}
        self.secrets: tuple[str, ...] = ()
        self.used: list[tuple[str, str]] = []
        self.attempt_records: list[ProviderAttempt] = []
        self.credentials_verified = False
        self.invocations = 0
        self.diagnostic_count = 0
        self.on_progress: RouteProgress | None = None

    def _show(self, kind: RouteEvent, data: dict[str, JsonValue]) -> None:
        if self.on_progress:
            self.on_progress(kind, data)

    def routes(self) -> list[Profile]:
        """Permitted routes in configured order; ineligible ones are never contacted."""
        names = self.settings.routes or (
            [self.settings.default_profile] if self.settings.default_profile else []
        )
        return [p for name in names if self._eligible(p := self.settings.profiles[name])]

    def credential(self, profile: Profile) -> str:
        """Environment first, then only an explicitly selected dotenv file."""
        if not profile.api_key_env:
            if profile.hosted:
                raise RouteUnavailable("hosted_credential_required")
            return "local-no-key"
        try:
            value = lookup_credential(profile, dotenv_path=self.env_file).get_secret_value()
        except ConfigurationError:
            raise RouteUnavailable("hosted_credential_required") from None
        self.secrets = tuple({*self.secrets, value})
        return value

    def preflight(self) -> None:
        """Verify permissions/credentials locally before any discovery or inference."""
        for profile in self.routes():
            try:
                self.credential(profile)
            except RouteUnavailable:
                # Unavailable fallbacks are not attempts; lookup has no network.
                continue
            self.credentials_verified = True
        if not self.credentials_verified:
            raise RouteUnavailable("no_permitted_route_with_local_credentials")

    def _eligible(self, profile: Profile) -> bool:
        return endpoint_eligible(profile, allow_hosted=self.allow_hosted)

    def _get(self, url: str, profile: Profile) -> dict[str, JsonValue]:
        """Apply the same private diagnostic boundary to discovery as inference."""
        diagnostic = None
        try:
            with diagnostics() as diagnostic:
                return self._discover(url, profile)
        finally:
            if diagnostic is not None:
                self.diagnostic_count += diagnostic.count

    def _discover(self, url: str, profile: Profile) -> dict[str, JsonValue]:
        bucket = self._wait(profile, 0)
        self.budget.admit()
        record = ProviderAttempt(
            attempt=self.budget.requests, provider=profile.name, stage="discovery"
        )
        self.attempt_records.append(record)
        self.attempts[bucket].append((self.clock(), 0))
        if self.log:
            self.log.event("provider_attempt", stage="discovery", attempt=self.budget.requests)
        self._show("discovery", {"provider": profile.name})
        if self.http is not None:
            response = self.http.get(url, timeout=20, follow_redirects=False)
        else:
            with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
                response = client.get(url)
        response.raise_for_status()
        payload = TypeAdapter(JsonValue).validate_python(response.json())
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(payload, dict) or (
            not isinstance(data, dict) if url.endswith("/endpoints") else not isinstance(data, list)
        ):
            raise RouteUnavailable("invalid_discovery")
        record.outcome = "success"
        return payload

    def candidates(self, profile: Profile) -> list[str]:
        """Free tool-capable models: configured preferences first, then the rest."""
        assert profile.model
        if not _is_openrouter(profile):
            if profile.model == "auto_free_tools":
                raise RouteUnavailable("discovery_unavailable")
            return [profile.model]
        if profile.name not in self.catalogs:
            data = self._get(profile.base_url.rstrip("/") + "/models", profile)["data"]
            found: dict[str, dict[str, JsonValue]] = {}
            for entry in cast(list[JsonValue], data):
                if not isinstance(entry, dict):
                    continue
                identity, pricing = entry.get("id"), entry.get("pricing")
                if (
                    isinstance(identity, str)
                    and identity.endswith(":free")
                    and not identity.startswith("~")
                    and isinstance(pricing, dict)
                    and _zero_prices(pricing)
                    and _supports(entry, "tools")
                ):
                    found[identity] = entry
            if not found:
                raise RouteUnavailable("no_free_tool_model")
            self.catalogs[profile.name] = found
        eligible = self.catalogs[profile.name]
        if profile.model != "auto_free_tools":
            if profile.model not in eligible:
                raise RouteUnavailable("unknown_free_eligibility")
            return [profile.model]
        preferred = [model for model in profile.free_models if model in eligible]
        return preferred + sorted(set(eligible) - set(preferred))

    def verify(self, profile: Profile, model: str) -> None:
        """Recheck this model's own endpoint price and tool support once, just before use."""
        if not _is_openrouter(profile) or model in self.disable_reasoning:
            return
        data = self._get(profile.base_url.rstrip("/") + "/models/" + model + "/endpoints", profile)[
            "data"
        ]
        listed = data.get("endpoints") if isinstance(data, dict) else None
        usable = [
            route
            for route in (listed if isinstance(listed, list) else [])
            if isinstance(route, dict)
            and isinstance(pricing := route.get("pricing"), dict)
            and _zero_prices(pricing)
            and route.get("status") == 0
            and _supports(route, "tools")
        ]
        if not usable or not isinstance(data, dict) or data.get("id") != model:
            self.model_cooldowns[model] = float("inf")
            raise RouteUnavailable("no_free_tool_endpoint")
        entry = self.catalogs[profile.name][model]
        reasoning = entry.get("reasoning")
        mandatory = isinstance(reasoning, dict) and reasoning.get("mandatory") is True
        self.disable_reasoning[model] = (
            not mandatory
            and _supports(entry, "reasoning")
            and any(_supports(route, "reasoning") for route in usable)
        )

    def _model(self, profile: Profile, *, may_wait: bool) -> str:
        """Keep the working model; otherwise take the next one that is not cooling down."""
        order = self.candidates(profile)
        current = self.models.get(profile.name)
        if current in order:
            order = [current, *(m for m in order if m != current)]
        now = self.clock()
        ready = [m for m in order if self.model_cooldowns.get(m, 0) <= now]
        if not ready:
            model = min(order, key=lambda m: self.model_cooldowns[m])
            delay = self.model_cooldowns[model] - now
            if not may_wait or delay > profile.max_quota_wait:
                raise RouteUnavailable("all_free_models_cooling")
            self._pause(profile, delay)
            ready = [model]
        try:
            self.verify(profile, ready[0])
        except Exception:
            self.model_cooldowns[ready[0]] = max(self.model_cooldowns.get(ready[0], 0), now + 120)
            raise
        self.models[profile.name] = ready[0]
        return ready[0]

    def _pause(self, profile: Profile, delay: float) -> None:
        if (
            self.budget.max_seconds
            and self.clock() - self.budget.start + delay >= self.budget.max_seconds
        ):
            raise BudgetExhausted("execution_time_budget")
        if self.log:
            self.log.event("quota_wait", duration_ms=delay * 1000)
        self._show("wait", {"provider": profile.name, "seconds": round(delay, 1)})
        self.sleep(delay)

    def _wait(self, profile: Profile, estimate: int) -> str:
        bucket = profile.quota_bucket or profile.name
        history = self.attempts.setdefault(bucket, [])
        peers = [p for p in self.settings.profiles.values() if (p.quota_bucket or p.name) == bucket]
        rpm = min((p.rpm for p in peers if p.rpm), default=None)
        rpd = min((p.rpd for p in peers if p.rpd), default=None)
        tpm = min((p.tpm for p in peers if p.tpm), default=None)
        waited = 0.0
        while True:
            now = self.clock()
            recent = [(t, n) for t, n in history if now - t < 60]
            daily = [(t, n) for t, n in history if now - t < _DAY]
            if rpd and len(daily) >= rpd:
                raise RouteUnavailable("daily_quota_exhausted")
            if tpm and estimate > tpm:
                raise RouteUnavailable("request_exceeds_token_quota")
            delay = max(0.0, self.cooldowns.get(bucket, 0) - now)
            if recent and (
                (rpm and len(recent) >= rpm) or (tpm and sum(n for _, n in recent) + estimate > tpm)
            ):
                delay = max(delay, 60 - (now - recent[0][0]))
            if not delay:
                return bucket
            if waited + delay > profile.max_quota_wait:
                raise RouteUnavailable("cooldown_exceeds_bounded_wait")
            self._pause(profile, delay)
            waited += delay

    def send(
        self,
        profile: Profile,
        model: str,
        credential: str,
        messages: list[Message],
        tools: list[dict[str, JsonValue]],
    ) -> Reply:
        """One admitted inference; truncated or empty replies are failures, not answers."""
        safe_messages = cast(list[Message], _safe_json(messages, self.secrets))
        # Reserve a conservative output budget and account for returned usage.
        prompt = token_count(str(safe_messages) + str(tools))
        output_limit = profile.max_output_tokens
        if self.budget.max_tokens is not None:
            output_limit = min(output_limit, self.budget.max_tokens - self.budget.tokens - prompt)
        if output_limit <= 0:
            raise BudgetExhausted("token_budget_exhausted")
        reservation = prompt + output_limit
        name = profile.name

        def admit_send() -> None:
            bucket = self._wait(profile, reservation)
            self.budget.admit()
            self.budget.tokens += reservation
            self.attempts[bucket].append((self.clock(), reservation))
            self.attempt_records.append(
                ProviderAttempt(
                    attempt=self.budget.requests,
                    provider=name,
                    model=model,
                    stage="inference",
                    reserved_tokens=reservation,
                )
            )
            if self.log:
                self.log.event(
                    "provider_attempt", provider=name, model=model, attempt=self.budget.requests
                )
            self._show("attempt", {"provider": name, "model": model})

        if isinstance(self.transport, LiteTransport):
            self.transport.budget = self.budget
            self.transport.before_send = admit_send
            self.transport.disable_reasoning = self.disable_reasoning.get(model, False)
        else:
            admit_send()
        value = self.transport.chat(profile, model, credential, safe_messages, tools, output_limit)
        reply = adapt(value, self.secrets)
        self.budget.add_usage(reply, reserved=reservation)
        record = self.attempt_records[-1]
        if reply.usage_available:
            record.input_tokens, record.output_tokens = reply.input_tokens, reply.output_tokens
        if reply.truncated:
            raise RouteUnavailable("output_limit_reached")
        if not reply.calls and not reply.content.strip():
            raise RouteUnavailable("empty_response")
        record.outcome = "success"
        self.used.append((name, model))
        return reply

    def fail(self, profile: Profile, model: str | None, error: Exception) -> str:
        """Record a controlled cause and cool down the model or the whole account."""
        wire = None
        if isinstance(self.transport, LiteTransport):
            # Consume it: a later local error must not inherit this provider's response.
            wire, self.transport.last_failure = self.transport.last_failure, None
        code = _failure_code(error)
        if wire and wire.account_limit:
            code = "account_rate_limited"
        record = self.attempt_records[-1] if self.attempt_records else None
        if record and record.outcome != "success" and record.error_code is None:
            record.outcome, record.error_code = "failed", code
        retry_after = _retry_seconds(wire.retry_after) if wire else None
        if retry_after is None and isinstance(error, httpx.HTTPStatusError):
            retry_after = _retry_seconds(error.response.headers.get("Retry-After"))
        now = self.clock()
        bucket = profile.quota_bucket or profile.name
        if wire and wire.account_limit:
            self.cooldowns[bucket] = now + (
                _DAY if wire.account_limit == "day" else max(60.0, retry_after or 0)
            )
        elif model and self._has_alternatives(profile):
            pause = max(30.0, retry_after or 0) if code == "rate_limited" else 120.0
            self.model_cooldowns[model] = now + pause
        elif code == "rate_limited":
            self.cooldowns[bucket] = now + max(1.0, retry_after or 0)
        return code

    def _has_alternatives(self, profile: Profile) -> bool:
        return profile.model == "auto_free_tools" and len(self.catalogs.get(profile.name, ())) > 1

    def complete(self, messages: list[Message], tools: list[dict[str, JsonValue]]) -> Reply:
        """Failovers receive exactly the complete sanitized tool history."""
        self.invocations += 1
        self.preflight()
        routes = self.routes()
        for index, profile in enumerate(routes):
            tries = 0
            limit = 2
            while tries < limit:
                tries += 1
                model = None
                try:
                    credential = self.credential(profile)
                    # Known before verification, so unusable endpoints cannot end failover early.
                    limit = min(_MAX_MODELS_PER_CALL, max(2, len(self.candidates(profile))))
                    model = self._model(profile, may_wait=index == len(routes) - 1)
                    return self.send(profile, model, credential, messages, tools)
                except BudgetExhausted:
                    if self.attempt_records and self.attempt_records[-1].outcome == "attempted":
                        self.attempt_records[-1].outcome = "failed"
                        self.attempt_records[-1].error_code = "execution_budget_exhausted"
                    raise
                except Exception as error:
                    # Provider libraries have many exception classes. Keep causality local;
                    # expose only controlled codes, never str(error) or response bodies.
                    code = self.fail(profile, model, error)
                    self._show("switch", {"provider": profile.name, "model": model, "code": code})
                    stop = code in _STOP_ROUTE or (
                        code == "authentication_failed" and self._has_alternatives(profile)
                    )
                    if self.log:
                        self.log.event(
                            "provider_fallback" if stop or tries >= limit else "provider_retry",
                            provider=profile.name,
                            error_code=code,
                            model=model,
                        )
                    if stop:
                        break
        raise RouteUnavailable("no_available_permitted_free_route")


def _safe_json(value: object, secrets: tuple[str, ...]) -> object:
    if isinstance(value, str):
        return sanitize(value, secrets)
    if isinstance(value, list):
        return [_safe_json(item, secrets) for item in cast(list[object], value)]
    if isinstance(value, dict):
        return {
            key: _safe_json(item, secrets)
            for key, item in cast(dict[str, object], value).items()
            if key not in ("reasoning", "reasoning_content")
        }
    return value
