"""Code-made bundle reports and scorer-compatible source/action observations."""

from typing import TYPE_CHECKING, cast

from pydantic import JsonValue

if TYPE_CHECKING:
    from docprep.workspace import Workspace


def report(workspace: "Workspace", run_id: str) -> dict[str, JsonValue]:
    """Counts reflect retained documents, not duplicate original attribution."""
    predictions: list[JsonValue] = []
    for finding in workspace.findings:
        predictions.append(
            {
                "source": workspace.items[finding.doc_id].document.path.as_posix(),
                "check": f"finding:{finding.kind}:{finding.action}",
            }
        )
    for review in workspace.reviews:
        predictions.append(
            {
                "source": workspace.items[review.doc_id].document.path.as_posix(),
                "check": f"review:{review.kind}",
            }
        )
    for entry in workspace.quarantine:
        predictions.append(
            {
                "source": workspace.items[entry.doc_id].document.path.as_posix(),
                "check": f"quarantine:{entry.reason}",
            }
        )
    return {
        "schema_version": 1,
        "run_id": run_id,
        "outcome": "done",
        "counts": {
            "documents": len(workspace.items),
            "retained": len(workspace.active()),
            "chunks": sum(len(item.chunks) for item in workspace.active()),
            "quarantine": len(workspace.quarantine),
            "reviews": len(workspace.reviews),
        },
        "zero_chunk_reason": ("no_matches" if not workspace.items else "all_quarantined")
        if not workspace.active()
        else None,
        "predictions": predictions,
        "missing": cast(JsonValue, workspace.missing()),
    }
