"""Acceptance smoke contracts, expanded by focused adversarial tests."""

# Imports deliberately stay inside tests so the missing-implementation baseline
# records one failure per criterion rather than a single collection error.
# ruff: noqa: PLC0415

import hashlib
import json
from pathlib import Path

import pytest

from docprep.config import ChunkPreset, Settings
from docprep.models import RunRequest


def test_ac2_preview_is_private():
    from docprep.checks.pii import sanitize

    assert sanitize("mail jane@example.test key sk-abcdefghijklmnopqrstuv") == (
        "mail [EMAIL] key [SECRET]"
    )
    assert sanitize("opaque_value", secrets=("opaque_value",)) == "[SECRET]"


def test_ac3_routing_is_bounded():
    from docprep.llm import Budget, BudgetExhausted

    budget = Budget(max_requests=1)
    budget.admit()
    with pytest.raises(BudgetExhausted):
        budget.admit()
    assert budget.requests == 1


def test_ac4_registry_is_typed():
    from docprep.tools.registry import Arguments, Registry

    registry = Registry()
    registry.register("example", Arguments, lambda args: {"ok": True})
    assert registry.execute("example", "{}")["error"] == "invalid_arguments"
    assert registry.execute("unknown", '{"why":"inspect"}')["error"] == "unknown_tool"


def test_ac5_prerequisites(tmp_path):
    from docprep.workspace import Workspace

    source = tmp_path / "inputs"
    source.mkdir()
    (source / "a.txt").write_text("Text " * 100, encoding="utf-8")
    workspace = Workspace(source, Settings())
    workspace.scan()
    with pytest.raises(ValueError, match="parsed"):
        workspace.clean()
    assert workspace.missing()


def test_ac6_source_identity(tmp_path):
    from docprep.scan import scan

    (tmp_path / "a.txt").write_bytes(b"original")
    records = scan(tmp_path)
    assert records[0].document.doc_id == hashlib.sha256(b"a.txt").hexdigest()[:16]
    assert records[0].document.sha256 == hashlib.sha256(b"original").hexdigest()


def test_ac7_decoding():
    from docprep.parsing.text import parse_text

    parsed = parse_text("# Title\ncaf\u00e9".encode("cp1252"), markdown=True)
    assert "caf\u00e9" in parsed.text
    assert parsed.blocks[0].heading_path == ["Title"]
    assert "encoding_repaired" in parsed.observations


def test_ac8_map_composition():
    from docprep.cleaning.edits import Edit, MappedText

    mapped = MappedText.original("a caf\u00e9@example.test z")
    mapped = mapped.apply([Edit(2, 19, "[EMAIL]", "pii_email")])
    assert mapped.text == "a [EMAIL] z"
    assert mapped.source_spans(2, 9)[0].start == 2
    assert mapped.source_spans(2, 9)[0].end == 19


def test_ac9_empty_shingles():
    from docprep.dedup.near import similarity

    assert similarity("a", "b") == 0
    assert similarity("one two three four five", "one two three four five") == 1


def test_ac10_evidenced_metadata():
    from docprep.enrich.basic import metadata

    meta = metadata("# Safety\nPublished 2025-01-02\nUnique safety guidance.", "a.md")
    assert str(meta.date) == "2025-01-02"
    assert meta.title == "Safety"


def test_ac11_chunk_limits():
    from docprep.chunking.structure import boundaries, token_count

    text = ("word " * 2500) + "[EMAIL]"
    policy = ChunkPreset(target_tokens=250, overlap_tokens=25)
    spans = boundaries(text, policy)
    assert len(spans) > 1
    assert all(token_count(text[s.start : s.end]) <= 275 for s in spans)
    assert spans[-1].end == len(text)


def test_ac12_validation_is_fatal():
    from docprep.chunking.validate import validate_chunk
    from docprep.errors import ProvenanceError

    with pytest.raises(ProvenanceError):
        validate_chunk(None, None)


def test_ac13_untrusted_pointer(tmp_path):
    from docprep.output.writer import read_bundle

    (tmp_path / "current.json").write_text(
        json.dumps({"schema_version": 1, "run_id": "a", "bundle": "../escape"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        read_bundle(tmp_path)


def test_ac14_overlap_refused(tmp_path):
    from docprep.api import run_hygiene

    result = run_hygiene(
        RunRequest(task="prepare", input_dir=tmp_path, output_dir=tmp_path / "out")
    )
    assert result.outcome == "refused"
    assert not result.output_paths


def test_ac15_independent_scoring():
    from docprep.evaluation.score import score

    key = [{"source": "a.txt", "check": "finding:secret:flagged", "phase": 1, "problem": "secret"}]
    result = score(key, [{"source": "wrong.txt", "check": "finding:secret:flagged"}])
    assert (result.tp, result.fp, result.fn) == (0, 1, 1)
    assert result.precision == result.recall == 0


def test_ac16_installed_cli():
    from typer.testing import CliRunner

    from docprep.cli import app

    assert CliRunner().invoke(app, ["--help"]).exit_code == 0


def test_ac17_allowed_logs(tmp_path):
    from docprep.logging import OperationalLog

    with OperationalLog(tmp_path / "run.log.jsonl", "run", Settings().logging) as log:
        log.event("run_started", counts={"documents": 2}, payload="do not store")
    value = json.loads((tmp_path / "run.log.jsonl").read_text(encoding="utf-8"))
    assert value["event"] == "run_started"
    assert "payload" not in value


def test_ac18_documented_fake_client():
    from docprep.agent.scripted import ScriptedClient

    assert callable(ScriptedClient().complete)


def test_ac19_offline_done(tmp_path):
    from docprep.agent.scripted import ScriptedClient
    from docprep.api import run_hygiene

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "a.md").write_text("# Guide\n" + "Synthetic safety guidance. " * 60, encoding="utf-8")
    result = run_hygiene(
        RunRequest(task="prepare", input_dir=inputs, output_dir=tmp_path / "out"),
        client=ScriptedClient(),
    )
    assert result.outcome == "done"
    assert result.published and result.chunk_count > 0
    assert Path(result.output_paths["bundle"]).is_dir()


def test_ac20_live_guard_is_present():
    assert "live" in (Path(__file__).parent / "test_live_acceptance.py").read_text(encoding="utf-8")
