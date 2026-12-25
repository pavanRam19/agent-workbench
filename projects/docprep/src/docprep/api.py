"""Shared injectable hygiene API; unsuccessful runs never return prior bundle paths."""

import json
import os
import sys
import uuid
from pathlib import Path
from typing import cast

from pydantic import JsonValue

from docprep.agent.loop import run_loop
from docprep.agent.progress import Display, ProgressCallback
from docprep.agent.trace import EventCallback, Trace, replay
from docprep.config import ConfigurationError, confirm_groq_free_tier, load_settings
from docprep.errors import ProvenanceError, RunRefusedError
from docprep.llm import (
    Budget,
    BudgetExhausted,
    ChatClient,
    LiteTransport,
    RoutedClient,
    RouteUnavailable,
    endpoint_eligible,
)
from docprep.logging import OperationalLog
from docprep.models import AcceptanceManifest, Diagnostic, Entitlement, RunRequest, RunResult
from docprep.output.writer import contained, disjoint, safe_value, writer_lock
from docprep.tools.corpus_tools import build_registry
from docprep.workspace import Workspace


def run_hygiene(
    request: RunRequest,
    *,
    client: ChatClient | None = None,
    on_event: EventCallback | None = None,
    on_progress: ProgressCallback | None = None,
) -> RunResult:
    """Run a single inspected collection; no live/hosted permission is inferred from config."""
    # A word-character prefix prevents numeric UUID prefixes looking like PII/cards.
    # Keep the shared sanitizer strict rather than exempting arbitrary identity labels.
    run_id = "run_" + uuid.uuid4().hex
    result = RunResult(run_id=run_id)
    workspace: Workspace | None = None
    trace = Trace(run_id, on_event=on_event)
    display = Display(trace, on_progress)
    output: Path | None = None
    log: OperationalLog | None = None
    routed_client: RoutedClient | None = None
    budget = Budget(
        max_requests=request.limits.max_requests,
        max_tokens=request.limits.max_tokens,
        max_seconds=request.limits.max_seconds,
    )
    try:
        source, output = disjoint(request.input_dir, request.output_dir)
        overrides = request.overrides.copy()
        if request.profile:
            overrides["default_profile"] = request.profile
            overrides["routes"] = [request.profile, *request.fallback_profiles]
        if request.chunk_preset:
            overrides["chunk_preset"] = request.chunk_preset
            # A caller may pass resolved settings for embedding, but explicitly
            # unpinned resolved defaults cannot override fresh preset intent.
            if overrides.get("chunking_pinned") is False:
                overrides.pop("chunking", None)
            overrides["chunking_pinned"] = True
        # Per-run permissions cannot be elevated by YAML or generic overrides.
        overrides["allow_hosted"] = request.allow_hosted
        overrides["copy_raw_quarantine"] = request.copy_raw_quarantine
        settings = load_settings(overrides=overrides)
        if request.confirm_groq_free_tier:
            confirm_groq_free_tier(settings)
        with writer_lock(output):
            log = OperationalLog(
                contained(output, "runs/" + run_id + ".log.jsonl"), run_id, settings.logging
            )
            with log:
                log.event("run_started")
                routed = client or RoutedClient(
                    settings,
                    budget,
                    allow_hosted=request.allow_hosted,
                    log=log,
                    env_file=request.env_file,
                )
                if isinstance(routed, RoutedClient):
                    routed_client = routed
                    routed.allow_hosted = request.allow_hosted and routed.allow_hosted
                    budget = routed.budget
                    budget.max_requests = min(budget.max_requests, request.limits.max_requests)
                    if request.limits.max_tokens is not None:
                        budget.max_tokens = (
                            min(budget.max_tokens, request.limits.max_tokens)
                            if budget.max_tokens is not None
                            else request.limits.max_tokens
                        )
                    if request.limits.max_seconds is not None:
                        budget.max_seconds = (
                            min(budget.max_seconds, request.limits.max_seconds)
                            if budget.max_seconds is not None
                            else request.limits.max_seconds
                        )
                    routed.preflight()
                # Environment lookup here; an explicit env_file is read by preflight. Opaque
                # configured
                # secrets must be available to the sanitizer before previews/first request.
                trace.secrets = tuple(
                    value
                    for profile in settings.profiles.values()
                    if profile.api_key_env and (value := os.getenv(profile.api_key_env))
                )
                if routed_client:
                    trace.secrets = tuple({*trace.secrets, *routed_client.secrets})
                    routed_client.on_progress = display.send
                log.secrets = trace.secrets
                workspace = Workspace(
                    source, settings, trace.secrets, request.include, request.exclude
                )

                def committed() -> None:
                    assert log
                    log.event("publication_committed")

                registry = build_registry(
                    workspace, output, run_id, request.copy_raw_quarantine, committed
                )
                completed = run_loop(
                    routed,
                    registry,
                    request.task,
                    trace,
                    budget,
                    request.limits.max_steps,
                    log,
                    display,
                )
                result.outcome = (
                    "done" if completed else ("partial" if workspace.scanned else "failed")
                )
                if not completed:
                    result.errors.append(Diagnostic(code="execution_incomplete"))
                log.event(
                    "run_finished",
                    counts={
                        "documents": len(workspace.items),
                        "chunks": sum(len(i.chunks) for i in workspace.active()),
                        "requests": budget.requests,
                        "tokens": budget.tokens,
                        "actual_tokens": budget.actual_tokens,
                    },
                )
    except (RunRefusedError, ConfigurationError, FileNotFoundError):
        result.outcome = "refused"
        result.errors.append(Diagnostic(code="configuration_or_path_refused"))
    except (BudgetExhausted, RouteUnavailable, ProvenanceError, OSError) as error:
        result.outcome = "partial" if workspace and workspace.scanned else "failed"
        code = (
            "budget_exhausted"
            if isinstance(error, BudgetExhausted)
            else "route_unavailable"
            if isinstance(error, RouteUnavailable)
            else "integrity_failed"
            if isinstance(error, ProvenanceError)
            else "filesystem_failed"
        )
        result.errors.append(Diagnostic(code=code))
    except Exception:
        # Unexpected failures remain observable failures, never swallowed success.
        result.outcome = "partial" if workspace and workspace.scanned else "failed"
        result.errors.append(Diagnostic(code="unexpected_failure"))
    if workspace:
        result.document_count = len(workspace.items)
        result.chunk_count = sum(len(i.chunks) for i in workspace.active())
        result.quarantine_count = len(workspace.quarantine)
        result.review_count = len(workspace.reviews)
        result.reviews = workspace.reviews
        if workspace.bundle:
            result.published = True
            result.output_paths = {
                "bundle": workspace.bundle,
                "report": workspace.bundle / "report.json",
                "chunks": workspace.bundle / "chunks.jsonl",
            }
            if result.outcome != "done":
                result.publication_diagnostics.append(
                    Diagnostic(code="outputs_committed_before_failure")
                )
    if log and log.failed:
        result.publication_diagnostics.append(Diagnostic(code="operational_log_sink_failed"))
    if trace.callback_failed:
        result.publication_diagnostics.append(Diagnostic(code="event_callback_failed"))
    manifest = AcceptanceManifest(
        run_id=run_id,
        outcome=result.outcome,
        published=result.published,
        mode="routed" if routed_client else "injected",
        allow_hosted=request.allow_hosted,
        credentials_verified=routed_client.credentials_verified if routed_client else False,
        request_budget=budget.max_requests,
        total_sends=budget.requests if routed_client else 0,
        model_invocations=routed_client.invocations if routed_client else budget.requests,
        reserved_tokens=budget.tokens,
        actual_tokens=budget.actual_tokens if budget.known_usage_attempts else None,
        reported_usage_attempts=budget.known_usage_attempts,
        unknown_usage_attempts=sum(
            a.stage == "inference" and (a.input_tokens is None or a.output_tokens is None)
            for a in routed_client.attempt_records
        )
        if routed_client
        else 0,
        attempts=routed_client.attempt_records if routed_client else [],
        entitlements=[
            Entitlement(
                profile=name,
                model=routed_client.models.get(name, p.model),
                free_eligible=p.free_eligible,
                rpm=p.rpm,
                rpd=p.rpd,
                tpm=p.tpm,
                price_in=p.price_in,
                price_out=p.price_out,
                quota_bucket=p.quota_bucket,
                permitted=endpoint_eligible(p, allow_hosted=request.allow_hosted),
                # Groq is attested by the user, never verified from a price list.
                free_verified=name in routed_client.models and name in routed_client.catalogs,
            )
            for name, p in routed_client.settings.profiles.items()
            if name in routed_client.settings.routes
        ]
        if routed_client
        else [],
        diagnostic_codes=[d.code for d in result.errors + result.publication_diagnostics],
    )
    if routed_client and isinstance(routed_client.transport, LiteTransport):
        manifest.filtered_diagnostics = routed_client.transport.diagnostic_count
    if routed_client:
        manifest.filtered_diagnostics += routed_client.diagnostic_count
        if manifest.filtered_diagnostics:
            manifest.diagnostic_codes.append("provider_diagnostic_filtered")
    # Manifest labels/config values are untrusted, just like tool results.
    result.acceptance = AcceptanceManifest.model_validate(
        safe_value(manifest.model_dump(mode="json"), trace.secrets)
    )
    # Do not write diagnostics after lock refusal or invalid directories.
    if output and log:
        try:
            result.acceptance.trace_replayable = True
            diagnostic_path = contained(output, "runs/" + run_id + ".json")
            diagnostics: dict[str, JsonValue] = {
                "schema_version": 1,
                "run_id": run_id,
                "events": cast(JsonValue, trace.events),
                "histories": cast(JsonValue, trace.histories),
                "last_response": trace.last_response,
                "outcome": result.outcome,
                "published": result.published,
                "requests": budget.requests,
                "tokens": budget.tokens,
                "acceptance": result.acceptance.model_dump(mode="json"),
                "result": result.model_dump(mode="json"),
                "missing": cast(
                    JsonValue, workspace.missing() if workspace else {"collection": ["scan"]}
                ),
            }
            diagnostic_path.write_text(
                json.dumps(safe_value(diagnostics, trace.secrets), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            replay(diagnostic_path, secrets=trace.secrets)
            result.output_paths["trace"] = diagnostic_path
        except (OSError, ValueError):
            result.acceptance.trace_replayable = False
            result.publication_diagnostics.append(Diagnostic(code="trace_sink_failed"))
            sys.stderr.write("docprep: trace_sink_failed\n")
    # No retrieval paths if no current-run publication, even if diagnostics exist.
    if not result.published:
        result.output_paths = {}
    return result
