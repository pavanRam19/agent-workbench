"""Installed CLI; ordinary offline runs can explicitly choose the demonstration fake."""

import json
from dataclasses import asdict
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated

import typer
from pydantic import JsonValue

from docprep.agent.progress import Progress, describe
from docprep.agent.scripted import ScriptedClient
from docprep.api import run_hygiene
from docprep.config import ConfigurationError, load_settings, read_config
from docprep.config import confirm_groq_free_tier as attest_groq
from docprep.evaluation.score import score_bundle
from docprep.llm import Budget, RoutedClient, RouteUnavailable
from docprep.models import Limits, RunRequest
from docprep.output.writer import read_bundle
from docprep.probe import probe
from docprep.samples import generate_samples

app = typer.Typer(no_args_is_help=True, help="Standalone source-grounded document hygiene.")


def _overrides(config: Path | None, profile: str | None, model: str | None) -> dict[str, JsonValue]:
    if model and not profile:
        raise ValueError("model requires explicit profile")
    overrides = read_config(config) if config else {}
    if model and profile:
        profiles = overrides.get("profiles", {})
        if not isinstance(profiles, dict):
            raise ValueError("profiles must be a mapping")
        selected = profiles.get(profile, {})
        if not isinstance(selected, dict):
            raise ValueError("profile must be a mapping")
        overrides["profiles"] = {**profiles, profile: {**selected, "model": model}}
    return overrides


def _show(event: Progress) -> None:
    """Progress goes to stderr so stdout stays one JSON document for scripts."""
    for line in describe(event):
        typer.echo(line, err=True)


@app.command()
def run(
    input_dir: Path,
    output_dir: Path,
    task: str = "Prepare this collection",
    profile: str | None = None,
    preset: str | None = None,
    allow_hosted: bool = False,
    copy_raw_quarantine: bool = False,
    max_steps: int = 30,
    max_requests: int = 30,
    max_tokens: int | None = None,
    offline_demo: bool = False,
    config: Path | None = None,
    model: str | None = None,
    fallback: Annotated[
        list[str] | None, typer.Option(help="Next profile to try; repeat to add more.")
    ] = None,
    env_file: Annotated[
        Path | None, typer.Option(help="Read provider keys from this file, e.g. .env")
    ] = None,
    confirm_groq_free_tier: Annotated[
        bool, typer.Option(help="You confirm your Groq account is on the free tier.")
    ] = False,
    quiet: Annotated[bool, typer.Option("--quiet", help="Hide the step-by-step progress.")] = False,
) -> None:
    """Process documents; hosted/live use requires separate authorization."""
    try:
        overrides = _overrides(config, profile, model)
        request = RunRequest(
            task=task,
            input_dir=input_dir,
            output_dir=output_dir,
            profile=profile,
            chunk_preset=preset,
            allow_hosted=allow_hosted,
            copy_raw_quarantine=copy_raw_quarantine,
            overrides=overrides,
            fallback_profiles=fallback or [],
            env_file=env_file,
            confirm_groq_free_tier=confirm_groq_free_tier,
            limits=Limits(max_steps=max_steps, max_requests=max_requests, max_tokens=max_tokens),
        )
        result = run_hygiene(
            request,
            client=ScriptedClient() if offline_demo else None,
            on_progress=None if quiet else _show,
        )
    except (ValueError, ConfigurationError):
        typer.echo('{"outcome":"refused","code":"invalid_request"}')
        raise typer.Exit(2) from None
    typer.echo(result.model_dump_json())
    raise typer.Exit(0 if result.outcome == "done" else 1 if result.outcome == "partial" else 2)


@app.command(name="probe")
def probe_command(
    profile: str = "openrouter_free",
    fallback: Annotated[
        list[str] | None, typer.Option(help="Another profile to test; repeat to add more.")
    ] = None,
    model: str | None = None,
    config: Path | None = None,
    env_file: Annotated[
        Path | None, typer.Option(help="Read provider keys from this file, e.g. .env")
    ] = None,
    allow_hosted: bool = False,
    confirm_groq_free_tier: Annotated[
        bool, typer.Option(help="You confirm your Groq account is on the free tier.")
    ] = False,
    max_requests: int = 10,
) -> None:
    """LIVE: ask each configured model for one tool call; sends synthetic text only."""
    try:
        overrides = _overrides(config, profile, model)
        overrides["default_profile"] = profile
        overrides["routes"] = [profile, *(fallback or [])]
        settings = load_settings(overrides=overrides)
        if confirm_groq_free_tier:
            attest_groq(settings)
        client = RoutedClient(
            settings,
            Budget(max_requests=max_requests),
            allow_hosted=allow_hosted,
            env_file=env_file,
        )
        results = probe(client)
    except (ValueError, ConfigurationError):
        typer.echo('{"outcome":"refused","code":"invalid_request"}')
        raise typer.Exit(2) from None
    except RouteUnavailable:
        typer.echo('{"outcome":"refused","code":"no_permitted_route_with_local_credentials"}')
        raise typer.Exit(2) from None
    for result in results:
        typer.echo(result.model_dump_json())
    typer.echo(json.dumps({"requests": client.budget.requests}))
    raise typer.Exit(0 if any(result.usable for result in results) else 1)


@app.command()
def samples(output: Path) -> None:
    """Generate a deterministic 60-file synthetic corpus and independent answer key."""
    try:
        inputs, key = generate_samples(output)
    except (ValueError, OSError) as error:
        typer.echo(
            str(error) if isinstance(error, ValueError) else "sample_filesystem_failed", err=True
        )
        raise typer.Exit(2) from None
    typer.echo(json.dumps({"inputs": str(inputs), "answer_key": str(key)}))


@app.command(name="score")
def score_command(output: Path, answer_key: Path, bundle: bool = False) -> None:
    """Score a resolved current pointer (default) or explicit immutable bundle."""
    try:
        result = score_bundle(output if bundle else read_bundle(output), answer_key)
    except (ValueError, OSError, KeyError):
        typer.echo("invalid_bundle_or_answer_key", err=True)
        raise typer.Exit(2) from None
    typer.echo(json.dumps(asdict(result)))
    raise typer.Exit(0 if result.precision >= 0.9 and result.recall >= 0.9 else 1)


@app.command()
def dashboard() -> None:
    """Print the optional UI launch command without starting a background service."""
    try:
        if find_spec("streamlit") is None:
            raise ImportError
    except ImportError:
        typer.echo("dashboard extra missing; run uv sync --extra dashboard", err=True)
        raise typer.Exit(2) from None
    typer.echo("uv run streamlit run app/dashboard.py")
