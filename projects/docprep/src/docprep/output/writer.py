"""Complete immutable bundles; current.json replacement is the only commit point."""

import hashlib
import json
import re
import shutil
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

from docprep.checks.pii import sanitize
from docprep.chunking.validate import validate_chunk
from docprep.errors import ExportBlockedError, ProvenanceError, RunRefusedError
from docprep.models import Stage
from docprep.output.report import report
from docprep.scan import fingerprint, source_bytes

if TYPE_CHECKING:
    from docprep.workspace import Workspace


def disjoint(input_dir: Path, output_dir: Path) -> tuple[Path, Path]:
    """Resolve both directions, including junction/symlink aliases, before creating output."""
    source = input_dir.resolve(strict=True)
    output = output_dir.resolve()
    if not source.is_dir() or source.is_relative_to(output) or output.is_relative_to(source):
        raise RunRefusedError("input_output_overlap_or_invalid_input")
    return source, output


def contained(root: Path, relative: str) -> Path:
    """Reject any existing alias which would redirect a write outside the output root."""
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise ProvenanceError("output_alias_escape")
    return path


@contextmanager
def writer_lock(output: Path) -> Generator[None]:
    """Single-writer lock for the complete run; interrupted locks need manual inspection."""
    output.mkdir(parents=True, exist_ok=True)
    lock = contained(output, ".docprep.lock")
    try:
        stream = lock.open("x", encoding="utf-8")
    except FileExistsError:
        raise RunRefusedError("output_writer_busy") from None
    try:
        with stream:
            stream.write("single active DocPrep run\n")
        yield
    finally:
        lock.unlink(missing_ok=True)


def safe_value(value: object, secrets: tuple[str, ...]) -> object:
    """Sanitize persisted metadata recursively; raw original copying is the only exception."""
    if isinstance(value, str):
        return sanitize(value, secrets)
    if isinstance(value, list):
        return [safe_value(item, secrets) for item in cast(list[object], value)]
    if isinstance(value, dict):
        return {
            str(safe_value(k, secrets)): safe_value(v, secrets)
            for k, v in cast(dict[str, object], value).items()
            if k not in ("reasoning", "reasoning_content")
        }
    return value


def _write(path: Path, value: object, secrets: tuple[str, ...]) -> None:
    path.write_text(
        json.dumps(safe_value(value, secrets), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _jsonl(path: Path, values: Sequence[object], secrets: tuple[str, ...]) -> None:
    path.write_text(
        "".join(
            json.dumps(safe_value(value, secrets), ensure_ascii=False) + "\n" for value in values
        ),
        encoding="utf-8",
    )


def publish(workspace: "Workspace", output: Path, run_id: str, *, copy_raw: bool = False) -> Path:
    """Precommit failures leave previous current unchanged; never return orphan bundles."""
    missing = workspace.missing()
    if missing:
        raise ExportBlockedError(
            {
                key: {Stage(stage) for stage in stages}
                for key, stages in missing.items()
                if key != "collection"
            }
        )
    if not workspace.scanned:
        raise ValueError("scan first")
    workspace.validate_duplicates()
    for item in workspace.items.values():
        if item.source.issue not in ("escaping_link", "unreadable") and (
            hashlib.sha256(
                source_bytes(item.source, workspace.input_dir, allow_scan_issues=True)
            ).hexdigest()
            != item.document.sha256
        ):
            raise ProvenanceError("source_changed")
    for item in workspace.active():
        assert item.mapped
        for index, chunk in enumerate(item.chunks):
            if chunk.index != index:
                raise ProvenanceError("chunk_index_sequence")
            validate_chunk(chunk, item)
            if sanitize(chunk.text, workspace.secrets) != chunk.text:
                raise ProvenanceError("unchecked_sensitive_chunk")
        # Validate meaningful coverage independently of chunker's progress claims.
        covered = bytearray(len(item.mapped.text))
        for chunk in item.chunks:
            covered[chunk.clean_span.start : chunk.clean_span.end] = b"\x01" * (
                chunk.clean_span.end - chunk.clean_span.start
            )
        if any(not covered[i] and not char.isspace() for i, char in enumerate(item.mapped.text)):
            raise ProvenanceError("chunk_coverage_gap")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", run_id):
        raise ProvenanceError("invalid_run_identity")
    state = contained(output, ".state")
    exports = contained(output, "exports")
    state.mkdir(exist_ok=True)
    exports.mkdir(exist_ok=True)
    stage = contained(output, ".state/" + run_id)
    destination = contained(output, "exports/" + run_id)
    if stage.exists() or destination.exists():
        raise ProvenanceError("run_bundle_already_exists")
    stage.mkdir()
    pointer = contained(output, ".state/" + run_id + ".pointer.json")
    try:
        (stage / "cleaned").mkdir()
        (stage / "quarantine").mkdir()
        chunks = [
            chunk.model_dump(mode="json") for item in workspace.active() for chunk in item.chunks
        ]
        documents: list[object] = []
        for item in workspace.items.values():
            value = item.document.model_dump(mode="json")
            if item.mapped and item.document.quarantine_reason is None:
                (stage / "cleaned" / (item.document.doc_id + ".txt")).write_text(
                    item.mapped.text, encoding="utf-8"
                )
                value["edits"] = [
                    [
                        {
                            "start": e.start,
                            "end": e.end,
                            "replacement": e.replacement,
                            "reason": e.reason,
                        }
                        for e in batch
                    ]
                    for batch in item.mapped.history
                ]
            if item.parsed:
                value["parser_evidence"] = item.parsed.comparisons
            documents.append(value)
        quarantines: list[object] = []
        for entry in workspace.quarantine:
            value = entry.model_dump(mode="json")
            item = workspace.items[entry.doc_id]
            if copy_raw and item.source.issue not in ("escaping_link", "unreadable"):
                relative = "quarantine/" + entry.doc_id + item.source.absolute.suffix.lower()
                target = stage / relative
                target.write_bytes(
                    source_bytes(item.source, workspace.input_dir, allow_scan_issues=True)
                )
                if fingerprint(target) != item.document.sha256:
                    raise ProvenanceError("raw_copy_source_changed")
                value["raw_copy_path"] = relative
            quarantines.append(value)
        _jsonl(stage / "chunks.jsonl", chunks, workspace.secrets)
        _jsonl(stage / "documents.jsonl", documents, workspace.secrets)
        _jsonl(
            stage / "review.jsonl",
            [r.model_dump(mode="json") for r in workspace.reviews],
            workspace.secrets,
        )
        _jsonl(stage / "quarantine/quarantine.jsonl", quarantines, workspace.secrets)
        summary = report(workspace, run_id)
        _write(stage / "report.json", summary, workspace.secrets)
        (stage / "report.md").write_text(
            f"# DocPrep run {run_id}\n\nStatus: done\n\n"
            f"Counts: {json.dumps(summary['counts'])}\n\n"
            "Review items are retained unless an inspected direct duplicate decision drops them.\n"
            "Raw quarantine copies are sensitive originals; copying is opt-in.\n",
            encoding="utf-8",
        )
        _write(
            stage / "manifest.json",
            {
                "schema_version": 1,
                "run_id": run_id,
                "workspace_version": workspace.version,
                "sources": [
                    {
                        "doc_id": item.document.doc_id,
                        "path": item.document.path.as_posix(),
                        "sha256": item.document.sha256,
                    }
                    for item in workspace.items.values()
                ],
            },
            workspace.secrets,
        )
        # Recheck originals at the last precommit boundary, after raw copying and staging.
        for item in workspace.items.values():
            if item.source.issue not in ("escaping_link", "unreadable") and (
                hashlib.sha256(
                    source_bytes(item.source, workspace.input_dir, allow_scan_issues=True)
                ).hexdigest()
                != item.document.sha256
            ):
                raise ProvenanceError("source_changed")
        stage.rename(destination)
        _write(pointer, {"schema_version": 1, "run_id": run_id, "bundle": "exports/" + run_id}, ())
        pointer.replace(contained(output, "current.json"))
        # These assignments are the publication truth, before ancillary diagnostics.
        workspace.bundle = destination
        workspace.published_version = workspace.version
        return destination
    finally:
        if stage.exists():
            shutil.rmtree(stage)
        pointer.unlink(missing_ok=True)


def read_bundle(output: Path) -> Path:
    """Read one untrusted pointer once; no silent fallback to older generations."""
    try:
        pointer_raw = cast(
            object, json.loads(contained(output, "current.json").read_text(encoding="utf-8"))
        )
        if not isinstance(pointer_raw, dict):
            raise ValueError("invalid_bundle_pointer")
        pointer = cast(dict[str, object], pointer_raw)
        if (
            pointer.get("schema_version") != 1
            or isinstance(pointer.get("schema_version"), bool)
            or set(pointer) != {"schema_version", "run_id", "bundle"}
        ):
            raise ValueError("invalid_bundle_pointer")
        run_id, bundle = pointer["run_id"], pointer["bundle"]
        if (
            not isinstance(run_id, str)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", run_id)
            or not isinstance(bundle, str)
            or bundle != "exports/" + run_id
        ):
            raise ValueError("invalid_bundle_pointer")
        exports = (output / "exports").resolve(strict=True)
        path = (output / bundle).resolve(strict=True)
        if (
            not exports.is_relative_to(output.resolve())
            or not path.is_relative_to(exports)
            or path.name != run_id
        ):
            raise ValueError("invalid_bundle_containment")
        manifest = cast(
            object, json.loads(contained(path, "manifest.json").read_text(encoding="utf-8"))
        )
        if (
            not isinstance(manifest, dict)
            or cast(dict[str, object], manifest).get("run_id") != run_id
        ):
            raise ValueError("bundle_identity_mismatch")
        return path
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        raise ValueError("missing_or_invalid_bundle_pointer") from None
