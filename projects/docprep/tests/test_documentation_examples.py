"""Executable junior onboarding examples; no credentials/network."""

from docprep.agent.scripted import ScriptedClient
from docprep.api import run_hygiene
from docprep.checks.pii import redact
from docprep.cleaning.edits import MappedText
from docprep.models import RunRequest
from docprep.output.writer import read_bundle
from docprep.tools.registry import Arguments, Registry


def test_worked_offsets():
    mapped, edits = redact(MappedText.original("Hi jane@example.test!"))
    assert mapped.text == "Hi [EMAIL]!"
    span = mapped.source_spans(3, 10)[0]
    assert (span.start, span.end) == (3, 20)
    assert edits[0].reason == "pii_email"
    mapped.validate()


def test_documented_offline_extension_example():
    registry = Registry()
    registry.register("inspect_policy", Arguments, lambda args: {"policy": "source-only"})
    result = registry.execute("inspect_policy", '{"why":"Inspect supported policy"}')
    assert result["ok"] is True
    assert registry.execute("inspect_policy", "{}")["error"] == "invalid_arguments"


def test_documented_fake_client_end_to_end_reader(tmp_path):
    import json  # noqa: PLC0415 - matches standalone documented example

    source = tmp_path / "inputs"
    source.mkdir()
    (source / "a.md").write_text(
        "# Synthetic guidance\n\n"
        + "Useful source evidence. " * 100
        + "\n\nContact jane@example.test",
        encoding="utf-8",
    )
    request = RunRequest(
        task="Prepare synthetic guidance", input_dir=source, output_dir=tmp_path / "output"
    )
    result = run_hygiene(request, client=ScriptedClient())
    assert result.outcome == "done" and result.published
    bundle = read_bundle(request.output_dir)
    chunks = [
        json.loads(line)
        for line in (bundle / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert chunks and all(c["text"] for c in chunks)
    assert "[EMAIL]" in "".join(c["text"] for c in chunks)
