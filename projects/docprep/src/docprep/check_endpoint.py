"""Standalone selected-endpoint chat check; never retries or runs on import."""

import argparse
import ipaddress
import json
import re
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal, NoReturn
from urllib.parse import urlsplit

import httpx
from openai import (
    APIConnectionError,
    APIResponseValidationError,
    APIStatusError,
    APITimeoutError,
    DefaultHttpxClient,
    OpenAI,
)
from openai.types.chat import ChatCompletion
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    ValidationError,
    field_validator,
)

from docprep.config import ConfigurationError, Profile, load_settings, lookup_credential
from docprep.models import BoundaryModel, NonnegativeInt

_DEFAULT_QUERY = "Reply with a short greeting."
_LABEL = re.compile(r"[A-Za-z0-9_.~:/-]{1,200}")


class CheckRequest(BoundaryModel):
    """One explicit profile/query; permissions are per invocation, never defaults."""

    profile: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")]
    model: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    config: Path | None = None
    env_file: Path = Path(".env")
    query: Annotated[str, Field(min_length=1, max_length=4000)] = _DEFAULT_QUERY
    timeout: Annotated[float, Field(gt=0, le=120)] = 20
    max_tokens: Annotated[int, Field(strict=True, gt=0, le=1024)] = 128
    allow_hosted: bool = False
    confirm_groq_free_tier: bool = False

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        """Reject whitespace-only input without changing the submitted query."""
        if not value.strip():
            raise ValueError("query must not be empty")
        return value


class CheckResult(BoundaryModel):
    """Safe diagnostics only; never carries query, reply, credential or reasoning text."""

    outcome: Literal["success", "failed", "refused"] = "refused"
    code: str = "invalid_configuration"
    profile: str | None = None
    requested_model: str | None = None
    actual_model: str | None = None
    model_evidence: Literal["matched_request", "unverified", "unavailable"] = "unavailable"
    finish_reason: (
        Literal["stop", "length", "tool_calls", "content_filter", "function_call"] | None
    ) = None
    elapsed_ms: Annotated[float, Field(ge=0)] = 0
    request_count: NonnegativeInt = 0
    input_tokens: NonnegativeInt | None = None
    output_tokens: NonnegativeInt | None = None
    reasoning_tokens: NonnegativeInt | None = None
    cost: Annotated[Decimal, Field(ge=0)] | None = None
    cost_evidence: Literal["reported", "unavailable"] = "unavailable"
    billing_assurance: (
        Literal["zero_price_constraints", "manual_free_tier", "local_service"] | None
    ) = None


class _CheckError(Exception):
    def __init__(self, code: str, *, refused: bool = True) -> None:
        self.code = code
        self.refused = refused
        super().__init__(code)


class _Architecture(BaseModel):
    input_modalities: list[str]
    output_modalities: list[str]


class _ReasoningOptions(BaseModel):
    mandatory: bool = False


class _CatalogModel(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    architecture: _Architecture
    supported_parameters: list[str]
    pricing: dict[str, JsonValue]
    reasoning: _ReasoningOptions | None = None


class _Catalog(BaseModel):
    data: list[_CatalogModel]


class _Endpoint(BaseModel):
    status: int
    supported_parameters: list[str]
    pricing: dict[str, JsonValue]


class _Endpoints(BaseModel):
    id: str
    endpoints: list[_Endpoint]


def _safe_label(value: str | None, secret: SecretStr | None = None) -> str | None:
    if value is None or _LABEL.fullmatch(value) is None:
        return None
    if secret is not None and secret.get_secret_value() in value:
        return None
    return value


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (str, float, int, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


def _zero_pricing(pricing: dict[str, JsonValue]) -> bool:
    if _number(pricing.get("prompt")) != 0 or _number(pricing.get("completion")) != 0:
        return False
    return all(_number(value) == 0 for name, value in pricing.items() if name != "discount")


def _provider(profile: Profile, request: CheckRequest) -> Literal["openrouter", "groq", "local"]:
    try:
        parsed = urlsplit(profile.base_url)
        port = parsed.port
    except ValueError:
        raise _CheckError("invalid_endpoint") from None
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise _CheckError("unverified_hosted_provider")
    hostname = parsed.hostname
    local = hostname == "localhost"
    if hostname is not None and not local:
        try:
            local = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            local = False
    if local:
        if profile.model is not None and (
            ":cloud" in profile.model.lower()
            or profile.model.lower().endswith("-cloud")
            or profile.model.lower().startswith("cloud/")
        ):
            raise _CheckError("local_cloud_model_refused")
        return "local"
    if (
        parsed.scheme != "https"
        or port not in (None, 443)
        or hostname not in ("openrouter.ai", "api.groq.com")
    ):
        raise _CheckError("unverified_hosted_provider")
    if not request.allow_hosted:
        raise _CheckError("hosted_permission_required")
    if hostname == "openrouter.ai" and parsed.path.rstrip("/") == "/api/v1":
        return "openrouter"
    if hostname == "api.groq.com" and parsed.path.rstrip("/") == "/openai/v1":
        if not request.confirm_groq_free_tier:
            raise _CheckError("groq_free_tier_confirmation_required")
        if profile.free_eligible is False or (profile.price_in or profile.price_out):
            raise _CheckError("paid_profile_refused")
        return "groq"
    raise _CheckError("unverified_hosted_provider")


def _verify_free_model(model: str, http: httpx.Client, timeout: float, result: CheckResult) -> bool:
    """Verify free eligibility and whether an endpoint can disable optional reasoning."""
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+:free", model) is None:
        raise _CheckError("explicit_free_model_required")
    result.request_count += 1
    response = http.get(
        "https://openrouter.ai/api/v1/models", timeout=timeout, follow_redirects=False
    )
    response.raise_for_status()
    try:
        catalog = _Catalog.model_validate(response.json())
    except (ValidationError, json.JSONDecodeError, UnicodeError):
        raise _CheckError("free_route_unverified") from None
    selected = next((entry for entry in catalog.data if entry.id == model), None)
    if (
        selected is None
        or not _zero_pricing(selected.pricing)
        or "text" not in selected.architecture.input_modalities
        or "text" not in selected.architecture.output_modalities
        or "max_tokens" not in selected.supported_parameters
    ):
        raise _CheckError("free_route_unverified")
    result.request_count += 1
    response = http.get(
        f"https://openrouter.ai/api/v1/models/{model}/endpoints",
        timeout=timeout,
        follow_redirects=False,
    )
    response.raise_for_status()
    try:
        endpoints = _Endpoints.model_validate(response.json()["data"])
    except (ValidationError, json.JSONDecodeError, UnicodeError, KeyError, TypeError):
        raise _CheckError("free_route_unverified") from None
    eligible = [
        endpoint
        for endpoint in endpoints.endpoints
        if endpoint.status == 0
        and _zero_pricing(endpoint.pricing)
        and "max_tokens" in endpoint.supported_parameters
    ]
    if endpoints.id != model or not eligible:
        raise _CheckError("free_route_unverified")
    return (
        "reasoning" in selected.supported_parameters
        and (selected.reasoning is None or not selected.reasoning.mandatory)
        and any("reasoning" in endpoint.supported_parameters for endpoint in eligible)
    )


def _status_code(status: int) -> str:
    if status == 401:
        return "authentication_failed"
    if status == 429:
        return "rate_limited"
    if status == 404 or status >= 500:
        return "provider_unavailable"
    return "provider_rejected"


def _read_completion(completion: object, result: CheckResult) -> None:
    if not isinstance(completion, ChatCompletion):
        raise _CheckError("invalid_response", refused=False)
    validated = ChatCompletion.model_validate(completion.model_dump(warnings=False))
    if not validated.choices:
        raise _CheckError("invalid_response", refused=False)
    choice = validated.choices[0]
    result.finish_reason = choice.finish_reason
    if validated.model == result.requested_model:
        result.actual_model = result.requested_model
        result.model_evidence = "matched_request"
    else:
        result.model_evidence = "unverified"
    if validated.usage is not None:
        if validated.usage.prompt_tokens < 0 or validated.usage.completion_tokens < 0:
            raise _CheckError("invalid_response", refused=False)
        result.input_tokens = validated.usage.prompt_tokens
        result.output_tokens = validated.usage.completion_tokens
        details = validated.usage.completion_tokens_details
        if details is not None and details.reasoning_tokens is not None:
            if details.reasoning_tokens < 0:
                raise _CheckError("invalid_response", refused=False)
            result.reasoning_tokens = details.reasoning_tokens
        extras = validated.usage.model_extra
        cost = _number(extras.get("cost")) if extras is not None else None
        if extras is not None and "cost" in extras and cost is None:
            raise _CheckError("invalid_response", refused=False)
        if cost is not None:
            result.cost = cost
            result.cost_evidence = "reported"
            if result.billing_assurance == "zero_price_constraints" and cost != 0:
                raise _CheckError("nonzero_cost_reported", refused=False)
    content = choice.message.content
    if content is None or not content.strip():
        if result.finish_reason == "length":
            raise _CheckError("output_limit_reached", refused=False)
        extras = choice.message.model_extra or {}
        reasoning = extras.get("reasoning")
        reasoning_details = extras.get("reasoning_details")
        if (
            (result.reasoning_tokens is not None and result.reasoning_tokens > 0)
            or (isinstance(reasoning, str) and bool(reasoning.strip()))
            or (isinstance(reasoning_details, list) and reasoning_details != [])
        ):
            raise _CheckError("reasoning_only_response", refused=False)
        raise _CheckError("empty_response", refused=False)


def check_endpoint(
    request: CheckRequest,
    *,
    client: OpenAI | None = None,
    metadata_client: httpx.Client | None = None,
) -> CheckResult:
    """Check one selected endpoint; injected clients remain caller-owned and must not redirect."""
    started = monotonic()
    result = CheckResult(
        profile=_safe_label(request.profile), requested_model=_safe_label(request.model)
    )
    secret: SecretStr | None = None
    owned: OpenAI | None = None
    owned_metadata: httpx.Client | None = None
    try:
        overrides: dict[str, JsonValue] = {"default_profile": request.profile}
        if request.model is not None:
            overrides["profiles"] = {request.profile: {"model": request.model}}
        try:
            settings = load_settings(request.config, overrides=overrides)
        except ConfigurationError:
            raise _CheckError("invalid_configuration") from None
        profile = settings.profiles[request.profile]
        model = profile.model
        if model is None or model == "auto_free_tools":
            raise _CheckError("explicit_model_required")
        result.requested_model = model
        provider = _provider(profile, request)
        if provider == "local" and profile.api_key_env is None:
            key = "local-unused"
        else:
            try:
                secret = lookup_credential(profile, dotenv_path=request.env_file)
            except ConfigurationError:
                raise _CheckError("missing_credentials") from None
            key = secret.get_secret_value()
        extra_body: dict[str, JsonValue] | None = None
        if provider == "openrouter":
            if profile.free_eligible is False or (profile.price_in or profile.price_out):
                raise _CheckError("paid_profile_refused")
            if metadata_client is None:
                owned_metadata = DefaultHttpxClient(follow_redirects=False, trust_env=False)
                metadata_client = owned_metadata
            disable_reasoning = _verify_free_model(model, metadata_client, request.timeout, result)
            extra_body = {
                "provider": {
                    "max_price": {"prompt": 0, "completion": 0, "request": 0},
                    "require_parameters": True,
                    "allow_fallbacks": False,
                },
                "plugins": [],
            }
            if disable_reasoning:
                extra_body["reasoning"] = {"enabled": False}
            result.billing_assurance = "zero_price_constraints"
        elif provider == "groq":
            result.billing_assurance = "manual_free_tier"
        else:
            result.billing_assurance = "local_service"
        if client is None:
            owned = OpenAI(
                api_key=key,
                base_url=profile.base_url,
                max_retries=0,
                timeout=request.timeout,
                http_client=DefaultHttpxClient(follow_redirects=False, trust_env=False),
            )
            client = owned
        else:
            client = client.with_options(
                api_key=key, base_url=profile.base_url, max_retries=0, timeout=request.timeout
            )
        result.request_count += 1
        completion = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": request.query}],
            max_tokens=request.max_tokens,
            extra_body=extra_body,
        )
        _read_completion(completion, result)
        result.outcome = "success"
        result.code = "ok"
    except _CheckError as error:
        result.outcome = "refused" if error.refused else "failed"
        result.code = error.code
    except (APITimeoutError, httpx.TimeoutException):
        result.outcome, result.code = "failed", "timeout"
    except (APIConnectionError, httpx.TransportError):
        result.outcome, result.code = "failed", "connection_failed"
    except APIStatusError as error:
        result.outcome, result.code = "failed", _status_code(error.status_code)
    except httpx.HTTPStatusError as error:
        result.outcome, result.code = "failed", _status_code(error.response.status_code)
    except (APIResponseValidationError, ValidationError, json.JSONDecodeError, UnicodeError):
        result.outcome, result.code = "failed", "invalid_response"
    finally:
        if owned is not None:
            owned.close()
        if owned_metadata is not None:
            owned_metadata.close()
        result.profile = _safe_label(result.profile, secret)
        result.requested_model = _safe_label(result.requested_model, secret)
        result.actual_model = _safe_label(result.actual_model, secret)
        result.elapsed_ms = (monotonic() - started) * 1000
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print(CheckResult(code="invalid_arguments").model_dump_json())
        raise SystemExit(2)


def main(argv: Sequence[str] | None = None) -> int:
    """Standalone CLI; bare invocation refuses and help/profile listing stay offline."""
    parser = _Parser(description=__doc__)
    parser.add_argument("--profile", help="One configured profile; no fallback")
    parser.add_argument("--model", help="Explicit model for null/discovery drafts")
    parser.add_argument("--config", type=Path, help="Explicit YAML overrides")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument(
        "--query", default=_DEFAULT_QUERY, help="Nonempty query, at most 4000 characters"
    )
    parser.add_argument(
        "--timeout", type=float, default=20, help="Per-HTTP timeout, 0 < seconds <= 120"
    )
    parser.add_argument("--max-tokens", type=int, default=128, help="Output limit, 1 to 1024")
    parser.add_argument("--allow-hosted", action="store_true")
    parser.add_argument("--confirm-groq-free-tier", action="store_true")
    parser.add_argument(
        "--list-profiles", action="store_true", help="Offline list; never reads keys"
    )
    values = vars(parser.parse_args(list(argv) if argv is not None else None))
    listing = values.pop("list_profiles")
    if listing:
        try:
            settings = load_settings(values["config"])
        except ConfigurationError:
            print(CheckResult().model_dump_json())
            return 2
        print(
            json.dumps(
                [
                    {"profile": _safe_label(name), "model": _safe_label(profile.model)}
                    for name, profile in settings.profiles.items()
                ]
            )
        )
        return 0
    try:
        request = CheckRequest.model_validate(values)
    except ValidationError:
        print(CheckResult().model_dump_json())
        return 2
    result = check_endpoint(request)
    print(result.model_dump_json())
    return {"success": 0, "failed": 1, "refused": 2}[result.outcome]


if __name__ == "__main__":
    raise SystemExit(main())
