"""Collection tools strip public rationale before invoking deterministic stage owners."""

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import Field

from docprep.output.writer import publish
from docprep.tools.registry import Arguments, Registry, T
from docprep.workspace import Workspace


class Status(Arguments):
    list_documents: bool = Field(
        default=False, description="True lists document IDs, 40 per page. Rarely needed."
    )
    offset: int = Field(default=0, ge=0, description="Page start, from next_offset.")


class Batch(Arguments):
    doc_ids: list[str] | None = Field(
        default=None, max_length=100, description="Omit to process every active document."
    )


class Parse(Batch):
    parser: Literal["pdfplumber", "pdfium"] = Field(
        default="pdfplumber",
        description="PDF parser. Use pdfium only for PDFs flagged with low quality.",
    )


class Check(Batch):
    quarantine_quality: bool = Field(
        default=True, description="Keep true so too-short documents are quarantined."
    )


class ChunkArgs(Batch):
    preset: str | None = Field(
        default=None, description="small, standard or large. Omit for the configured size."
    )


class Inspect(Arguments):
    doc_id: str | None = Field(default=None, description="Document to preview.")
    group_id: str | None = Field(default=None, description="Duplicate group to preview.")


class Resolve(Arguments):
    group_id: str = Field(description="An inspected group ID from groups.")
    keeper: str = Field(description="Document to keep; normally the group's keeper value.")
    retain: bool = Field(
        default=False, description="False drops the copy. True keeps both documents."
    )


class Quarantine(Arguments):
    doc_id: str = Field(description="Document to exclude from the export.")
    reason: str = Field(
        description="needs_ocr, too_short, empty or extraction_quality, matching its evidence."
    )


class Review(Arguments):
    doc_id: str = Field(description="Document with low extraction quality.")
    kind: str = Field(default="quality", description="Only quality is accepted.")


def _progress(workspace: Workspace) -> dict[str, object]:
    state = workspace.status()
    return {key: state[key] for key in ("documents_missing_stage", "next")}


_DESCRIPTIONS = {
    "scan": "Find and fingerprint all input documents. Always call this first, once.",
    "status": "Show progress and the recommended next step. Other tools already return this.",
    "parse": "Extract text from scanned documents. Reparsing a document restarts its later stages.",
    "inspect": "Preview one document or duplicate group. Required before resolve_duplicate.",
    "clean": "Remove boilerplate and normalize text while keeping source positions. Needs parse.",
    "find_duplicates": (
        "Compare all cleaned documents. Exact copies are dropped automatically; near-duplicates "
        "are returned in groups. Needs clean on every document."
    ),
    "resolve_duplicate": (
        "Decide an inspected near-duplicate group. Drop the copy when similarity is 0.90 or more. "
        "Leave lower-similarity groups alone: they are already queued for human review."
    ),
    "check": (
        "Redact personal data and secrets, and quarantine scanned, empty or too-short documents. "
        "Needs find_duplicates."
    ),
    "quarantine": "Exclude one document for an evidenced reason. check covers the usual cases.",
    "review": "Queue one low-quality document for human review without excluding it.",
    "enrich": "Add title, date and keyword metadata. Optional: chunk does this automatically.",
    "chunk": "Split checked documents into source-linked chunks. Needs check on every document.",
    "export": "Validate and publish the finished collection. Needs every stage on every document.",
    "finish": "End the run. Only succeeds after export with no later changes.",
}


def build_registry(
    workspace: Workspace, output: Path, run_id: str, copy_raw: bool, on_publish: Callable[[], None]
) -> Registry:
    """No model/tool instruction can mark a stage or publication complete directly."""
    registry = Registry()

    def add(name: str, schema: type[T], handler: Callable[[T], object]) -> None:
        registry.register(name, schema, handler, _DESCRIPTIONS[name])

    add("scan", Arguments, lambda _: workspace.scan())
    add(
        "status",
        Status,
        lambda a: workspace.listing(a.offset) if a.list_documents else workspace.status(),
    )
    add("parse", Parse, lambda a: workspace.parse(a.doc_ids, a.parser))
    add("inspect", Inspect, lambda a: workspace.inspect(a.doc_id, a.group_id))
    add("clean", Batch, lambda a: workspace.clean(a.doc_ids))
    add("find_duplicates", Arguments, lambda _: workspace.find_duplicates())
    add(
        "resolve_duplicate",
        Resolve,
        lambda a: workspace.resolve_duplicate(a.group_id, a.keeper, a.retain),
    )
    add("check", Check, lambda a: workspace.check(a.doc_ids, a.quarantine_quality))
    add("quarantine", Quarantine, lambda a: workspace.quarantine_document(a.doc_id, a.reason))
    add("review", Review, lambda a: workspace.review(a.doc_id, a.kind))
    add("enrich", Arguments, lambda _: workspace.enrich())
    add("chunk", ChunkArgs, lambda a: workspace.chunk(a.doc_ids, a.preset))

    def export(_: Arguments) -> dict[str, object]:
        if workspace.missing():
            return {
                "error": "missing_work",
                **_progress(workspace),
            }
        if workspace.published_version != workspace.version:
            generation = run_id if workspace.bundle is None else f"{run_id}-v{workspace.version}"
            publish(workspace, output, generation, copy_raw=copy_raw)
            on_publish()
        return {"published": True, "run_id": run_id, "next": workspace.next_step()}

    def finish(_: Arguments) -> dict[str, object]:
        if workspace.missing() or workspace.published_version != workspace.version:
            return {
                "error": "missing_work_or_current_publication",
                **_progress(workspace),
            }
        return {"done": True}

    add("export", Arguments, export)
    add("finish", Arguments, finish)
    return registry
