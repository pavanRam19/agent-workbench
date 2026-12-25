"""Actual allowed-field logs, rotation and failure visibility."""

import json
import logging

from docprep.config import LoggingSettings
from docprep.logging import OperationalLog


def test_schema_correlation_and_secret_free_errors(tmp_path):
    root_handlers = logging.getLogger().handlers.copy()
    path = tmp_path / "run.log.jsonl"
    with OperationalLog(path, "run", LoggingSettings(), ("opaque_secret",)) as log:
        log.event(
            "tool_completed",
            step=1,
            tool="parse",
            counts={"documents": 50},
            error_type="opaque_secret",
            payload="private@example.test",
        )
    record = json.loads(path.read_text())
    assert record["run_id"] == "run" and record["step"] == 1 and record["tool"] == "parse"
    assert "opaque_secret" not in path.read_text() and "payload" not in record
    assert root_handlers == logging.getLogger().handlers
    assert not log.logger.handlers


def test_summary_volume_independent_of_chunk_count(tmp_path):
    path = tmp_path / "run.log.jsonl"
    with OperationalLog(path, "run", LoggingSettings()) as log:
        for chunks in (1, 100, 10000):
            log.event("tool_completed", tool="chunk", counts={"chunks": chunks})
    assert len(path.read_text().splitlines()) == 3


def test_rotation_and_disabled_debug_laziness(tmp_path):
    class Expensive:
        def __str__(self):
            raise AssertionError("disabled debug evaluated")

    path = tmp_path / "run.log.jsonl"
    with OperationalLog(path, "run", LoggingSettings(max_bytes=300, backup_count=2)) as log:
        log.event("tool_completed", level=logging.DEBUG, counts=Expensive())
        for _ in range(20):
            log.event("tool_completed", tool="chunk", counts={"chunks": 10000})
    assert len(list(tmp_path.iterdir())) <= 3
    assert (tmp_path / "run.log.jsonl.1").exists()


def test_rerun_cleanup_and_nonrecursive_sink_failure(tmp_path, capsys, monkeypatch):
    path = tmp_path / "run.log.jsonl"
    with OperationalLog(path, "run", LoggingSettings()) as log:

        def fail(record):
            log.handler.handleError(record)

        monkeypatch.setattr(log.handler, "emit", fail)
        log.event("tool_completed")
        assert log.failed
    assert "operational_log_sink_failed" in capsys.readouterr().err
    assert not log.logger.handlers
