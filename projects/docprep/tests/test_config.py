"""Configuration tests never create clients, handlers, or real credentials."""

import logging
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import JsonValue, ValidationError

from docprep.config import (
    ChunkPreset,
    ConfigurationError,
    LoggingSettings,
    Settings,
    Thresholds,
    load_settings,
    lookup_credential,
)


def test_threshold_and_preset_validation() -> None:
    thresholds = Thresholds()
    assert thresholds.model_dump() == {
        "min_chars": 200,
        "near_dup_review": 0.80,
        "near_dup_auto": 0.90,
        "scanned_chars_per_page": 50,
        "replacement_ratio": 0.01,
        "alpha_word_ratio": 0.5,
    }
    settings = load_settings()
    assert [
        (preset.target_tokens, preset.overlap_tokens) for preset in settings.chunk_presets.values()
    ] == [(250, 25), (500, 50), (800, 80)]
    for data in (
        {"near_dup_review": 0.95},
        {"replacement_ratio": 1.1},
        {"min_chars": -1},
    ):
        with pytest.raises(ValidationError):
            Thresholds.model_validate(data)
    for overlap in (-1, 500, 501):
        with pytest.raises(ValidationError):
            ChunkPreset(target_tokens=500, overlap_tokens=overlap)


def test_deep_overrides_and_invalid_configuration(tmp_path: Path) -> None:
    yaml_path = tmp_path / "settings.yaml"
    yaml_path.write_text(
        "thresholds:\n  min_chars: 300\nprofiles:\n  groq_free:\n    rpm: 7\n",
        encoding="utf-8",
    )
    settings = load_settings(yaml_path, overrides={"thresholds": {"near_dup_review": 0.85}})
    assert settings.thresholds.min_chars == 300
    assert settings.thresholds.near_dup_review == 0.85
    assert settings.thresholds.near_dup_auto == 0.90
    assert settings.profiles["groq_free"].rpm == 7
    assert settings.profiles["groq_free"].model == "openai/gpt-oss-120b"
    invalid: list[tuple[dict[str, JsonValue], str]] = [
        ({"default_profile": "missing"}, "default_profile"),
        ({"routes": ["missing"]}, "routes"),
        ({"chunk_preset": "missing"}, "chunk_preset"),
        ({"worker_profile": "ollama"}, "worker_profile"),
        ({"unexpected": "value"}, "unexpected"),
    ]
    for overrides, expected in invalid:
        with pytest.raises(ConfigurationError, match=expected):
            load_settings(overrides=overrides)
    yaml_path.write_text("profiles: [", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="YAML"):
        load_settings(yaml_path)
    yaml_path.write_text("- not\n- a mapping\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="mapping"):
        load_settings(yaml_path)
    with pytest.raises(ConfigurationError, match="read"):
        load_settings(tmp_path / "absent.yaml")
    with pytest.raises(ConfigurationError, match="routes"):
        load_settings(overrides={"routes": ["ollama"]})


def test_null_profile_selection_and_discovery_sentinel() -> None:
    settings = load_settings()
    assert settings.profiles["ollama"].model is None
    assert settings.default_profile is not None
    assert settings.profiles[settings.default_profile].model == "auto_free_tools"
    with pytest.raises(ConfigurationError, match="default_profile"):
        load_settings(overrides={"default_profile": "ollama"})
    local = load_settings(
        overrides={"default_profile": "ollama", "profiles": {"ollama": {"model": "local-model"}}}
    )
    assert local.profiles["ollama"].model == "local-model"
    assert load_settings(overrides={"chunk_preset": "small"}).chunking.target_tokens == 250
    partial = load_settings(overrides={"chunk_preset": "small", "chunking": {"target_tokens": 30}})
    assert (partial.chunking.target_tokens, partial.chunking.overlap_tokens) == (30, 25)


def test_secret_lookup_is_runtime_only_and_not_serialized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder-env-token")
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text("OPENROUTER_API_KEY=placeholder-file-token\n", encoding="utf-8")
    settings = load_settings()
    profile = settings.profiles["openrouter_free"]
    assert lookup_credential(profile, dotenv_path=dotenv_path).get_secret_value() == (
        "placeholder-env-token"
    )
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert lookup_credential(profile, dotenv_path=dotenv_path).get_secret_value() == (
        "placeholder-file-token"
    )
    with pytest.raises(ConfigurationError, match="credential"):
        lookup_credential(profile)
    with pytest.raises(ConfigurationError, match="read"):
        lookup_credential(profile, dotenv_path=tmp_path / "missing.env")
    assert "placeholder-" not in settings.model_dump_json()
    with pytest.raises(ConfigurationError) as error:
        load_settings(
            overrides={"profiles": {"openrouter_free": {"api_key": "placeholder-secret"}}}
        )
    assert "placeholder-secret" not in str(error.value)

    # Import boundaries must be tested in a fresh interpreter: reloading a Pydantic
    # module changes class identity and contaminates unrelated typed consumers.
    script = """
import os, socket, dotenv, logging
getenv = os.getenv
def forbidden(*args, **kwargs):
    raise AssertionError("secret or network side effect")
def guarded(key, default=None):
    if key in {"OPENROUTER_API_KEY", "GROQ_API_KEY"}:
        forbidden()
    return getenv(key, default)
os.getenv = guarded
dotenv.dotenv_values = forbidden
socket.create_connection = forbidden
handlers = list(logging.getLogger().handlers)
from docprep.config import load_settings
load_settings()
assert logging.getLogger().handlers == handlers
"""
    checked = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert checked.returncode == 0, checked.stderr


def test_logging_settings_without_handler_side_effects() -> None:
    root = logging.getLogger()
    handlers = list(root.handlers)
    settings = LoggingSettings()
    assert (settings.level, settings.max_bytes, settings.backup_count) == ("INFO", 2 * 1024**2, 2)
    for data in ({"level": "TRACE"}, {"max_bytes": 0}, {"backup_count": -1}):
        with pytest.raises(ValidationError):
            LoggingSettings.model_validate(data)
    for level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
        assert LoggingSettings(level=level).level == level
    load_settings()
    assert root.handlers == handlers


def test_settings_collections_are_independent() -> None:
    first, second = Settings(), Settings()
    first.languages.append("fr")
    first.topic_list.append("topic")
    first.routes.append("local")
    assert second.languages == ["en"]
    assert second.topic_list == [] and second.routes == []
