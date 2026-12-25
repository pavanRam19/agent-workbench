"""Scoped provider diagnostics and one-send wire gate, independent of SDK retries."""

import json
import logging
import warnings
from collections.abc import Callable, Generator
from contextlib import contextmanager
from importlib import import_module
from typing import Any, Literal, cast

import httpx

from docprep.models import BoundaryModel


class ProviderDiagnostic(BoundaryModel):
    """Controlled code/count only, never a warning message, exception or response."""

    code: str = "provider_diagnostic_filtered"
    count: int = 0


class WireFailure(BoundaryModel):
    """Facts read from the raw error response; the library can drop its headers."""

    status: int
    retry_after: str | None = None
    account_limit: Literal["minute", "day"] | None = None


def _wire_failure(response: httpx.Response) -> WireFailure:
    """Classify known account-limit markers without keeping any provider text."""
    failure = WireFailure(
        status=response.status_code, retry_after=response.headers.get("Retry-After")
    )
    if response.status_code == 429:
        body = response.read()
        if b"free-models-per-day" in body:
            failure.account_limit = "day"
        elif b"free-models-per-min" in body:
            failure.account_limit = "minute"
    return failure


class _Filter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self.count = 0

    def filter(self, record: logging.LogRecord) -> bool:
        self.count += 1
        return False


def _private_warning(item: warnings.WarningMessage) -> bool:
    """Only known serializer warnings or warnings originating in provider libraries."""
    filename = "/" + item.filename.replace("\\", "/").lower()
    provider_file = any(
        f"/{directory}/{package}/" in filename
        for directory in ("site-packages", "dist-packages")
        for package in ("litellm", "openai", "httpx", "httpcore", "pydantic")
    )
    return provider_file or str(item.message).startswith("Pydantic serializer warnings:")


@contextmanager
def diagnostics() -> Generator[ProviderDiagnostic]:
    """Capture only this synchronous provider boundary; restore filters/warning state."""
    result = ProviderDiagnostic()
    guard = _Filter()
    names = {"LiteLLM", "LiteLLM Router", "LiteLLM Proxy", "httpx", "openai", "httpcore"}
    names.update(
        name
        for name in logging.Logger.manager.loggerDict
        if name.startswith(("openai.", "httpcore.", "httpx.", "LiteLLM"))
    )
    loggers = [logging.getLogger(name) for name in names]
    for logger in loggers:
        logger.addFilter(guard)
    caught: list[warnings.WarningMessage] = []
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                yield result
            finally:
                # Provider diagnostics are untrusted, including their class/name/message.
                # They are accounted for, not silently ignored or echoed into root handlers.
                result.count = sum(_private_warning(item) for item in caught) + guard.count
    finally:
        for logger in loggers:
            logger.removeFilter(guard)
        # Restore the caller's warning policy before forwarding unrelated application
        # warnings. Nested provider scopes forward once through their enclosing scope.
        for item in caught:
            if not _private_warning(item):
                warnings.warn_explicit(
                    item.message, item.category, item.filename, item.lineno, source=item.source
                )


class _DiscardingExecutor:
    """Drop jobs instead of running them later on another thread."""

    def submit(self, *_args: object, **_kwargs: object) -> None:
        return None


@contextmanager
def without_background_logging() -> Generator[None]:
    """Stop LiteLLM logging our reply on a thread that outlives the diagnostic filter.

    Its success handler serializes the raw response, and the resulting warning can contain
    provider reasoning. DocPrep registers no LiteLLM callbacks, so nothing useful is lost.
    """
    module = cast(Any, import_module("litellm.utils"))
    original = module.executor
    module.executor = _DiscardingExecutor()
    try:
        yield
    finally:
        module.executor = original


class WireGate(httpx.BaseTransport):
    """Validate identity/history before every actual send, never follow redirects."""

    def __init__(
        self,
        transport: httpx.BaseTransport,
        url: str,
        messages: object,
        tools: object,
        admit: Callable[[], None],
        refused: Callable[[], Exception],
    ) -> None:
        self.transport = transport
        self.url = httpx.URL(url)
        self.messages, self.tools = messages, tools
        self.admit, self.refused = admit, refused
        self.sends = 0
        self.failure: Exception | None = None
        self.response_failure: WireFailure | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """No SDK compatibility pass may change history or issue another request."""
        try:
            body = cast(dict[str, object], json.loads(request.content))
            if (
                self.sends
                or request.method != "POST"
                or request.url != self.url
                or body.get("messages") != self.messages
                or body.get("tools", []) != self.tools
            ):
                raise self.refused()
            self.admit()
            self.sends += 1
            response = self.transport.handle_request(request)
            if response.status_code >= 400:
                self.response_failure = _wire_failure(response)
            return response
        except Exception as error:
            self.failure = error
            raise

    def close(self) -> None:
        self.transport.close()
