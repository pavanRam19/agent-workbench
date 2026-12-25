"""Independent source/check set scoring; hygiene metrics do not measure retrieval quality."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, TypeAdapter


class Expected(BaseModel):
    source: str
    check: str
    problem: str
    phase: int


class Prediction(BaseModel):
    source: str
    check: str


@dataclass(frozen=True)
class Score:
    tp: int
    fp: int
    fn: int
    precision: float
    recall: float
    expected: int
    predicted: int
    diagnostics: list[str] = field(default_factory=list)
    per_problem_recall: dict[str, float] = field(default_factory=dict)


def score(
    key: Sequence[Mapping[str, object]], predictions: Sequence[Mapping[str, object]], phase: int = 1
) -> Score:
    """Unique source/check pairs: wrong source/action are FP; empty predictions never pass."""
    typed_key = TypeAdapter(list[Expected]).validate_python(key)
    typed_predictions = TypeAdapter(list[Prediction]).validate_python(predictions)
    applicable = [row for row in typed_key if row.phase == phase]
    expected = {(row.source, row.check) for row in applicable}
    families = {check.split(":")[0] + ":" + check.split(":")[1] for _, check in expected}
    later_sources = {row.source for row in typed_key if row.phase != phase} - {
        source for source, _ in expected
    }
    predicted = {
        (row.source, row.check)
        for row in typed_predictions
        if row.source not in later_sources and ":".join(row.check.split(":")[:2]) in families
    }
    tp, fp, fn = len(expected & predicted), len(predicted - expected), len(expected - predicted)
    by_problem: dict[str, float] = {}
    for problem in {row.problem for row in applicable}:
        units = {(row.source, row.check) for row in applicable if row.problem == problem}
        by_problem[problem] = len(units & predicted) / len(units)
    return Score(
        tp,
        fp,
        fn,
        tp / (tp + fp) if tp + fp else 0.0,
        tp / (tp + fn) if tp + fn else 0.0,
        len(expected),
        len(predicted),
        [] if expected else ["no_applicable_key"],
        by_problem,
    )


def score_bundle(bundle: Path, answer_key: Path) -> Score:
    """Score one already-resolved immutable generation."""
    key = TypeAdapter(list[dict[str, object]]).validate_json(answer_key.read_text(encoding="utf-8"))
    report = TypeAdapter(dict[str, object]).validate_json(
        (bundle / "report.json").read_text(encoding="utf-8")
    )
    if not isinstance(report.get("predictions"), list):
        raise ValueError("invalid_scoring_input")
    predictions = TypeAdapter(list[dict[str, object]]).validate_python(report["predictions"])
    return score(key, predictions)
