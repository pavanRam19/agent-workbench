"""Run-local stage/artifact ownership and duplicate-decision invalidation."""

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

from pydantic import JsonValue

from docprep.checks.pii import redact, sanitize
from docprep.chunking.provenance import make_chunk
from docprep.chunking.structure import boundaries
from docprep.cleaning.clean import clean
from docprep.cleaning.edits import MappedText
from docprep.config import ChunkPreset, Settings
from docprep.dedup.near import normalize, similarity, sketch
from docprep.enrich.basic import keywords, metadata
from docprep.errors import ProvenanceError
from docprep.models import (
    Chunk,
    Document,
    Finding,
    QuarantineEntry,
    ReviewItem,
    SourceRef,
    Span,
    Stage,
)
from docprep.parsing.base import Parsed
from docprep.parsing.html import parse_html
from docprep.parsing.pdf import parse_pdf
from docprep.parsing.text import parse_text
from docprep.scan import Source, scan, source_bytes


@dataclass
class Item:
    """Sensitive local artifacts; only sanitized summaries leave this workspace."""

    source: Source
    parsed: Parsed | None = None
    mapped: MappedText | None = None
    dedupe_text: str | None = None
    chunks: list[Chunk] = field(default_factory=list)
    chunk_policy: ChunkPreset | None = None

    @property
    def document(self) -> Document:
        return self.source.document


@dataclass
class DuplicateGroup:
    """Pairwise evidence, not a transitive authorization to drop all members."""

    id: str
    members: list[str]
    keeper: str
    exact: bool
    score: float
    inspected: bool = False
    resolved: bool = False
    retained: bool = False


class Workspace:
    """Enforce parse→clean→dedupe→check→chunk and current-publication completion."""

    def __init__(
        self,
        input_dir: Path,
        settings: Settings,
        secrets: tuple[str, ...] = (),
        include: list[str] | None = None,
        exclude: list[str] | None = None,
    ) -> None:
        self.input_dir = input_dir.resolve()
        self.settings = settings
        self.secrets = secrets
        self.include, self.exclude = include, exclude
        self.items: dict[str, Item] = {}
        self.findings: list[Finding] = []
        self.reviews: list[ReviewItem] = []
        self.quarantine: list[QuarantineEntry] = []
        self.groups: dict[str, DuplicateGroup] = {}
        self.owners: dict[str, str] = {}
        self.scanned = False
        self.version = 0
        self.published_version: int | None = None
        self.bundle: Path | None = None

    def active(self) -> list[Item]:
        return [item for item in self.items.values() if item.document.quarantine_reason is None]

    def selected(self, ids: list[str] | None = None) -> list[Item]:
        if ids is not None:
            if not ids:
                raise ValueError("doc_ids is empty; omit it to select every active document")
            if len(ids) != len(set(ids)) or any(key not in self.items for key in ids):
                raise ValueError("unknown or repeated document ID; use scan or status")
            return [self.items[key] for key in ids]
        return self.active()

    def touch(self) -> None:
        self.version += 1

    def _require(self, item: Item, stage: Stage) -> None:
        if stage not in item.document.stages:
            raise ValueError(f"missing {stage.value}; run that stage first")

    def _invalidate(self, doc_id: str) -> None:
        """Conservatively reopen collection decisions: ownership may span several groups."""
        affected = set(self.items)
        self.groups.clear()
        self.owners = {key: key for key in self.items}
        for key in affected:
            item = self.items[key]
            if item.document.quarantine_reason == "duplicate":
                item.document.quarantine_reason = None
                self.quarantine = [q for q in self.quarantine if q.doc_id != key]
            item.document.stages.discard(Stage.deduped)
            item.document.stages.discard(Stage.chunked)
            item.document.metadata = None
            item.chunks = []
        self.findings = [
            f for f in self.findings if not (f.doc_id in affected and f.kind == "duplicate")
        ]
        self.reviews = [r for r in self.reviews if r.doc_id not in affected]
        # A new extraction changes the collection-wide duplicate search.
        for item in self.active():
            item.document.stages.discard(Stage.deduped)
            item.document.stages.discard(Stage.chunked)
            item.chunks = []
        self.touch()

    def scan(self) -> dict[str, object]:
        if not self.scanned:
            self.items = {
                source.document.doc_id: Item(source)
                for source in scan(self.input_dir, self.include, self.exclude)
            }
            self.scanned = True
            self.owners = {key: key for key in self.items}
            for item in self.items.values():
                if item.source.issue:
                    self.quarantine_document(item.document.doc_id, item.source.issue)
            self.touch()
        return self.status()

    def status(self) -> dict[str, object]:
        """Counts, undecided evidence and one recommended step; never names or text."""
        undecided = [g for g in self.groups.values() if not g.resolved]
        counts: dict[str, int] = {}
        for stages in self.missing().values():
            for stage in stages:
                counts[stage] = counts.get(stage, 0) + 1
        return {
            "scanned": self.scanned,
            "documents": len(self.items),
            "active": len(self.active()),
            "quarantine": len(self.quarantine),
            "reviews": len(self.reviews),
            "documents_missing_stage": counts,
            "parser_flags": [
                {
                    "doc_id": item.document.doc_id,
                    "type": item.document.type,
                    "quality": round(item.parsed.quality, 3),
                    "observations": item.parsed.observations,
                }
                for item in self.active()
                if item.parsed
                and item.parsed.observations
                and Stage.cleaned not in item.document.stages
            ][:20],
            "groups": [
                {
                    "id": g.id,
                    "members": g.members,
                    "keeper": g.keeper,
                    "exact": g.exact,
                    "similarity": g.score,
                    "inspected": g.inspected,
                    "resolved": g.resolved,
                }
                for g in undecided[:20]
            ],
            "next": self.next_step(),
        }

    def listing(self, offset: int = 0, size: int = 40) -> dict[str, object]:
        """Page through every document ID with its remaining stages or quarantine reason."""
        items = list(self.items.values())
        return {
            "listing": [
                {
                    "doc_id": item.document.doc_id,
                    "type": item.document.type,
                    "missing": sorted(s.value for s in set(Stage) - item.document.stages),
                    "quarantine": item.document.quarantine_reason,
                }
                for item in items[offset : offset + size]
            ],
            "next_offset": offset + size if offset + size < len(items) else None,
        }

    def next_step(self) -> str:
        """Recommend one action from recorded evidence; the agent still chooses."""
        if not self.scanned:
            return "Call scan."
        active = self.active()

        def lacking(stage: Stage) -> bool:
            return any(stage not in item.document.stages for item in active)

        if lacking(Stage.parsed):
            return "Call parse without doc_ids to extract every active document."
        weak = [
            item.document.doc_id
            for item in active
            if item.document.type == "pdf"
            and item.parsed
            and len(item.parsed.comparisons) < 2
            and "needs_ocr" not in item.parsed.observations
            and item.parsed.quality_issues(self.settings.thresholds)
        ]
        if weak:
            return (
                "Low extraction quality. Call parse with parser=pdfium and doc_ids="
                + ", ".join(weak[:20])
                + " to compare the other PDF parser."
            )
        if lacking(Stage.cleaned):
            return "Call clean."
        if lacking(Stage.deduped):
            return "Call find_duplicates."
        for group in self.groups.values():
            if (
                not group.resolved
                and group.score >= self.settings.thresholds.near_dup_auto
                and all(not self.items[key].document.quarantine_reason for key in group.members)
            ):
                action = "resolve_duplicate" if group.inspected else "inspect"
                keeper = f" and keeper={group.keeper}" if group.inspected else ""
                return f"Near-duplicate undecided. Call {action} with group_id={group.id}{keeper}."
        if lacking(Stage.checked):
            return "Call check."
        if lacking(Stage.chunked):
            return "Call chunk."
        if self.published_version != self.version:
            return "Call export."
        return "Call finish."

    def missing(self) -> dict[str, list[str]]:
        if not self.scanned:
            return {"collection": ["scan"]}
        return {
            item.document.doc_id: sorted(s.value for s in set(Stage) - item.document.stages)
            for item in self.active()
            if set(Stage) - item.document.stages
        }

    def parse(self, ids: list[str] | None = None, parser: str = "pdfplumber") -> dict[str, object]:
        if not self.scanned:
            raise ValueError("scan first")
        if parser not in ("pdfplumber", "pdfium"):
            raise ValueError("parser options: pdfplumber, pdfium")
        for item in self.selected(ids):
            # Resolve and read once before any parser can follow paths; PDF libraries
            # receive immutable bytes, not an alias they can reopen later.
            data = source_bytes(item.source, self.input_dir)
            previous = item.parsed
            self._invalidate(item.document.doc_id)
            try:
                if item.document.type == "pdf":
                    parsed = parse_pdf(
                        data,
                        parser,
                        self.settings.thresholds.scanned_chars_per_page,
                    )
                elif item.document.type == "html":
                    parsed = parse_html(data)
                else:
                    parsed = parse_text(data, markdown=item.document.type == "markdown")
            except (OSError, UnicodeError, ValueError):
                item.document.quarantine_reason = "parse_failed"
                self.quarantine = [q for q in self.quarantine if q.doc_id != item.document.doc_id]
                self.quarantine.append(
                    QuarantineEntry(doc_id=item.document.doc_id, reason="parse_failed")
                )
                continue
            evidence = {
                "parser": parsed.parser,
                "quality": parsed.quality,
                "replacement_ratio": parsed.replacement_ratio,
                "alpha_word_ratio": parsed.alpha_word_ratio,
            }
            comparisons = [*previous.comparisons, evidence] if previous else [evidence]
            parsed = replace(
                parsed,
                observations=sorted(
                    set(parsed.observations + parsed.quality_issues(self.settings.thresholds))
                ),
                comparisons=comparisons,
            )
            item.parsed = parsed
            if item.source.issue is None:
                item.document.quarantine_reason = None
                self.quarantine = [q for q in self.quarantine if q.doc_id != item.document.doc_id]
            item.mapped, item.dedupe_text = None, None
            item.chunks = []
            item.document.parser = parsed.parser
            item.document.stages = {Stage.parsed}
            item.document.metadata = None
            self.findings = [f for f in self.findings if f.doc_id != item.document.doc_id]
            for observation in parsed.observations:
                if observation != "needs_ocr":
                    self.finding(item.document.doc_id, observation, "kept")
            if item.document.type == "pdf" and parser == "pdfium":
                self.finding(item.document.doc_id, "parser_choice", "kept")
                finding = self.findings[-1]
                finding.evidence = {
                    "compared": previous is not None,
                    "selected_better": previous is not None and parsed.quality > previous.quality,
                    "candidates": cast(JsonValue, parsed.comparisons),
                }
        return self.status()

    def clean(self, ids: list[str] | None = None) -> dict[str, object]:
        selected = self.selected(ids)
        for item in selected:
            self._require(item, Stage.parsed)
        for item in selected:
            if Stage.cleaned in item.document.stages:
                continue
            assert item.parsed is not None
            item.mapped = clean(item.parsed)
            item.dedupe_text = item.mapped.text
            item.document.stages.add(Stage.cleaned)
            if any(block.boilerplate for block in item.parsed.blocks):
                self.finding(item.document.doc_id, "boilerplate", "kept")
            self.touch()
        return self.status()

    def finding(self, doc_id: str, kind: str, action: str) -> None:
        finding = Finding.model_validate({"doc_id": doc_id, "kind": kind, "action": action})
        if finding not in self.findings:
            self.findings.append(finding)

    def _keeper(self, members: list[str]) -> str:
        def rank(key: str) -> tuple[int, int, str]:
            item = self.items[key]
            meta = metadata(item.dedupe_text or "", item.document.path.as_posix(), self.secrets)
            return (
                -(meta.date.toordinal() if meta.date else 0),
                -len(item.dedupe_text or ""),
                item.document.path.as_posix(),
            )

        return min(members, key=rank)

    def find_duplicates(self) -> dict[str, object]:
        active = self.active()
        for item in active:
            self._require(item, Stage.cleaned)
        for item in active:
            # Compute the mandated sketches, then use exact shingle evidence for final decisions.
            sketch(item.dedupe_text or "")
        for index, left in enumerate(active):
            for right in active[index + 1 :]:
                if left.document.quarantine_reason or right.document.quarantine_reason:
                    continue
                a, b = left.dedupe_text or "", right.dedupe_text or ""
                exact = bool(a.strip() and normalize(a) == normalize(b))
                score = 1.0 if exact else similarity(a, b)
                if score < self.settings.thresholds.near_dup_review:
                    continue
                members = sorted([left.document.doc_id, right.document.doc_id])
                group_id = "dup-" + "-".join(members)
                if group_id in self.groups:
                    continue
                group = DuplicateGroup(group_id, members, self._keeper(members), exact, score)
                self.groups[group_id] = group
                if exact:
                    self.resolve_duplicate(group_id, group.keeper)
                else:
                    kind = (
                        "near_duplicate_borderline"
                        if score < self.settings.thresholds.near_dup_auto
                        else "near_duplicate"
                    )
                    for key in members:
                        if key != group.keeper:
                            self.reviews.append(
                                ReviewItem(
                                    doc_id=key,
                                    kind=kind,
                                    reason="inspect_direct_keeper_similarity",
                                    options=["inspect", "retain", "drop"],
                                )
                            )
        for item in self.active():
            item.document.stages.add(Stage.deduped)
        self.touch()
        return self.status()

    def inspect(self, doc_id: str | None = None, group_id: str | None = None) -> dict[str, object]:
        """Mark near evidence inspected and expose only bounded sanitized previews."""
        if group_id:
            if group_id not in self.groups:
                raise ValueError("unknown group ID; use find_duplicates")
            group = self.groups[group_id]
            group.inspected = True
            ids = sorted(set(group.members) | {self.owners[key] for key in group.members})
        elif doc_id:
            ids = [doc_id]
        else:
            raise ValueError("provide doc_id or group_id")
        return {
            "documents": [
                {
                    "doc_id": item.document.doc_id,
                    "preview": sanitize(
                        (
                            item.mapped.text
                            if item.mapped
                            else item.parsed.text
                            if item.parsed
                            else ""
                        ),
                        self.secrets,
                    )[:400],
                    "quality": item.parsed.quality if item.parsed else None,
                    "observations": item.parsed.observations if item.parsed else [],
                }
                for item in self.selected(ids)
            ]
        }

    def resolve_duplicate(
        self, group_id: str, keeper: str, retain: bool = False
    ) -> dict[str, object]:
        if group_id not in self.groups:
            raise ValueError("unknown group ID; use find_duplicates")
        group = self.groups[group_id]
        requested_keeper = keeper
        if keeper not in group.members:
            raise ValueError("keeper must be a group member")
        keeper = self.owners[keeper]
        if self.items[keeper].document.quarantine_reason:
            raise ValueError("keeper must represent an active group member")
        if group.resolved:
            if group.keeper != keeper or group.retained != retain:
                raise ValueError("resolved decision differs; reparse to invalidate it")
            return self.status()
        if not group.exact and not group.inspected:
            raise ValueError("inspect group before resolving near duplicates")
        if not retain:
            members_owners = {self.owners[key] for key in group.members}
            originals = {key for key, owner in self.owners.items() if owner in members_owners}
            keeper_text = self.items[keeper].dedupe_text or ""
            ambiguous: set[str] = set()
            for key in originals - {keeper}:
                text = self.items[key].dedupe_text or ""
                equivalent = bool(text.strip() and normalize(text) == normalize(keeper_text))
                if (
                    not equivalent
                    and similarity(text, keeper_text) < self.settings.thresholds.near_dup_auto
                ):
                    if key in group.members and keeper == requested_keeper:
                        raise ValueError(
                            "direct keeper similarity below near threshold; retain for review"
                        )
                    ambiguous.add(key)
            self.reviews = [r for r in self.reviews if r.doc_id not in originals]
            for key in originals:
                if key == keeper:
                    continue
                if key in ambiguous:
                    self.owners[key] = key
                    item = self.items[key]
                    item.document.quarantine_reason = None
                    self.quarantine = [q for q in self.quarantine if q.doc_id != key]
                    self.findings = [
                        f for f in self.findings if not (f.doc_id == key and f.kind == "duplicate")
                    ]
                    self.reviews.append(
                        ReviewItem(
                            doc_id=key,
                            kind="near_duplicate_borderline",
                            reason="inherited_source_not_equivalent_to_final_keeper",
                            options=["retain", "inspect"],
                        )
                    )
                else:
                    self.owners[key] = keeper
                    self.quarantine_document(key, "duplicate", _duplicate_authorized=True)
                    self.finding(key, "duplicate", "dropped")
            # A changed owner invalidates old inspection of that representative.
            for other in self.groups.values():
                if other.id != group_id and not other.exact:
                    other.inspected = False
            for item in self.active():
                item.chunks = []
                item.document.stages.discard(Stage.chunked)
                item.document.metadata = None
        group.keeper, group.resolved, group.retained = keeper, True, retain
        self.touch()
        return self.status()

    def validate_duplicates(self) -> None:
        """Every represented original must directly match its current active keeper."""
        if set(self.owners) != set(self.items):
            raise ProvenanceError("duplicate_identity_set")
        for key, owner in self.owners.items():
            if owner == key:
                if self.items[key].document.quarantine_reason == "duplicate":
                    raise ProvenanceError("unowned_duplicate")
                continue
            if owner not in self.items or self.items[owner].document.quarantine_reason:
                raise ProvenanceError("inactive_duplicate_keeper")
            a, b = self.items[key].dedupe_text or "", self.items[owner].dedupe_text or ""
            if not (a.strip() and normalize(a) == normalize(b)) and (
                similarity(a, b) < self.settings.thresholds.near_dup_auto
            ):
                raise ProvenanceError("inherited_duplicate_similarity")

    def review(self, doc_id: str, kind: str = "quality") -> dict[str, object]:
        """Retain an evidenced unresolved source rather than inventing a dropped finding."""
        item = self.selected([doc_id])[0]
        self._require(item, Stage.parsed)
        if (
            kind != "quality"
            or not item.parsed
            or not item.parsed.quality_issues(self.settings.thresholds)
        ):
            raise ValueError("review requires parser quality evidence")
        entry = ReviewItem(
            doc_id=doc_id,
            kind="quality",
            reason="parser_quality_requires_review",
            options=["retain", "reparse", "quarantine"],
        )
        if entry not in self.reviews:
            self.reviews.append(entry)
            self.touch()
        return self.status()

    def check(
        self, ids: list[str] | None = None, quarantine_quality: bool = True
    ) -> dict[str, object]:
        selected = self.selected(ids)
        for item in selected:
            self._require(item, Stage.cleaned)
            self._require(item, Stage.deduped)
        for item in selected:
            if Stage.checked in item.document.stages:
                continue
            assert item.mapped is not None and item.parsed is not None
            item.mapped, edits = redact(item.mapped, self.secrets)
            for edit in edits:
                self.finding(
                    item.document.doc_id,
                    edit.reason,
                    "flagged" if edit.reason == "secret" else "redacted",
                )
            item.document.stages.add(Stage.checked)
            if "needs_ocr" in item.parsed.observations:
                self.quarantine_document(item.document.doc_id, "needs_ocr")
            elif not item.mapped.text.strip():
                self.quarantine_document(item.document.doc_id, "empty")
            elif (
                quarantine_quality
                and len(item.mapped.text.strip()) < self.settings.thresholds.min_chars
            ):
                self.quarantine_document(item.document.doc_id, "too_short")
            self.touch()
        return self.status()

    def quarantine_document(
        self, doc_id: str, reason: str, *, _duplicate_authorized: bool = False
    ) -> dict[str, object]:
        item = self.selected([doc_id])[0]
        allowed = {
            "empty",
            "unreadable",
            "unsupported",
            "escaping_link",
            "parse_failed",
            "needs_ocr",
            "too_short",
            "duplicate",
            "extraction_quality",
        }
        if reason not in allowed:
            raise ValueError("invalid quarantine reason")
        if reason == "duplicate" and not _duplicate_authorized:
            raise ValueError("use inspected resolve_duplicate, not direct quarantine")
        if reason in {"empty", "unreadable", "unsupported", "escaping_link"} and (
            item.source.issue != reason
            and not (reason == "empty" and item.mapped is not None and not item.mapped.text.strip())
        ):
            raise ValueError("source quarantine requires scan evidence")
        if reason == "parse_failed":
            raise ValueError("parser failures are recorded only by parse")
        if reason == "extraction_quality" and not (
            item.parsed and item.parsed.quality_issues(self.settings.thresholds)
        ):
            raise ValueError("extraction quality requires parser evidence")
        if reason == "duplicate" and not any(doc_id in g.members for g in self.groups.values()):
            raise ValueError("use resolve_duplicate for duplicate decisions")
        if reason == "needs_ocr" and not (item.parsed and "needs_ocr" in item.parsed.observations):
            raise ValueError("needs_ocr requires parser evidence")
        if reason == "too_short" and not (
            item.mapped and len(item.mapped.text.strip()) < self.settings.thresholds.min_chars
        ):
            raise ValueError("too_short requires clean length evidence")
        if reason != "duplicate" and any(
            g.resolved and g.keeper == doc_id for g in self.groups.values()
        ):
            self._invalidate(doc_id)
        item.document.quarantine_reason = reason
        item.chunks = []
        self.quarantine = [q for q in self.quarantine if q.doc_id != doc_id]
        self.quarantine.append(QuarantineEntry(doc_id=doc_id, reason=reason))
        self.touch()
        return self.status() if self.scanned else {}

    def enrich(self) -> dict[str, object]:
        texts: dict[str, str] = {}
        for item in self.active():
            self._require(item, Stage.checked)
            assert item.mapped
            item.document.metadata = metadata(
                item.mapped.text, item.document.path.as_posix(), self.secrets
            )
            represented = [
                key
                for key, owner in self.owners.items()
                if owner == item.document.doc_id and key != owner
            ]
            item.document.metadata.represented_sources = [
                SourceRef(
                    path=self.items[key].document.path,
                    sha256=self.items[key].document.sha256,
                    doc_id=key,
                )
                for key in sorted(set(represented))
            ]
            texts[item.document.doc_id] = item.mapped.text
        for key, words in keywords(texts).items():
            meta = self.items[key].document.metadata
            assert meta
            meta.keywords = words
        self.touch()
        return self.status()

    def chunk(self, ids: list[str] | None = None, preset: str | None = None) -> dict[str, object]:
        if preset is not None and preset not in self.settings.chunk_presets:
            raise ValueError("unknown preset; options: " + ", ".join(self.settings.chunk_presets))
        # Explicit request/config chunk policy is pinned and wins over agent suggestions.
        policy = (
            self.settings.chunking
            if self.settings.chunking_pinned or preset is None
            else self.settings.chunk_presets[preset]
        )
        selected = self.selected(ids)
        for item in selected:
            for stage in (Stage.parsed, Stage.cleaned, Stage.deduped, Stage.checked):
                self._require(item, stage)
        self.enrich()
        for item in selected:
            assert item.mapped and item.parsed
            item.chunk_policy = policy.model_copy()
            structural: list[Span] = []
            for block in item.parsed.blocks:
                indices = [
                    i
                    for i, (s, e) in enumerate(item.mapped.mapping)
                    if s < block.span.end and e > block.span.start
                ]
                if indices:
                    structural.append(Span(start=indices[0], end=indices[-1] + 1))
            item.chunks = [
                make_chunk(item, span, index)
                for index, span in enumerate(boundaries(item.mapped.text, policy, structural))
            ]
            item.document.stages.add(Stage.chunked)
        self.touch()
        return self.status()
