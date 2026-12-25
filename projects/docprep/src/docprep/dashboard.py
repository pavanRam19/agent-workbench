"""Queue-driven UI bridge; worker threads never touch Streamlit session state."""

import hashlib
import json
import queue
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from docprep.agent.progress import Progress
from docprep.agent.trace import SavedTrace
from docprep.api import run_hygiene
from docprep.llm import ChatClient
from docprep.models import Chunk, RunRequest, RunResult
from docprep.output.writer import contained, read_bundle


def generations(output: Path) -> list[str]:
    """Only current or diagnostics-proven committed generations, never orphan directories."""
    current = read_bundle(output)
    names = {current.name}
    for path in (output / "runs").glob("*.json"):
        try:
            value = SavedTrace.model_validate_json(
                contained(output, "runs/" + path.name).read_text(encoding="utf-8")
            )
            result = value.result
            name = result.output_paths["bundle"].name
            if result.published:
                read_generation(output, name)
                names.add(name)
        except (ValueError, KeyError, TypeError, OSError):
            continue
    return sorted(names)


def read_generation(output: Path, name: str | None = None) -> Path:
    """Validate one selected immutable bundle identity and containment."""
    if name is None:
        return read_bundle(output)
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name):
        raise ValueError("invalid_generation")
    path = contained(output, "exports/" + name).resolve(strict=True)
    exports = contained(output, "exports").resolve(strict=True)
    if not path.is_relative_to(exports):
        raise ValueError("invalid_generation")
    manifest = cast(
        dict[str, object], json.loads(contained(path, "manifest.json").read_text(encoding="utf-8"))
    )
    if manifest.get("run_id") != name:
        raise ValueError("generation_identity_mismatch")
    return path


def cleaned_context(bundle: Path, chunk: Chunk) -> str:
    """Read only an ID-named cleaned artifact inside the selected generation."""
    if not re.fullmatch(r"[0-9a-f]{16}", chunk.doc_id):
        raise ValueError("invalid_chunk_identity")
    path = contained(bundle, "cleaned/" + chunk.doc_id + ".txt")
    text = path.read_text(encoding="utf-8")
    if text[chunk.clean_span.start : chunk.clean_span.end] != chunk.text or (
        hashlib.sha256(chunk.text.encode("utf-8")).hexdigest() != chunk.sha256
    ):
        raise ValueError("invalid_saved_chunk")
    return text


def load_chunks(bundle: Path) -> list[Chunk]:
    """Typed saved chunks; search never truncates the generation before filtering."""
    chunks = [
        Chunk.model_validate_json(line)
        for line in contained(bundle, "chunks.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    for chunk in chunks:
        cleaned_context(bundle, chunk)
    return chunks


def search_chunks(
    chunks: list[Chunk], query: str, page: int = 0, size: int = 25
) -> tuple[list[Chunk], int]:
    """Filter all records first, then paginate with explicit total count."""
    if page < 0 or not 1 <= size <= 100:
        raise ValueError("invalid_page")
    matches = [chunk for chunk in chunks if query.casefold() in chunk.text.casefold()]
    return matches[page * size : (page + 1) * size], len(matches)


@dataclass(frozen=True)
class UIEvent:
    kind: Literal["progress", "result"]
    value: Progress | RunResult


def start_run(
    request: RunRequest, *, client: ChatClient | None = None
) -> tuple[queue.Queue[UIEvent], threading.Thread]:
    """Start one bounded worker; UI thread drains events and owns all display updates."""
    events: queue.Queue[UIEvent] = queue.Queue()

    def worker() -> None:
        result = run_hygiene(
            request,
            client=client,
            on_progress=lambda event: events.put(UIEvent("progress", event)),
        )
        events.put(UIEvent("result", result))

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return events, thread
