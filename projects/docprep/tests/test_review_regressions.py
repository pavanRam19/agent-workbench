"""Five concentrated independent-review findings; only synthetic clients and files."""

import json
import logging
import warnings
from pathlib import Path

import httpx
import pytest

from docprep.checks.pii import sanitize
from docprep.chunking.validate import validate_chunk
from docprep.config import LoggingSettings, Profile, Settings
from docprep.errors import ProvenanceError
from docprep.llm import Budget, LiteTransport, RoutedClient, adapt
from docprep.logging import OperationalLog
from docprep.output.writer import publish
from docprep.parsing.html import parse_html
from docprep.workspace import Workspace


def prepared(tmp_path, duplicate=False):
    source = tmp_path / "inputs"
    source.mkdir()
    (source / "a.txt").write_text("Synthetic source guidance " * 100, encoding="utf-8")
    if duplicate:
        (source / "b.txt").write_text("Synthetic source guidance " * 100, encoding="utf-8")
    w = Workspace(source, Settings())
    w.scan()
    w.parse()
    w.clean()
    w.find_duplicates()
    w.check()
    w.chunk()
    return w


@pytest.mark.parametrize("field", ["provider", "model", "error_code", "error_type"])
def test_log_labels_reject_unconfigured_and_opaque_credentials(tmp_path, capsys, field):
    recognizable = "sk-" + "SyntheticUnconfiguredCredential" * 2
    opaque = "OpaqueConfiguredCredential"
    path = tmp_path / "run.jsonl"
    with OperationalLog(path, "synthetic", LoggingSettings()) as log:
        log.secrets = (opaque,)
        for credential in (recognizable, opaque):
            log.event("run_failed", level=logging.WARNING, **{field: credential})
    text = path.read_text(encoding="utf-8")
    captured = capsys.readouterr()
    assert recognizable not in text + captured.err + captured.out
    assert opaque not in text + captured.err + captured.out
    assert len(text.splitlines()) == 2
    assert all(field not in json.loads(line) for line in text.splitlines())


def test_unrelated_warning_survives_actual_router_boundary():
    def handle(request):
        warnings.warn("application warning during provider call", UserWarning, stacklevel=1)
        warnings.warn_explicit(
            "Pydantic serializer warnings: PRIVATE_SYNTHETIC_REASONING",
            UserWarning,
            filename="site-packages/litellm/llms/openai/openai.py",
            lineno=1,
        )
        return httpx.Response(
            200,
            json={
                "id": "safe",
                "object": "chat.completion",
                "created": 1,
                "model": "existing",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "visible"},
                    }
                ],
            },
            request=request,
        )

    transport = LiteTransport(http_transport=httpx.MockTransport(handle))
    profile = Profile(
        name="local", base_url="http://localhost:8181/v1", model="existing", hosted=False
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        reply = adapt(
            transport.chat(
                profile, "existing", "synthetic-key", [{"role": "user", "content": "safe"}], [], 32
            )
        )
    assert reply.content == "visible"
    assert [str(w.message) for w in caught] == ["application warning during provider call"]
    assert transport.diagnostic_count > 0


def test_discovery_private_diagnostics_filtered_but_application_warning_survives(caplog):
    marker = "PRIVATE_SYNTHETIC_DISCOVERY"

    def handle(request):
        warnings.warn("application warning during discovery", UserWarning, stacklevel=1)
        warnings.warn_explicit(
            "Pydantic serializer warnings: " + marker,
            UserWarning,
            filename="site-packages/httpx/_models.py",
            lineno=1,
        )
        logging.getLogger("httpx").warning(marker)
        return httpx.Response(200, json={"data": []}, request=request)

    p = Profile(name="local", base_url="http://localhost:8181/v1", model="existing", hosted=False)
    client = RoutedClient(
        Settings(profiles={"local": p}, routes=["local"]),
        Budget(),
        allow_hosted=False,
        http=httpx.Client(transport=httpx.MockTransport(handle)),
    )
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert client._get(p.base_url + "/models", p) == {"data": []}
    assert [str(w.message) for w in caught] == ["application warning during discovery"]
    assert marker not in caplog.text
    assert client.diagnostic_count >= 2
    assert client.budget.requests == 1


@pytest.mark.parametrize(
    "markup,expected",
    [
        ("<p>A<br>B</p>", "A\nB\n"),
        ("<p>A<b>B</b>C</p>", "ABC\n"),
        ("<p>A <b>B</b>C <code>  x   y </code>Z</p>", "A BC   x   y Z\n"),
        ("<p><code>  x   y </code></p>", "  x   y \n"),
        ("<pre>  x<br>    y</pre>", "  x\n    y\n"),
    ],
)
def test_html_descendant_breaks_code_and_exact_block_coordinates(markup, expected):
    parsed = parse_html(markup.encode())
    assert parsed.text == expected
    assert len(parsed.blocks) == 1
    assert (parsed.blocks[0].span.start, parsed.blocks[0].span.end) == (0, len(expected))
    assert parsed.text[parsed.blocks[0].span.start : parsed.blocks[0].span.end] == expected


@pytest.mark.parametrize(
    "field", ["metadata", "doc_id", "source_doc_id", "source_path", "source_hash", "chunk_hash"]
)
def test_metadata_identity_and_hash_tampering_fatal_before_publication(tmp_path, field):
    w = prepared(tmp_path)
    item = w.active()[0]
    chunk = item.chunks[0]
    assert chunk.metadata
    if field == "metadata":
        chunk.metadata.title = "Fabricated title"
    elif field == "doc_id":
        chunk.doc_id = "0" * 16
    elif field == "source_doc_id":
        chunk.source.doc_id = "0" * 16
    elif field == "source_path":
        chunk.source.path = Path("wrong.txt")
    elif field == "source_hash":
        chunk.source.sha256 = "0" * 64
    else:
        chunk.sha256 = "0" * 64
    with pytest.raises(ProvenanceError):
        validate_chunk(chunk, item)
    output = tmp_path / "output"
    output.mkdir()
    with pytest.raises(ProvenanceError):
        publish(w, output, "synthetic", copy_raw=False)
    assert not (output / "current.json").exists()


def test_mutable_document_metadata_deep_copy_isolation(tmp_path):
    w = prepared(tmp_path, duplicate=True)
    item = w.active()[0]
    chunk = item.chunks[0]
    doc = item.document.metadata
    assert doc and chunk.metadata
    assert chunk.metadata is not doc and chunk.metadata.keywords is not doc.keywords
    assert chunk.metadata.represented_sources[0] is not doc.represented_sources[0]
    original = doc.model_copy(deep=True)
    chunk.metadata.keywords.append("ChunkOnlySynthetic")
    chunk.metadata.represented_sources[0].path = Path("ChunkOnlySynthetic.txt")
    assert doc == original
    chunk_snapshot = chunk.metadata.model_copy(deep=True)
    doc.keywords.append("DocumentOnlySynthetic")
    doc.represented_sources[0].path = Path("DocumentOnlySynthetic.txt")
    assert chunk.metadata == chunk_snapshot
    with pytest.raises(ProvenanceError):
        validate_chunk(chunk, item)


def test_real_pdf_comparative_metrics_do_not_fabricate_improvement(tmp_path):
    from reportlab.pdfgen import canvas  # noqa: PLC0415 - optional synthetic sample dependency

    source = tmp_path / "inputs"
    source.mkdir()
    pdf = canvas.Canvas(str(source / "a.pdf"), invariant=1)
    for page in (1, 2):
        pdf.drawString(40, 780, "Synthetic guide")
        for row in range(10):
            pdf.drawString(40, 730 - row * 20, f"Left page {page} row {row} source evidence.")
            pdf.drawString(320, 730 - row * 20, f"Right page {page} row {row} source evidence.")
        pdf.showPage()
    pdf.save()
    w = Workspace(source, Settings())
    w.scan()
    w.parse(parser="pdfplumber")
    first = w.active()[0].parsed
    assert first and first.blocks
    w.parse(parser="pdfium")
    second = w.active()[0].parsed
    assert second and second.blocks
    finding = next(f for f in w.findings if f.kind == "parser_choice")
    assert finding.evidence["compared"] is True
    assert finding.evidence["selected_better"] == (second.quality > first.quality)
    assert second.comparisons == [
        {
            "parser": p.parser,
            "quality": p.quality,
            "replacement_ratio": p.replacement_ratio,
            "alpha_word_ratio": p.alpha_word_ratio,
        }
        for p in (first, second)
    ]
    assert {r.rectangle.page for p in (first, second) for r in p.blocks if r.rectangle} == {1, 2}


def test_code_owned_numeric_uuid_prefix_does_not_corrupt_bundle_pointer(tmp_path, monkeypatch):
    from types import SimpleNamespace  # noqa: PLC0415 - deterministic exact full-check regression

    from docprep.agent.scripted import ScriptedClient  # noqa: PLC0415
    from docprep.api import run_hygiene  # noqa: PLC0415
    from docprep.models import RunRequest  # noqa: PLC0415
    from docprep.output.writer import read_bundle  # noqa: PLC0415

    monkeypatch.setattr(
        "docprep.api.uuid.uuid4", lambda: SimpleNamespace(hex="4242424242424242abcdefabcdefabcdef")
    )
    source = tmp_path / "inputs"
    source.mkdir()
    (source / "a.txt").write_text("Synthetic source guidance " * 100)
    request = RunRequest(task="prepare", input_dir=source, output_dir=tmp_path / "output")
    result = run_hygiene(request, client=ScriptedClient())
    assert result.outcome == "done" and result.published
    assert not result.publication_diagnostics
    assert read_bundle(request.output_dir) == result.output_paths["bundle"]


def test_code_card_prefix_is_not_a_standalone_card_but_real_pan_still_redacts():
    code = "4242424242424242abcdefabcdefabcdef"
    assert sanitize(code) == code
    assert sanitize("Card: 4242424242424242.") == "Card: [CARD]."
