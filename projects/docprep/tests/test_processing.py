"""Focused Unicode, structure, PII, identity and source-grounding adversaries."""

import hashlib

import pytest

from docprep.checks.pii import detections, sanitize
from docprep.chunking.structure import boundaries, token_count
from docprep.chunking.validate import validate_chunk
from docprep.cleaning.clean import clean
from docprep.cleaning.edits import Edit, MappedText
from docprep.config import ChunkPreset, Settings
from docprep.dedup.near import similarity
from docprep.enrich.basic import keywords, metadata
from docprep.errors import ProvenanceError
from docprep.parsing.html import parse_html
from docprep.parsing.pdf import parse_pdf
from docprep.parsing.text import parse_text
from docprep.samples import generate_samples
from docprep.workspace import Workspace


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "cp1252"])
def test_non_utf8_and_heading_structure(encoding):
    text = "# Safety\n## Details\ncaf\u00e9 guidance\n"
    parsed = parse_text(text.encode(encoding), markdown=True)
    assert parsed.text == text
    assert parsed.blocks[-1].heading_path == ["Safety", "Details"]


def test_visible_text_and_boilerplate_marking():
    parsed = parse_html(
        b"<nav>Home</nav><main><h1>Guide</h1><p>Real text</p></main><script>secret script</script>"
    )
    assert "secret" not in parsed.text
    assert any(b.boilerplate for b in parsed.blocks)
    assert clean(parsed).text == "Guide\nReal text\n"


def test_code_indentation_preserved():
    text = "# Guide\n```python\n    x = 1\n        y = 2\n```\n"
    assert clean(parse_text(text.encode(), markdown=True)).text == text


def test_composition_through_deletion_and_redaction():
    mapped = MappedText.original("nav caf\u00e9@example.test \U0001f600 tail")
    mapped = mapped.apply([Edit(0, 4, "", "boilerplate")])
    mapped = mapped.apply(detections(mapped.text))
    assert mapped.text == "[EMAIL] \U0001f600 tail"
    assert mapped.source_spans(0, 7)[0].model_dump() == {"start": 4, "end": 21}
    mapped.validate()
    mapped.mapping[0] = (0, 1)
    with pytest.raises(ProvenanceError):
        mapped.validate()


def test_overlap_precedence_dates_versions_and_luhn():
    text = "2025-01-02 version 1.2.3 4111 1111 1111 1111 +1 (202) 555-0147"
    result = sanitize(text)
    assert "2025-01-02" in result and "1.2.3" in result
    assert result.count("[CARD]") == 1 and result.count("[PHONE]") == 1
    assert "[CARD]" not in sanitize("4111 1111 1111 1112")


def test_redaction_induced_equality_is_not_duplicate():
    a = "contact jane@example.test"
    b = "contact bob@example.test"
    assert sanitize(a) == sanitize(b)
    assert similarity(a, b) == 0


def test_evidence_date_and_distinctive_keywords():
    meta = metadata("# A guide\nPublished 2024-02-29\n", "undated.txt")
    assert str(meta.date) == "2024-02-29"
    assert metadata("No date", "a.txt").date is None
    result = keywords({"a": "quasar quasar common", "b": "nebula nebula common"})
    assert result["a"][0] == "quasar"
    assert result["b"][0] == "nebula"


@pytest.mark.parametrize("target,overlap", [(250, 25), (500, 50), (800, 80)])
def test_all_presets_hard_bounds_and_coverage(target, overlap):
    text = "# Guide\n" + "unbroken\U0001f600" * 600 + "\n[EMAIL]\n" + "    code indentation\n" * 300
    spans = boundaries(text, ChunkPreset(target_tokens=target, overlap_tokens=overlap))
    covered = set()
    for span in spans:
        assert token_count(text[span.start : span.end]) <= target + overlap
        covered.update(range(span.start, span.end))
        for placeholder in ("[EMAIL]",):
            start = text.index(placeholder)
            assert not start < span.start < start + len(placeholder)
            assert not start < span.end < start + len(placeholder)
    assert all(i in covered or char.isspace() for i, char in enumerate(text))


@pytest.mark.parametrize("field", ["text", "sha256", "token_count", "id", "source", "mapping"])
def test_tampered_provenance_and_chunk_metadata_fail(tmp_path, field):
    (tmp_path / "a.txt").write_text("Synthetic words " * 100, encoding="utf-8")
    workspace = Workspace(tmp_path, Settings())
    workspace.scan()
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    workspace.check()
    workspace.chunk()
    item = workspace.active()[0]
    chunk = item.chunks[0]
    validate_chunk(chunk, item)
    if field == "source":
        chunk.source.spans[0].end -= 1
    elif field == "mapping":
        assert item.mapped
        item.mapped.mapping[0] = (1, 2)
    elif field == "token_count":
        chunk.token_count += 1
    elif field == "sha256":
        chunk.sha256 = hashlib.sha256(b"wrong").hexdigest()
    else:
        setattr(chunk, field, "wrong")
    with pytest.raises(ProvenanceError):
        validate_chunk(chunk, item)


def test_columns_order_and_both_parsers_have_rectangles(tmp_path):
    inputs, _ = generate_samples(tmp_path)
    for parser in ("pdfplumber", "pdfium"):
        parsed = parse_pdf(inputs / "13-columns.pdf", parser)
        assert parsed.blocks and all(block.rectangle for block in parsed.blocks)
        assert all(block.rectangle and block.rectangle.page == 1 for block in parsed.blocks)
        if parser == "pdfplumber":
            assert "columns_detected" in parsed.observations
            assert parsed.text.index("Left") < parsed.text.index("Right")


def test_oversized_placeholder_configuration_is_actionable():
    with pytest.raises(ValueError, match="placeholder"):
        boundaries("[SECRET]", ChunkPreset(target_tokens=1, overlap_tokens=0))


def test_precheck_preview_and_metadata_are_sanitized_before_truncation(tmp_path):
    value = "opaque_synthetic_credential"
    text = "a" * 985 + " " + value + " jane@example.test"
    (tmp_path / "a.txt").write_text(text, encoding="utf-8")
    workspace = Workspace(tmp_path, Settings(), (value,))
    workspace.scan()
    workspace.parse()
    key = next(iter(workspace.items))
    preview = str(workspace.inspect(doc_id=key))
    assert "opaque" not in preview
    meta = metadata("a" * 150 + " " + value, "a.txt", (value,))
    assert meta.title and "opaque" not in meta.title
