"""Explicit settings loading and opt-in credential lookup, without provider I/O."""

import os
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal, Self, cast
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values
from pydantic import Field, JsonValue, SecretStr, TypeAdapter, ValidationError, model_validator

from docprep.models import BoundaryModel, Identifier, Limits, NonnegativeInt, PositiveInt


class ConfigurationError(RuntimeError):
    """Actionable configuration failure with field names/codes but no input values."""


class Profile(BoundaryModel):
    """Provider configuration and assumed quotas, never credential values."""

    name: Identifier
    base_url: Annotated[str, Field(pattern=r"^https?://\S+$")]
    model: Identifier | None = None
    api_key_env: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")] | None = None
    rpm: PositiveInt | None = None
    rpd: PositiveInt | None = None
    tpm: PositiveInt | None = None
    parallel_tool_calls: bool = True
    price_in: Annotated[float, Field(ge=0)] | None = None
    price_out: Annotated[float, Field(ge=0)] | None = None
    hosted: bool = True
    free_eligible: bool | None = None
    quota_bucket: Identifier | None = None
    free_models: list[Identifier] = Field(default_factory=list)
    max_output_tokens: PositiveInt = 4096
    timeout: Annotated[float, Field(gt=0, le=300)] = 20
    max_quota_wait: Annotated[float, Field(ge=0, le=300)] = 20
    reasoning_effort: Literal["low", "medium", "high"] | None = None


class Thresholds(BoundaryModel):
    """Inherited quality and duplicate thresholds, not measured corpus guarantees."""

    min_chars: NonnegativeInt = 200
    near_dup_review: Annotated[float, Field(ge=0, le=1)] = 0.80
    near_dup_auto: Annotated[float, Field(ge=0, le=1)] = 0.90
    scanned_chars_per_page: NonnegativeInt = 50
    replacement_ratio: Annotated[float, Field(ge=0, le=1)] = 0.01
    alpha_word_ratio: Annotated[float, Field(ge=0, le=1)] = 0.5

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        """Keep the review threshold strictly below automatic resolution."""
        if self.near_dup_review >= self.near_dup_auto:
            raise ValueError("near_dup_review must be smaller than near_dup_auto")
        return self


class ChunkPreset(BoundaryModel):
    """Token target and overlap; selection does not implement chunking."""

    target_tokens: PositiveInt = 500
    overlap_tokens: NonnegativeInt = 50

    @model_validator(mode="after")
    def validate_overlap(self) -> Self:
        """Require forward progress under the configured overlap."""
        if self.overlap_tokens >= self.target_tokens:
            raise ValueError("overlap_tokens must be smaller than target_tokens")
        return self


class LoggingSettings(BoundaryModel):
    """Rotation policy only; construction creates or changes no logging handlers."""

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    max_bytes: PositiveInt = 2 * 1024**2
    backup_count: NonnegativeInt = 2


class Settings(BoundaryModel):
    """Validated configuration; selected routes need models, drafts may remain unset."""

    profiles: dict[str, Profile] = Field(default_factory=dict)
    default_profile: Identifier | None = None
    worker_profile: Identifier | None = None
    routes: list[Identifier] = Field(default_factory=list)
    allow_hosted: bool = False
    copy_raw_quarantine: bool = False
    limits: Limits = Field(default_factory=Limits)
    thresholds: Thresholds = Field(default_factory=Thresholds)
    chunk_presets: dict[str, ChunkPreset] = Field(
        default_factory=lambda: {
            "small": ChunkPreset(target_tokens=250, overlap_tokens=25),
            "standard": ChunkPreset(),
            "large": ChunkPreset(target_tokens=800, overlap_tokens=80),
        }
    )
    chunk_preset: Identifier = "standard"
    chunking: ChunkPreset = Field(default_factory=ChunkPreset)
    chunking_pinned: bool = False
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    languages: list[str] = Field(default_factory=lambda: ["en"])
    topic_list: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_selections(self) -> Self:
        """Reject unknown/incomplete selections while permitting unselected drafts."""
        if "chunking_pinned" not in self.model_fields_set:
            self.chunking_pinned = "chunking" in self.model_fields_set
        for key, profile in self.profiles.items():
            if key != profile.name:
                raise ConfigurationError("profiles: keys must match profile names")
        selections = [
            ("default_profile", self.default_profile),
            ("worker_profile", self.worker_profile),
            *(("routes", name) for name in self.routes),
        ]
        for field, name in selections:
            if name is None:
                continue
            if name not in self.profiles:
                raise ConfigurationError(f"{field}: unknown profile; configure it in profiles")
            if self.profiles[name].model is None:
                raise ConfigurationError(f"{field}: selected profile requires an explicit model")
        if self.chunk_preset not in self.chunk_presets:
            raise ConfigurationError("chunk_preset: unknown preset; configure it in chunk_presets")
        if "chunking" not in self.model_fields_set:
            self.chunking = self.chunk_presets[self.chunk_preset].model_copy()
        return self


def _yaml_mapping(text: str) -> dict[str, JsonValue]:
    try:
        value = cast(object, yaml.safe_load(text))
    except yaml.YAMLError:
        raise ConfigurationError("invalid YAML; correct the configuration syntax") from None
    if not isinstance(value, dict):
        raise ConfigurationError("configuration YAML must contain a mapping")
    # Validate recursive JSON compatibility before data enters the settings contract.
    try:
        return TypeAdapter(dict[str, JsonValue]).validate_python(value)
    except ValidationError:
        raise ConfigurationError(
            "configuration must use string keys and JSON-compatible values"
        ) from None


def _merge(
    base: Mapping[str, JsonValue], overrides: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    merged = dict(base)
    for key, value in overrides.items():
        previous = merged.get(key)
        if isinstance(previous, dict) and isinstance(value, dict):
            merged[key] = _merge(previous, value)
        else:
            merged[key] = value
    return merged


def load_settings(
    yaml_path: Path | None = None, *, overrides: Mapping[str, JsonValue] | None = None
) -> Settings:
    """Load shipped defaults, explicit YAML, then deep request overrides; never search."""

    data = _yaml_mapping(files("docprep").joinpath("defaults.yaml").read_text(encoding="utf-8"))
    if yaml_path is not None:
        try:
            text = yaml_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise ConfigurationError(
                "cannot read selected YAML; check path and UTF-8 encoding"
            ) from None
        data = _merge(data, _yaml_mapping(text))
    data = _merge(data, overrides or {})
    if "chunking_pinned" not in data:
        data["chunking_pinned"] = "chunking" in data or "chunk_preset" in (overrides or {})
    try:
        # Resolve partial chunk policies before validation to use the selected preset's overlap.
        presets = TypeAdapter(dict[str, ChunkPreset]).validate_python(
            data.get("chunk_presets", Settings().chunk_presets)
        )
        selected = data.get("chunk_preset", "standard")
        if isinstance(selected, str) and selected in presets:
            explicit = data.get("chunking", {})
            if isinstance(explicit, dict):
                data["chunking"] = _merge(presets[selected].model_dump(mode="json"), explicit)
        return Settings.model_validate(data)
    except ValidationError as error:
        fields = ", ".join(
            ".".join(str(part) for part in item["loc"]) or "settings"
            for item in error.errors(include_input=False, include_context=False)
        )
        raise ConfigurationError(
            f"invalid configuration fields: {fields}; check types and ranges"
        ) from None


def confirm_groq_free_tier(settings: Settings) -> None:
    """Record the user's own attestation; Groq offers no enforceable zero-price ceiling."""
    for name in settings.routes or [settings.default_profile]:
        profile = settings.profiles.get(name or "")
        if (
            profile
            and profile.free_eligible is None
            and urlsplit(profile.base_url).hostname == "api.groq.com"
        ):
            profile.free_eligible = True


def read_config(path: Path) -> dict[str, JsonValue]:
    """Read only explicit YAML intent; final validation follows the per-run deep merge."""
    try:
        return _yaml_mapping(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        raise ConfigurationError(
            "cannot read selected YAML; check path and UTF-8 encoding"
        ) from None


def lookup_credential(profile: Profile, *, dotenv_path: Path | None = None) -> SecretStr:
    """Lookup a key only on request: environment first, then explicitly named local dotenv."""

    if profile.api_key_env is None:
        raise ConfigurationError("profile has no credential environment variable")
    value = os.getenv(profile.api_key_env)
    if not value and dotenv_path is not None:
        try:
            with dotenv_path.open(encoding="utf-8") as stream:
                local = dotenv_values(stream=stream, interpolate=False)
        except (OSError, UnicodeError):
            raise ConfigurationError(
                "cannot read selected dotenv; check path and UTF-8 encoding"
            ) from None
        value = local.get(profile.api_key_env)
    if not value:
        raise ConfigurationError("missing credential; set the profile environment variable")
    return SecretStr(value)
