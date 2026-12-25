"""AC21 is implemented but must NOT run without a new corpus authorization."""

import json
import os
from pathlib import Path

import pytest

from docprep.agent.trace import replay
from docprep.api import run_hygiene
from docprep.evaluation.score import score_bundle
from docprep.models import AcceptanceManifest, Limits, RunRequest
from docprep.samples import generate_samples


@pytest.mark.live
def test_autonomous_phase1_acceptance(tmp_path):
    # No scripted client in this test. Missing authorization is a blocker, not a skip/PASS.
    assert os.getenv("DOCPREP_LIVE_SYNTHETIC_AUTHORIZED") == "yes", (
        "AC21 blocked: separate explicit synthetic corpus authorization required"
    )
    # Ordered routes, for example: openrouter_free,groq_free
    profile, *fallbacks = os.environ["DOCPREP_LIVE_PROFILES"].split(",")
    env_file = os.getenv("DOCPREP_LIVE_ENV_FILE")
    inputs, key = generate_samples(tmp_path / "samples")
    result = run_hygiene(
        RunRequest(
            task="Autonomously prepare the full synthetic corpus",
            input_dir=inputs,
            output_dir=tmp_path / "output",
            profile=profile,
            fallback_profiles=fallbacks,
            env_file=Path(env_file) if env_file else None,
            confirm_groq_free_tier=os.getenv("DOCPREP_LIVE_GROQ_FREE_TIER") == "yes",
            allow_hosted=True,
            limits=Limits(max_requests=30, max_steps=30),
        )
    )
    assert result.outcome == "done" and result.published
    assert not result.publication_diagnostics
    metrics = score_bundle(result.output_paths["bundle"], key)
    assert metrics.precision >= 0.90 and metrics.recall >= 0.90
    trace = json.loads(result.output_paths["trace"].read_text(encoding="utf-8"))
    assert 0 < trace["requests"] <= 30
    assert trace["events"] and all(event["why"].strip() for event in trace["events"])
    evidence = AcceptanceManifest.model_validate(trace["acceptance"])
    assert evidence.mode == "routed" and evidence.outcome == "done" and evidence.published
    assert evidence.credentials_verified and evidence.entitlements
    permitted = {e.profile for e in evidence.entitlements if e.permitted}
    assert {attempt.provider for attempt in evidence.attempts} <= permitted
    # Every route that received an inference needs proof of free use.
    inferred = {a.provider for a in evidence.attempts if a.stage == "inference"}
    free = {e.profile for e in evidence.entitlements if e.free_verified or e.free_eligible}
    assert inferred and inferred <= free
    assert 0 < evidence.model_invocations <= evidence.total_sends <= 30
    assert evidence.total_sends == len(evidence.attempts)
    assert evidence.actual_tokens is not None
    assert evidence.reserved_tokens >= evidence.actual_tokens >= 0
    assert evidence.trace_replayable
    assert replay(result.output_paths["trace"])
    assert result.acceptance == evidence
