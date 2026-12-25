"""Explicit refusal and fatal integrity errors; no exception wrapping policy."""

from collections.abc import Mapping

from docprep.models import Stage


class RunRefusedError(Exception):
    """Run cannot start; callers supply a safe reason, not raw sensitive input."""


class ExportBlockedError(Exception):
    """Publication is blocked by incomplete per-document stages."""

    def __init__(self, missing_stages: Mapping[str, set[Stage]]) -> None:
        self.missing_stages: dict[str, set[Stage]] = {
            doc_id: set(stages) for doc_id, stages in missing_stages.items()
        }
        detail = "; ".join(
            f"{doc_id}: {', '.join(sorted(stages))}"
            for doc_id, stages in sorted(self.missing_stages.items())
        )
        super().__init__(f"export blocked; missing stages: {detail}")


class ProvenanceError(Exception):
    """Fatal provenance failure; must propagate rather than become a tool success."""
