"""Validated representations; processing and provenance checks belong to consumers."""

import datetime
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

Identifier = Annotated[str, Field(min_length=1)]
SHA256 = Annotated[str, Field(pattern=r"^[0-9a-fA-F]{64}$")]
NonnegativeInt = Annotated[int, Field(ge=0)]
PositiveInt = Annotated[int, Field(gt=0)]


class BoundaryModel(BaseModel):
    """Reject unknown boundary fields and nonfinite numeric data."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Span(BoundaryModel):
    """Half-open Unicode character bounds; actual text length is checked later."""

    start: NonnegativeInt
    end: PositiveInt

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        """Reject empty or reversed intervals."""
        if self.end <= self.start:
            raise ValueError("span end must be greater than start")
        return self


class Rect(BoundaryModel):
    """Positive-area PDF rectangle in top-left-origin points on a 1-based page."""

    page: PositiveInt
    x0: float
    y0: float
    x1: float
    y1: float

    @model_validator(mode="after")
    def validate_area(self) -> Self:
        """Reject empty or reversed PDF rectangles."""
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError("rectangle must have positive width and height")
        return self


class SourceRef(BoundaryModel):
    """Original identity and extracted-text evidence, not keeper-inherited offsets."""

    path: Path
    sha256: SHA256
    doc_id: Identifier
    page: PositiveInt | None = None
    sheet: Identifier | None = None
    row: PositiveInt | None = None
    heading_path: list[str] = Field(default_factory=list)
    spans: list[Span] = Field(default_factory=list)
    rectangles: list[Rect] = Field(default_factory=list)

    @field_validator("path")
    @classmethod
    def validate_relative_path(cls, value: Path) -> Path:
        """Reject absolute paths and traversal without accessing the filesystem."""
        windows = PureWindowsPath(value)
        if (
            value.is_absolute()
            or windows.drive
            or windows.root
            or ".." in value.parts
            or ".." in windows.parts
            or value == Path()
        ):
            raise ValueError("source path must be relative without parent traversal")
        return value


class GeneratedField(BoundaryModel):
    """Generated metadata only; never a source-text or completed-enrichment claim."""

    value: str | list[str]
    generated: Literal[True] = True
    model: Identifier


class Stage(StrEnum):
    """Per-document completed stages; consumers enforce prerequisites."""

    parsed = "parsed"
    cleaned = "cleaned"
    deduped = "deduped"
    checked = "checked"
    chunked = "chunked"


class DocMeta(BoundaryModel):
    """Optional evidenced metadata, with generated fields explicitly separated."""

    title: str | None = None
    date: datetime.date | None = None
    source: str | None = None
    language: str | None = None
    keywords: list[str] = Field(default_factory=list)
    quality_score: Annotated[float, Field(ge=0, le=1)] | None = None
    summary: GeneratedField | None = None
    tags: GeneratedField | None = None
    represented_sources: list[SourceRef] = Field(default_factory=list)


class Document(BoundaryModel):
    """Document identity and state; type labels alone do not enable parsers."""

    doc_id: Identifier
    path: Path
    sha256: SHA256
    type: Literal["markdown", "txt", "html", "pdf", "docx", "csv", "json", "unsupported"]
    parser: Identifier | None = None
    stages: set[Stage] = Field(default_factory=set)
    metadata: DocMeta | None = None
    quarantine_reason: Identifier | None = None


class Chunk(BoundaryModel):
    """Source-only text and provenance; clean-slice consistency is checked later."""

    id: Identifier
    doc_id: Identifier
    index: NonnegativeInt
    text: str
    sha256: SHA256
    token_count: NonnegativeInt
    clean_span: Span
    source: SourceRef
    metadata: DocMeta | None = None


class Finding(BoundaryModel):
    """Sanitized finding evidence; producers must remove secrets before construction."""

    doc_id: Identifier
    kind: Identifier
    action: Literal["kept", "dropped", "redacted", "flagged"]
    detail: str | None = None
    evidence: dict[str, JsonValue] = Field(default_factory=dict)


class ReviewItem(BoundaryModel):
    """Unresolved decision with safe evidence and explicit candidate actions."""

    doc_id: Identifier
    kind: Identifier
    reason: Identifier
    detail: str | None = None
    evidence: dict[str, JsonValue] = Field(default_factory=dict)
    options: list[str] = Field(default_factory=list)
    action: str | None = None


class QuarantineEntry(BoundaryModel):
    """Quarantine diagnostics; a raw-copy path exists only after an opted-in copy."""

    doc_id: Identifier
    reason: Identifier
    detail: str | None = None
    evidence: dict[str, JsonValue] = Field(default_factory=dict)
    action: Literal["quarantined"] = "quarantined"
    raw_copy_path: Path | None = None


class Limits(BoundaryModel):
    """Execution budgets; zero requests/tokens intentionally permits no model usage."""

    max_steps: PositiveInt = 30
    max_requests: NonnegativeInt = 30
    max_tokens: NonnegativeInt | None = None
    max_seconds: Annotated[float, Field(gt=0)] | None = None


class RunRequest(BoundaryModel):
    """Run input and explicit permissions, without resolving filesystem containment."""

    task: Identifier
    input_dir: Path
    output_dir: Path
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    overrides: dict[str, JsonValue] = Field(default_factory=dict)
    profile: Identifier | None = None
    chunk_preset: Identifier | None = None
    limits: Limits = Field(default_factory=Limits)
    allow_hosted: bool = False
    copy_raw_quarantine: bool = False
    fallback_profiles: list[Identifier] = Field(default_factory=list)
    confirm_groq_free_tier: bool = False
    env_file: Path | None = None

    @model_validator(mode="after")
    def validate_fallbacks(self) -> Self:
        """Fallback order is meaningless without an explicit first choice."""
        if self.fallback_profiles and self.profile is None:
            raise ValueError("fallback_profiles require an explicit profile")
        return self


class Diagnostic(BoundaryModel):
    """Safe diagnostic codes/details; never raw exception or provider payloads."""

    code: Identifier
    detail: str | None = None


class ProviderAttempt(BoundaryModel):
    """One admitted underlying send, with observed usage distinct from reservation."""

    attempt: PositiveInt
    provider: Identifier
    model: str | None = None
    stage: Literal["discovery", "inference"]
    reserved_tokens: NonnegativeInt = 0
    input_tokens: NonnegativeInt | None = None
    output_tokens: NonnegativeInt | None = None
    outcome: Literal["attempted", "success", "failed"] = "attempted"
    error_code: str | None = Field(default=None, max_length=80, pattern=r"^[a-z_]+$")


class Entitlement(BoundaryModel):
    """Configured assumptions, not certification of account-wide free capacity."""

    profile: Identifier
    model: str | None = None
    free_eligible: bool | None = None
    rpm: PositiveInt | None = None
    rpd: PositiveInt | None = None
    tpm: PositiveInt | None = None
    price_in: float | None = None
    price_out: float | None = None
    quota_bucket: str | None = None
    permitted: bool = False
    free_verified: bool = False


class AcceptanceManifest(BoundaryModel):
    """Sanitized run evidence; routed mode alone is never proof of autonomous live execution."""

    schema_version: Literal[1] = 1
    run_id: Identifier
    outcome: Literal["done", "partial", "failed", "refused"]
    published: bool = False
    mode: Literal["routed", "injected"]
    allow_hosted: bool
    credentials_verified: bool = False
    request_budget: NonnegativeInt
    total_sends: NonnegativeInt
    model_invocations: NonnegativeInt
    reserved_tokens: NonnegativeInt
    actual_tokens: NonnegativeInt | None = None
    reported_usage_attempts: NonnegativeInt = 0
    unknown_usage_attempts: NonnegativeInt = 0
    attempts: list[ProviderAttempt] = Field(default_factory=list)
    entitlements: list[Entitlement] = Field(default_factory=list)
    diagnostic_codes: list[str] = Field(default_factory=list)
    trace_replayable: bool = False
    filtered_diagnostics: NonnegativeInt = 0


class RunResult(BoundaryModel):
    """Current-run outcome; unset paths never imply prior successful publication."""

    run_id: Identifier
    outcome: Literal["done", "partial", "failed", "refused"] = "failed"
    document_count: NonnegativeInt = 0
    chunk_count: NonnegativeInt = 0
    quarantine_count: NonnegativeInt = 0
    review_count: NonnegativeInt = 0
    reviews: list[ReviewItem] = Field(default_factory=list)
    output_paths: dict[str, Path] = Field(default_factory=dict)
    errors: list[Diagnostic] = Field(default_factory=list)
    published: bool = False
    publication_diagnostics: list[Diagnostic] = Field(default_factory=list)
    acceptance: AcceptanceManifest | None = None
