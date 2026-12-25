"""Construct exact chunk evidence from composed local maps and positioned parser blocks."""

import hashlib
from typing import TYPE_CHECKING

from docprep.chunking.structure import token_count
from docprep.models import Chunk, SourceRef, Span

if TYPE_CHECKING:
    from docprep.workspace import Item


def source_ref(item: "Item", span: Span) -> SourceRef:
    """Near represented sources remain separate; keeper offsets are never copied to them."""
    assert item.mapped and item.parsed
    spans = item.mapped.source_spans(span.start, span.end)
    intersecting = [
        block
        for block in item.parsed.blocks
        if any(block.span.start < s.end and s.start < block.span.end for s in spans)
    ]
    rectangles = [
        block.rectangle.model_copy(deep=True) for block in intersecting if block.rectangle
    ]
    headings: list[str] = next(
        (block.heading_path for block in intersecting if block.heading_path), list[str]()
    )
    return SourceRef(
        path=item.document.path,
        sha256=item.document.sha256,
        doc_id=item.document.doc_id,
        spans=spans,
        rectangles=rectangles,
        heading_path=headings,
    )


def make_chunk(item: "Item", span: Span, index: int) -> Chunk:
    assert item.mapped
    text = item.mapped.text[span.start : span.end]
    return Chunk(
        id=f"{item.document.doc_id}-{index:04d}",
        doc_id=item.document.doc_id,
        index=index,
        text=text,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        token_count=token_count(text),
        clean_span=span,
        source=source_ref(item, span),
        metadata=item.document.metadata.model_copy(deep=True) if item.document.metadata else None,
    )
