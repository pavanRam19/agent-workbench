"""Clause-level offline proof for independent review; synthetic data/failures only."""

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from docprep.agent.scripted import ScriptedClient
from docprep.agent.trace import replay
from docprep.api import run_hygiene
from docprep.chunking.structure import token_count
from docprep.chunking.validate import validate_chunk
from docprep.cli import app
from docprep.config import ChunkPreset, Settings, Thresholds, load_settings
from docprep.dashboard import cleaned_context, generations, load_chunks, search_chunks
from docprep.enrich.basic import metadata
from docprep.errors import ProvenanceError, RunRefusedError
from docprep.llm import Budget, LiteTransport, RoutedClient
from docprep.logging import OperationalLog
from docprep.models import AcceptanceManifest, RunRequest, Stage
from docprep.output.writer import disjoint, publish, read_bundle, writer_lock
from docprep.parsing.base import Parsed
from docprep.scan import Source
from docprep.tools.corpus_tools import build_registry
from docprep.tools.registry import Arguments, Registry
from docprep.workspace import Workspace


def workspace(tmp_path, texts=None, settings=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name, text in (texts or {"a.txt": "synthetic guidance " * 100}).items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    w = Workspace(tmp_path, settings or Settings())
    w.scan()
    return w


def complete(w):
    w.parse()
    w.clean()
    w.find_duplicates()
    w.check()
    w.chunk()
    return w


def test_fatal_registry_propagation_and_actionable_ids(tmp_path):
    registry = Registry()

    def fatal(args):
        raise ProvenanceError("synthetic_integrity")

    registry.register("fatal", Arguments, fatal)
    with pytest.raises(ProvenanceError):
        registry.execute("fatal", '{"why":"inspect integrity"}')
    w = workspace(tmp_path / "inputs")
    tools = build_registry(w, tmp_path / "out", "run", False, lambda: None)
    for arguments in (
        '{"why":"","doc_ids":["unknown"]}',
        '{"why":"inspect","doc_ids":["unknown"]}',
        '{"why":"inspect","extra":true}',
    ):
        result = tools.execute("parse", arguments)
        assert "error" in result and result["next"]
    assert w.active()[0].document.stages == set()


@pytest.mark.parametrize("refused", [True, False])
def test_scan_refused_and_substituted_alias_never_open_outside(tmp_path, monkeypatch, refused):
    w = workspace(tmp_path / "inputs")
    item = w.active()[0]
    assert item.parsed is None and item.mapped is None
    outside = tmp_path / "outside.txt"
    outside.write_text("PRIVATE SYNTHETIC SENTINEL", encoding="utf-8")
    reads = []
    original_resolve, original_read = Path.resolve, Path.read_bytes

    def resolve(path, *args, **kwargs):
        if not refused and path == item.source.absolute:
            return outside
        return original_resolve(path, *args, **kwargs)

    def read(path):
        if path == outside:
            reads.append(path)
            raise AssertionError("outside bytes opened")
        return original_read(path)

    if refused:
        item.source = Source(item.document, item.source.absolute, "escaping_link")
    monkeypatch.setattr(Path, "resolve", resolve)
    monkeypatch.setattr(Path, "read_bytes", read)
    with pytest.raises(ValueError if refused else ProvenanceError):
        w.parse([item.document.doc_id])
    assert not reads and Stage.parsed not in item.document.stages


def test_both_direction_alias_overlap(tmp_path, monkeypatch):
    inputs = tmp_path / "in"
    inputs.mkdir()
    alias = tmp_path / "alias"
    original = Path.resolve

    def resolve(path, *args, **kwargs):
        return inputs if path == alias else original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(RunRefusedError):
        disjoint(inputs, alias)
    with pytest.raises(RunRefusedError):
        disjoint(alias, inputs / "child")
    with pytest.raises(RunRefusedError):
        disjoint(alias, tmp_path)


@pytest.mark.parametrize("order", ["ab-bc", "bc-ab"])
def test_inherited_ownership_direct_keeper_and_reparse(tmp_path, order):
    texts = {
        "a.txt": " ".join(f"word{i}" for i in range(100)),
        "b.txt": " ".join(f"word{i}" for i in range(105)),
        "c.txt": " ".join(f"word{i}" for i in range(5, 110)),
    }
    w = workspace(tmp_path, texts)
    w.parse()
    w.clean()
    w.find_duplicates()
    ids = {i.document.path.name: i.document.doc_id for i in w.items.values()}
    a, b, c = (ids[name] for name in ("a.txt", "b.txt", "c.txt"))
    ab = next(g for g in w.groups.values() if set(g.members) == {a, b})
    bc = next(g for g in w.groups.values() if set(g.members) == {b, c})
    for g, keeper in [(ab, b), (bc, c)] if order == "ab-bc" else [(bc, c), (ab, b)]:
        w.inspect(group_id=g.id)
        w.resolve_duplicate(g.id, keeper)
    assert w.owners == {a: a, b: c, c: c}
    assert w.items[a].document.quarantine_reason is None
    assert any(r.doc_id == a for r in w.reviews)
    assert not any(f.doc_id == a and f.kind == "duplicate" for f in w.findings)
    w.validate_duplicates()
    w.check()
    w.chunk()
    meta = w.items[c].document.metadata
    assert meta and [s.doc_id for s in meta.represented_sources] == [b]
    assert not meta.represented_sources[0].spans
    w.parse([c])
    assert w.owners == {a: a, b: b, c: c}
    assert not w.groups and len(w.active()) == 3


def test_metrics_configured_boundaries_and_comparative_evidence(tmp_path, monkeypatch):
    parsed = Parsed("word 123", [], "text")
    assert parsed.alpha_word_ratio == 0.5 and parsed.replacement_ratio == 0
    assert not parsed.quality_issues(Thresholds())
    assert "low_alphabetic_ratio" in parsed.quality_issues(Thresholds(alpha_word_ratio=0.51))
    replaced = Parsed("\ufffd" + "a" * 99, [], "text")
    assert replaced.replacement_ratio == 0.01
    assert not replaced.quality_issues(Thresholds(replacement_ratio=0.01))
    assert "replacement_characters" in replaced.quality_issues(Thresholds(replacement_ratio=0.009))
    w = workspace(tmp_path)
    item = w.active()[0]
    item.document.type = "pdf"
    item.parsed = None

    def pdf(data, parser, threshold):
        return Parsed(
            "word " * 80, [], parser, pages=1, quality=0.4 if parser == "pdfplumber" else 0.9
        )

    monkeypatch.setattr("docprep.workspace.parse_pdf", pdf)
    w.parse()
    w.parse(parser="pdfium")
    finding = next(f for f in w.findings if f.kind == "parser_choice")
    assert finding.evidence["compared"] is True and finding.evidence["selected_better"] is True
    assert item.parsed
    assert len(item.parsed.comparisons) == 2


@pytest.mark.parametrize("preset,limit", [("small", 275), ("standard", 550), ("large", 880)])
def test_effective_api_cli_presets_and_pin(tmp_path, preset, limit):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "a.txt").write_text("word " * 6000, encoding="utf-8")
    output = tmp_path / "api"
    result = run_hygiene(
        RunRequest(task="prepare", input_dir=inputs, output_dir=output, chunk_preset=preset),
        client=ScriptedClient(),
    )
    assert result.outcome == "done"
    chunks = load_chunks(result.output_paths["bundle"])
    assert len(chunks) > 1 and all(c.token_count <= limit for c in chunks)
    cliout = tmp_path / "cli"
    run = CliRunner().invoke(
        app, ["run", str(inputs), str(cliout), "--offline-demo", "--preset", preset]
    )
    assert run.exit_code == 0, run.output
    cli_chunks = load_chunks(read_bundle(cliout))
    assert [(c.text, c.token_count) for c in cli_chunks] == [
        (c.text, c.token_count) for c in chunks
    ]
    pinned = Settings(chunking=ChunkPreset(target_tokens=100, overlap_tokens=10))
    w = complete(workspace(tmp_path / "pinned", settings=pinned))
    w.chunk(preset="large")
    assert all(c.token_count <= 110 for i in w.active() for c in i.chunks)


def test_metadata_immutable_source_only_and_stable_ids(tmp_path):
    w = workspace(tmp_path)
    w.parse()
    w.clean()
    w.find_duplicates()
    w.check()
    item = w.active()[0]
    assert item.mapped
    before = item.mapped.text
    w.enrich()
    assert item.mapped.text == before
    assert item.document.metadata
    assert item.document.metadata.summary is item.document.metadata.tags is None
    assert metadata("No evidenced date", "undated.txt").date is None
    w.chunk()
    first = [c.model_dump(mode="json") for c in item.chunks]
    w.chunk()
    assert [c.model_dump(mode="json") for c in item.chunks] == first
    for c in item.chunks:
        assert c.text == before[c.clean_span.start : c.clean_span.end]
        assert c.id == f"{item.document.doc_id}-{c.index:04d}"
        assert token_count(c.text) == c.token_count


def test_complete_bundle_files_counts_and_preserved_originals(tmp_path):
    w = complete(
        workspace(
            tmp_path / "in", {"a.txt": "guidance " * 100, "short.txt": "short", "empty.txt": ""}
        )
    )
    originals = {p.name: p.read_bytes() for p in w.input_dir.iterdir()}
    with writer_lock(tmp_path / "out"):
        bundle = publish(w, tmp_path / "out", "run")
    required = {
        "chunks.jsonl",
        "documents.jsonl",
        "review.jsonl",
        "report.json",
        "report.md",
        "manifest.json",
        "cleaned",
        "quarantine",
    }
    assert required == {p.name for p in bundle.iterdir()}
    docs = [json.loads(line) for line in (bundle / "documents.jsonl").read_text().splitlines()]
    chunks = load_chunks(bundle)
    report = json.loads((bundle / "report.json").read_text())
    assert report["counts"] == {
        "documents": 3,
        "retained": 1,
        "chunks": len(chunks),
        "quarantine": 2,
        "reviews": 0,
    }
    assert len(docs) == 3 and len(list((bundle / "cleaned").iterdir())) == 1
    assert len(list((bundle / "quarantine").iterdir())) == 1
    assert originals == {p.name: p.read_bytes() for p in w.input_dir.iterdir()}


@pytest.mark.parametrize("failure", ["write", "flush", "rotation"])
def test_actual_log_sink_failure_observable_and_closed(tmp_path, monkeypatch, capsys, failure):
    from docprep.config import LoggingSettings  # noqa: PLC0415

    settings = LoggingSettings(max_bytes=300, backup_count=1)
    with OperationalLog(tmp_path / "run.log.jsonl", "run", settings) as log:
        stream = log.handler.stream
        assert stream
        if failure == "rotation":

            def rename(*args):
                raise OSError("PRIVATE SYNTHETIC ERROR")

            monkeypatch.setattr("logging.handlers.os.rename", rename)
        else:

            class FailStream:
                def write(self, value):
                    if failure == "write":
                        raise OSError("PRIVATE SYNTHETIC ERROR")
                    return stream.write(value)

                def flush(self):
                    if failure == "flush":
                        raise OSError("PRIVATE SYNTHETIC ERROR")
                    return stream.flush()

                def close(self):
                    stream.close()

                def tell(self):
                    return stream.tell()

                def seek(self, *args):
                    return stream.seek(*args)

            monkeypatch.setattr(log.handler, "stream", FailStream())
        for _ in range(10):
            log.event("tool_completed", tool="chunk")
        assert log.failed
    assert not log.logger.handlers
    stderr = capsys.readouterr().err
    assert "operational_log_sink_failed" in stderr and "PRIVATE SYNTHETIC ERROR" not in stderr


def test_installed_samples_run_score_outside_project(tmp_path):
    exe = Path(sys.executable).with_name("docprep.exe")
    for args in (
        ["samples", "samples"],
        ["run", "samples/inputs", "outputs", "--offline-demo"],
        ["score", "outputs", "samples/answer_key.json"],
    ):
        result = subprocess.run(
            [str(exe), *args], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False
        )
        assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout)["precision"] >= 0.90


def test_optional_extras_actionable(monkeypatch, tmp_path):
    monkeypatch.setattr("docprep.cli.find_spec", lambda name: None)
    result = CliRunner().invoke(app, ["dashboard"])
    assert result.exit_code == 2 and "uv sync --extra dashboard" in result.output
    import builtins  # noqa: PLC0415

    original = builtins.__import__

    def missing(name, *args, **kwargs):
        if name.startswith("reportlab"):
            raise ImportError("synthetic missing extra")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    result = CliRunner().invoke(app, ["samples", str(tmp_path / "samples")])
    assert result.exit_code == 2 and "uv sync --extra samples" in result.output


def test_full_generation_search_pagination_context_and_saved_runs(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    texts = {
        f"{i:03d}.txt": f"unique_marker_{i} " + "synthetic topic " + ("word" + str(i) + " ") * 100
        for i in range(130)
    }
    for name, text in texts.items():
        (inputs / name).write_text(text, encoding="utf-8")
    req = RunRequest(task="prepare", input_dir=inputs, output_dir=tmp_path / "out")
    first = run_hygiene(req, client=ScriptedClient())
    second = run_hygiene(req, client=ScriptedClient())
    assert first.outcome == second.outcome == "done"
    assert set(generations(req.output_dir)) == {
        first.output_paths["bundle"].name,
        second.output_paths["bundle"].name,
    }
    chunks = load_chunks(first.output_paths["bundle"])
    matches, total = search_chunks(chunks, "unique_marker_129")
    assert len(chunks) > 100 and total == 1 and len(matches) == 1
    assert "unique_marker_129" in cleaned_context(first.output_paths["bundle"], matches[0])
    matches, total = search_chunks(chunks, "", page=1)
    assert len(matches) == 25 and total == len(chunks)


def test_strict_trace_replay_and_configured_secret_scrub(tmp_path):
    req = RunRequest(task="prepare", input_dir=tmp_path / "in", output_dir=tmp_path / "out")
    workspace(req.input_dir)
    result = run_hygiene(req, client=ScriptedClient())
    trace = result.output_paths["trace"]
    assert replay(trace)
    value = json.loads(trace.read_text())
    assert value["histories"] and all(e["arguments"]["why"] for e in value["events"])
    value["events"][0]["why"] = "opaque_synthetic_key"
    trace.write_text(json.dumps(value), encoding="utf-8")
    assert replay(trace, secrets=("opaque_synthetic_key",))[0]["why"] == "[SECRET]"
    value["events"][0]["run_id"] = "wrong"
    trace.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError):
        replay(trace)


def test_routed_acceptance_manifest_complete_fake_evidence(tmp_path, monkeypatch, capsys):
    from docprep.config import Profile  # noqa: PLC0415

    monkeypatch.setenv("SYNTHETIC_ONLY_KEY", "opaque_synthetic_credential")
    actions = [
        "scan",
        "parse",
        "clean",
        "find_duplicates",
        "check",
        "enrich",
        "chunk",
        "export",
        "finish",
    ]
    sends = []

    def http(request):
        sends.append(request)
        if request.method == "GET":
            if request.url.path.endswith("endpoints"):
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "id": "test:free",
                            "endpoints": [
                                {
                                    "status": 0,
                                    "pricing": {"prompt": "0", "completion": "0"},
                                    "supported_parameters": ["tools"],
                                }
                            ],
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "test:free",
                            "pricing": {"prompt": "0", "completion": "0"},
                            "supported_parameters": ["tools"],
                        }
                    ]
                },
            )
        index = sum(r.method == "POST" for r in sends) - 1
        action = actions[index]
        return httpx.Response(
            200,
            json={
                "id": f"completion-{index}",
                "object": "chat.completion",
                "created": 1,
                "model": "test:free",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "reasoning_content": (
                                "PRIVATE SYNTHETIC MARKER opaque_synthetic_credential"
                            ),
                            "tool_calls": [
                                {
                                    "id": f"call-{index}",
                                    "type": "function",
                                    "function": {
                                        "name": action,
                                        "arguments": json.dumps({"why": f"Complete {action}"}),
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    transport = httpx.MockTransport(http)
    p = Profile(
        name="free",
        base_url="https://openrouter.ai/api/v1",
        model="auto_free_tools",
        api_key_env="SYNTHETIC_ONLY_KEY",
    )
    budget = Budget(max_requests=30)
    routed = RoutedClient(
        Settings(profiles={"free": p}, routes=["free"]),
        budget,
        allow_hosted=True,
        transport=LiteTransport(budget=budget, http_transport=transport),
        http=httpx.Client(transport=transport),
    )
    w = workspace(tmp_path / "in")
    result = run_hygiene(
        RunRequest(
            task="prepare synthetic",
            input_dir=w.input_dir,
            output_dir=tmp_path / "out",
            allow_hosted=True,
        ),
        client=routed,
    )
    assert result.outcome == "done", result
    manifest = AcceptanceManifest.model_validate(result.acceptance)
    assert manifest.total_sends == len(sends) == 11 and manifest.credentials_verified
    assert manifest.actual_tokens == 180 and manifest.reserved_tokens > 180
    assert len(manifest.attempts) == 11 and all(
        a.model == "test:free" for a in manifest.attempts if a.stage == "inference"
    )
    assert manifest.entitlements[0].profile == "free"
    assert manifest.trace_replayable
    assert manifest.model_invocations == 9
    assert manifest.reported_usage_attempts == 9 and manifest.unknown_usage_attempts == 0
    text = result.output_paths["trace"].read_text()
    assert "opaque_synthetic_credential" not in text and "PRIVATE SYNTHETIC MARKER" not in text
    assert "PRIVATE SYNTHETIC MARKER" not in capsys.readouterr().err
    assert json.loads(text)["acceptance"] == manifest.model_dump(mode="json")


@pytest.mark.parametrize(
    "usage", [None, {}, {"prompt_tokens": 2}, {"prompt_tokens": None, "completion_tokens": 1}]
)
def test_absent_or_partial_provider_usage_not_claimed(usage):
    from docprep.llm import adapt  # noqa: PLC0415 - focused boundary example

    reply = adapt(
        {"choices": [{"message": {"role": "assistant", "content": "safe"}}], "usage": usage}
    )
    assert not reply.usage_available and reply.input_tokens == reply.output_tokens == 0


def test_replay_rejects_unknown_reasoning_and_history(tmp_path):
    from docprep.agent.trace import replay  # noqa: PLC0415 - reader boundary

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "a.txt").write_text("Synthetic guidance " * 100)
    result = run_hygiene(
        RunRequest(task="prepare", input_dir=inputs, output_dir=tmp_path / "output"),
        client=ScriptedClient(),
    )
    trace = result.output_paths["trace"]
    raw = json.loads(trace.read_text())
    for location in ("reasoning", "history", "published_type"):
        changed = json.loads(json.dumps(raw))
        if location == "reasoning":
            changed["events"][0]["reasoning"] = "DO_NOT_RETAIN"
        elif location == "history":
            changed["histories"]["1"][0]["role"] = "arbitrary"
        else:
            changed["published"] = "true"
        trace.write_text(json.dumps(changed))
        with pytest.raises(ValueError):
            replay(trace)


@pytest.mark.parametrize("parser", ["pdfplumber", "pdfium"])
def test_multipage_redaction_boilerplate_rectangles_and_tampering(tmp_path, parser):
    from reportlab.pdfgen import canvas  # noqa: PLC0415 - optional synthetic sample dependency

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    pdf = canvas.Canvas(str(inputs / "a.pdf"), invariant=1)
    for number in (1, 2):
        pdf.drawString(40, 820, "Synthetic repeated header")
        pdf.drawString(40, 720, "Contact synthetic@example.test")
        for row in range(8):
            pdf.drawString(
                40, 690 - row * 20, f"Page {number} row {row} synthetic guidance and evidence."
            )
        pdf.showPage()
    pdf.save()
    w = Workspace(inputs, load_settings(overrides={"chunking": {"target_tokens": 500}}))
    w.scan()
    w.parse(parser=parser)
    w.clean()
    w.find_duplicates()
    w.check()
    w.chunk()
    item = w.active()[0]
    assert item.mapped and item.parsed
    assert "[EMAIL]" in item.mapped.text and "Synthetic repeated header" not in item.mapped.text
    assert any(b.boilerplate for b in item.parsed.blocks)
    rectangles = [r for c in item.chunks for r in c.source.rectangles]
    assert {r.page for r in rectangles} == {1, 2}
    for chunk in item.chunks:
        validate_chunk(chunk, item)
        assert chunk.text == item.mapped.text[chunk.clean_span.start : chunk.clean_span.end]
        assert all(s.end <= len(item.parsed.text) for s in chunk.source.spans)
    chunk = item.chunks[0]
    chunk.source.rectangles[0].x0 += 0.01
    with pytest.raises(ProvenanceError):
        validate_chunk(chunk, item)
