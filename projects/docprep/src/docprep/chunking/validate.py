"""Fatal source-grounding checks, independent of model completion claims."""

import hashlib
from typing import TYPE_CHECKING

from docprep.chunking.provenance import source_ref
from docprep.chunking.structure import token_count
from docprep.errors import ProvenanceError
from docprep.models import Chunk

if TYPE_CHECKING:
    from docprep.workspace import Item


def validate_chunk(chunk: Chunk | None, item: "Item | None") -> None:
    """Validate slice, identity, map replay, extracted bounds and exact PDF evidence."""
    if chunk is None or item is None or item.mapped is None or item.parsed is None:
        raise ProvenanceError("missing_provenance")
    mapped = item.mapped
    if item.chunk_policy is None or chunk.token_count > (
        item.chunk_policy.target_tokens + item.chunk_policy.overlap_tokens
    ):
        raise ProvenanceError("chunk_policy_limit")
    mapped.validate()
    if mapped.extracted != item.parsed.text:
        raise ProvenanceError("extracted_text_changed")
    span = chunk.clean_span
    if not 0 <= span.start < span.end <= len(mapped.text):
        raise ProvenanceError("chunk_bounds")
    if (
        chunk.text != mapped.text[span.start : span.end]
        or chunk.doc_id != item.document.doc_id
        or chunk.id != f"{item.document.doc_id}-{chunk.index:04d}"
        or chunk.sha256 != hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()
        or chunk.token_count != token_count(chunk.text)
        or chunk.source != source_ref(item, span)
        or chunk.metadata != item.document.metadata
    ):
        raise ProvenanceError("chunk_evidence_mismatch")
    if any(s.end > len(item.parsed.text) for s in chunk.source.spans):
        raise ProvenanceError("extracted_bounds")
    if item.document.type == "pdf" and (
        not chunk.source.rectangles
        or any(r.page > item.parsed.pages for r in chunk.source.rectangles)
    ):
        raise ProvenanceError("pdf_evidence_missing")
