"""Offline contracts for document and run representations."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from docprep.config import Settings
from docprep.errors import ExportBlockedError, ProvenanceError, RunRefusedError
from docprep.models import (
    Chunk,
    DocMeta,
    Document,
    GeneratedField,
    Limits,
    Rect,
    ReviewItem,
    RunRequest,
    RunResult,
    SourceRef,
    Span,
    Stage,
)


@pytest.mark.parametrize("start,end", [(-1, 2), (0, 0), (3, 2)])
def test_span_and_rect_validation(start: int, end: int) -> None:
    with pytest.raises(ValidationError):
        Span(start=start, end=end)


@pytest.mark.parametrize(
    "changes",
    [
        {"page": 0},
        {"x1": 0},
        {"y1": -1},
        {"x0": float("nan")},
        {"y0": float("inf")},
    ],
)
def test_invalid_pdf_rectangles(changes: dict[str, float]) -> None:
    data = {"page": 1, "x0": 0, "y0": 0, "x1": 10, "y1": 20} | changes
    with pytest.raises(ValidationError):
        Rect.model_validate(data)


def test_chunk_json_roundtrip() -> None:
    source = SourceRef(
        path=Path("notes/report.pdf"),
        sha256="a" * 64,
        doc_id="report",
        page=1,
        heading_path=["Introduction"],
        spans=[Span(start=0, end=3)],
        rectangles=[Rect(page=1, x0=0, y0=0, x1=10, y1=20)],
    )
    chunk = Chunk(
        id="report-0000",
        doc_id="report",
        index=0,
        text="Hi!",
        sha256="b" * 64,
        token_count=2,
        clean_span=Span(start=0, end=3),
        source=source,
        metadata=DocMeta.model_validate(
            {"date": "2026-12-25", "summary": {"value": "", "model": "test"}}
        ),
    )
    assert Chunk.model_validate_json(chunk.model_dump_json()) == chunk
    assert chunk.metadata is not None and chunk.metadata.date is not None
    assert chunk.metadata.tags is None
    # No file or source-bounds validation belongs to this representation.
    assert Chunk.model_validate(chunk.model_dump() | {"text": "different"}).text == "different"


def test_collection_defaults_independent_and_generated_marker_enforced() -> None:
    first = Document(doc_id="one", path=Path("one.txt"), sha256="a" * 64, type="txt")
    second = Document(doc_id="two", path=Path("two.txt"), sha256="b" * 64, type="docx")
    first.stages.add(Stage.parsed)
    assert second.stages == set()
    assert second.parser is None and second.metadata is None
    meta, other_meta = DocMeta(), DocMeta()
    meta.keywords.append("one")
    assert other_meta.keywords == []
    result, other_result = RunResult(run_id="one"), RunResult(run_id="two")
    result.reviews.append(ReviewItem(doc_id="one", kind="quality", reason="inspect"))
    assert other_result.reviews == []
    with pytest.raises(ValidationError):
        GeneratedField.model_validate({"value": "text", "model": "test", "generated": False})
    assert GeneratedField(value=[""], model="test").generated is True


def test_request_and_settings_defaults_and_limits() -> None:
    request = RunRequest(task="prepare", input_dir=Path("inputs"), output_dir=Path("outputs"))
    settings = Settings()
    assert request.limits.max_steps == 30
    assert not request.allow_hosted and not request.copy_raw_quarantine
    assert not settings.allow_hosted and not settings.copy_raw_quarantine
    assert (settings.chunking.target_tokens, settings.chunking.overlap_tokens) == (500, 50)
    for field in ("max_steps", "max_requests", "max_tokens", "max_seconds"):
        with pytest.raises(ValidationError):
            Limits.model_validate({field: -1})
    assert Limits(max_requests=0, max_tokens=0).max_requests == 0
    assert RunRequest.model_validate_json(request.model_dump_json()) == request


@pytest.mark.parametrize("path", ["/absolute.txt", "../escape.txt", "C:\\absolute.txt"])
def test_source_paths_are_relative(path: str) -> None:
    with pytest.raises(ValidationError):
        SourceRef.model_validate({"path": path, "sha256": "a" * 64, "doc_id": "one"})


def test_explicit_errors_retain_typed_missing_stages() -> None:
    error = ExportBlockedError({"one": {Stage.checked, Stage.chunked}})
    assert error.missing_stages == {"one": {Stage.checked, Stage.chunked}}
    assert "checked" in str(error)
    assert isinstance(ProvenanceError("invalid_span"), Exception)
    assert isinstance(RunRefusedError("invalid_request"), Exception)
