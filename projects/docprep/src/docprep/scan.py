"""Immutable input discovery; never follows files outside the input boundary."""

import fnmatch
import hashlib
from dataclasses import dataclass
from pathlib import Path

from docprep.errors import ProvenanceError
from docprep.models import Document


@dataclass(frozen=True)
class Source:
    """Original fingerprint and local location, kept out of model history."""

    document: Document
    absolute: Path
    issue: str | None = None


def source_bytes(source: Source, root: Path, *, allow_scan_issues: bool = False) -> bytes:
    """Revalidate resolved ownership before opening; never parse a scan-refused source."""
    allowed = {"empty", "unsupported"} if allow_scan_issues else set[str]()
    if source.issue is not None and source.issue not in allowed:
        raise ValueError("source refused by scan; inspect quarantine rather than parse")
    resolved = source.absolute.resolve(strict=True)
    if not resolved.is_relative_to(root.resolve()) or not resolved.is_file():
        raise ProvenanceError("source_read_containment")
    data = resolved.read_bytes()
    if hashlib.sha256(data).hexdigest() != source.document.sha256:
        raise ProvenanceError("source_changed")
    return data


def fingerprint(path: Path) -> str:
    """Hash bytes incrementally without decoding or changing the original."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def scan(
    root: Path, include: list[str] | None = None, exclude: list[str] | None = None
) -> list[Source]:
    """Collect stable POSIX-relative identities, recording isolated source errors."""
    root = root.resolve(strict=True)
    records: list[Source] = []
    extensions = {
        ".md": "markdown",
        ".markdown": "markdown",
        ".txt": "txt",
        ".html": "html",
        ".htm": "html",
        ".pdf": "pdf",
    }
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        name = relative.as_posix()
        if (include and not any(fnmatch.fnmatch(name, p) for p in include)) or (
            exclude and any(fnmatch.fnmatch(name, p) for p in exclude)
        ):
            continue
        # Directory symlinks are not traversed by rglob; file links need containment too.
        if path.is_dir():
            continue
        issue: str | None = None
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root):
                issue = "escaping_link"
                sha = hashlib.sha256(b"").hexdigest()
            else:
                sha = fingerprint(resolved)
                if path.stat().st_size == 0:
                    issue = "empty"
        except OSError:
            sha = hashlib.sha256(b"").hexdigest()
            issue = "unreadable"
        kind = extensions.get(path.suffix.lower(), "unsupported")
        if kind == "unsupported" and issue is None:
            issue = "unsupported"
        document = Document.model_validate(
            {
                "doc_id": hashlib.sha256(name.encode("utf-8")).hexdigest()[:16],
                "path": relative,
                "sha256": sha,
                "type": kind,
            }
        )
        records.append(Source(document, path, issue))
    return records
