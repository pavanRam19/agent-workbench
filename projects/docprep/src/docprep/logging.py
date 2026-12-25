"""Allowlisted operational JSONL, separate from bounded sanitized decision traces."""

import datetime
import json
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import TracebackType
from typing import Self, cast

from docprep.checks.pii import sanitize
from docprep.config import LoggingSettings

_EVENTS = {
    "run_started",
    "run_finished",
    "tool_completed",
    "tool_failed",
    "provider_attempt",
    "provider_retry",
    "provider_fallback",
    "quota_wait",
    "publication_started",
    "publication_committed",
    "run_failed",
}
_FIELDS = {
    "step",
    "tool",
    "stage",
    "doc_id",
    "provider",
    "model",
    "attempt",
    "duration_ms",
    "counts",
    "usage",
    "error_code",
    "error_type",
}
_COUNTS = {
    "documents",
    "chunks",
    "quarantine",
    "reviews",
    "requests",
    "tokens",
    "input_tokens",
    "output_tokens",
    "errors",
    "active",
}


class _Handler(RotatingFileHandler):
    failed = False

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802 - stdlib override
        """Never print raw record/exception or recurse through a failed log sink."""
        self.failed = True
        sys.stderr.write("docprep: operational_log_sink_failed\n")


class OperationalLog:
    """Explicit per-run handlers; closes without touching root or embedding handlers."""

    def __init__(
        self, path: Path, run_id: str, settings: LoggingSettings, secrets: tuple[str, ...] = ()
    ) -> None:
        self.run_id = run_id
        self.secrets = secrets
        self.logger = logging.Logger("docprep.run." + run_id, getattr(logging, settings.level))
        self.logger.propagate = False
        path.parent.mkdir(parents=True, exist_ok=True)
        self.handler = _Handler(
            path, maxBytes=settings.max_bytes, backupCount=settings.backup_count, encoding="utf-8"
        )
        self.handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(self.handler)
        self.stderr = logging.StreamHandler()
        self.stderr.setFormatter(logging.Formatter("docprep: %(message)s"))
        self.stderr.setLevel(logging.WARNING)
        self.logger.addHandler(self.stderr)

    @property
    def failed(self) -> bool:
        return self.handler.failed

    def event(self, event: str, *, level: int = logging.INFO, **fields: object) -> None:
        """Allowed-field summaries only; disabled DEBUG does no payload work."""
        if not self.logger.isEnabledFor(level):
            return
        payload: dict[str, object] = {
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "level": logging.getLevelName(level),
            "run_id": self.run_id,
            "event": event if event in _EVENTS else "run_failed",
        }
        for key, value in fields.items():
            if key not in _FIELDS:
                continue
            if key in ("counts", "usage") and isinstance(value, dict):
                payload[key] = {
                    k: v
                    for k, v in cast(dict[str, object], value).items()
                    if k in _COUNTS and isinstance(v, (int, float))
                }
            elif isinstance(value, (int, float)):
                payload[key] = value
            elif (
                isinstance(value, str)
                and len(value) <= 100
                and sanitize(value, self.secrets) == value
                and all(c.isalnum() or c in "_-./:" for c in value)
            ):
                # String fields are only code-owned labels; never exception messages or paths.
                payload[key] = value
        self.logger.log(level, json.dumps(payload, ensure_ascii=True))

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for handler in list(self.logger.handlers):
            try:
                handler.flush()
            except OSError:
                self.handler.failed = True
                sys.stderr.write("docprep: operational_log_sink_failed\n")
            finally:
                try:
                    handler.close()
                except OSError:
                    self.handler.failed = True
                    sys.stderr.write("docprep: operational_log_sink_failed\n")
                finally:
                    self.logger.removeHandler(handler)
