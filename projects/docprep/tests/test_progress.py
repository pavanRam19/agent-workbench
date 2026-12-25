"""The visible agent loop: ordering, full history, privacy, isolation and replay."""

import json
from itertools import pairwise
from typing import Any, cast

import pytest
from typer.testing import CliRunner

from docprep.agent.progress import Progress, describe, saved_progress
from docprep.agent.scripted import ScriptedClient
from docprep.api import run_hygiene
from docprep.cli import app
from docprep.config import load_settings
from docprep.llm import Budget, Reply, RoutedClient, RouteUnavailable, ToolCall
from docprep.models import RunRequest

SECRET = "opaque_synthetic_credential"


def request(tmp_path, text="Synthetic guidance " * 100):
    source = tmp_path / "in"
    source.mkdir(exist_ok=True)
    (source / "a.txt").write_text(text, encoding="utf-8")
    return RunRequest(task="prepare", input_dir=source, output_dir=tmp_path / "out")


def loop_events(events):
    return [e for e in events if e.kind in ("query", "response", "tool_call", "tool_result")]


def test_each_query_carries_all_past_interaction(tmp_path):
    events: list[Progress] = []
    result = run_hygiene(request(tmp_path), client=ScriptedClient(), on_progress=events.append)
    assert result.outcome == "done"
    kinds = [e.kind for e in events]
    assert kinds[:4] == ["query", "response", "tool_call", "tool_result"]
    assert kinds == kinds[:4] * (len(kinds) // 4)
    histories = [cast(list[Any], e.data["messages"]) for e in events if e.kind == "query"]
    assert [len(h) for h in histories] == [2 + 2 * i for i in range(len(histories))]
    for earlier, later in pairwise(histories):
        assert later[: len(earlier)] == earlier


def test_tool_call_is_shown_before_the_tool_runs(tmp_path):
    published_at_call = []
    req = request(tmp_path)

    def watch(event: Progress) -> None:
        if event.kind == "tool_call" and event.data["tool"] == "export":
            published_at_call.append((req.output_dir / "current.json").exists())

    assert run_hygiene(req, client=ScriptedClient(), on_progress=watch).published
    assert published_at_call == [False]


def test_text_only_answer_and_tool_error_are_visible(tmp_path):
    class Mixed:
        def __init__(self):
            self.replies = [
                Reply(content="All done!"),
                Reply(calls=[ToolCall(id="a", name="export", arguments="{}")]),
                Reply(calls=[ToolCall(id="b", name="no_such_tool", arguments="{}")]),
            ]

        def complete(self, messages, tools):
            return self.replies.pop(0)

    events: list[Progress] = []
    run_hygiene(request(tmp_path), client=Mixed(), on_progress=events.append)
    responses = [e for e in events if e.kind == "response"]
    assert responses[0].data["content"] == "All done!" and responses[0].data["calls"] == []
    results = [e for e in events if e.kind == "tool_result"]
    assert [e.data["failed"] for e in results] == [True, True]
    assert "ERROR" in "\n".join(line for e in results for line in describe(e))


def test_progress_hides_secrets_and_provider_reasoning(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)

    class Leaky:
        def complete(self, messages, tools):
            return {
                "choices": [
                    {
                        "message": {
                            "content": f"key {SECRET}",
                            "reasoning": "PRIVATE_REASONING",
                            "tool_calls": [
                                {
                                    "id": f"c{len(messages)}",
                                    "function": {
                                        "name": "scan",
                                        "arguments": json.dumps(
                                            {"why": f"use {SECRET} for jane@example.com"}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }

    events: list[Progress] = []
    req = RunRequest.model_validate({**request(tmp_path).model_dump(), "limits": {"max_steps": 2}})
    run_hygiene(req, client=cast(Any, Leaky()), on_progress=events.append)
    text = repr(events) + "\n".join(line for e in events for line in describe(e))
    assert [e.kind for e in events].count("tool_result") == 2
    for private in (SECRET, "PRIVATE_REASONING", "jane@example.com"):
        assert private not in text


def test_broken_display_does_not_change_the_run(tmp_path):
    def broken(_: Progress) -> None:
        raise RuntimeError("display failed")

    result = run_hygiene(request(tmp_path), client=ScriptedClient(), on_progress=broken)
    assert result.outcome == "done" and result.published
    assert any(d.code == "event_callback_failed" for d in result.publication_diagnostics)


def test_router_reports_wait_attempt_and_switch(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", SECRET)
    now = [0.0]

    class Transport:
        def __init__(self):
            self.calls = 0

        def chat(self, *_):
            self.calls += 1
            if self.calls == 2:
                raise RouteUnavailable("empty_response")
            return Reply(calls=[ToolCall(id="a", name="scan", arguments='{"why":"x"}')])

    settings = load_settings(
        overrides={
            "default_profile": "groq_free",
            "routes": ["groq_free"],
            "profiles": {"groq_free": {"rpm": 1, "free_eligible": True}},
        }
    )
    client = RoutedClient(
        settings,
        Budget(max_requests=5),
        allow_hosted=True,
        transport=cast(Any, Transport()),
        clock=lambda: now[0],
        sleep=lambda delay: now.__setitem__(0, now[0] + delay),
    )
    seen = []
    client.on_progress = lambda kind, data: seen.append((kind, data))
    client.complete([{"role": "user", "content": "x"}], [])
    client.complete([{"role": "user", "content": "x"}], [])
    assert [kind for kind, _ in seen] == ["attempt", "wait", "attempt", "switch", "wait", "attempt"]
    assert seen[0][1] == {"provider": "groq_free", "model": settings.profiles["groq_free"].model}
    assert seen[1][1] == {"provider": "groq_free", "seconds": 60.0}
    assert seen[3][1]["code"] == "empty_response"


def test_cli_progress_uses_stderr_and_keeps_stdout_json(tmp_path):
    req = request(tmp_path, "Caf\u00e9 \u2603 guidance " * 100)
    args = ["run", str(req.input_dir), str(req.output_dir), "--offline-demo"]
    shown = CliRunner().invoke(app, args)
    assert shown.exit_code == 0
    assert json.loads(shown.stdout)["outcome"] == "done"
    assert "[step 1] query" in shown.stderr and "tool call: scan" in shown.stderr
    assert shown.stderr.isascii()
    quiet = CliRunner().invoke(app, [*args, "--quiet"])
    assert json.loads(quiet.stdout)["outcome"] == "done"
    assert quiet.stderr == ""


def test_terminal_lines_cannot_carry_control_characters():
    event = Progress("response", 1, {"content": "a\x1b[31mred\r\nb\u2603", "calls": []})
    lines = describe(event)
    assert all(line.isascii() and line.isprintable() for line in lines)


@pytest.mark.parametrize("complete", [True, False])
def test_replay_matches_what_was_shown_live(tmp_path, complete):
    events: list[Progress] = []
    req = request(tmp_path)
    if not complete:
        req = RunRequest.model_validate({**req.model_dump(), "limits": {"max_steps": 3}})
    result = run_hygiene(req, client=ScriptedClient(), on_progress=events.append)
    assert (result.outcome == "done") is complete
    path = next((req.output_dir / "runs").glob("run_*[0-9a-f].json"))
    saved, replayed = saved_progress(path)
    assert saved.run_id == result.run_id
    live = [(e.kind, e.step, e.data) for e in loop_events(events)]
    assert [(e.kind, e.step, e.data) for e in replayed] == live


def call(identity, name="no_such_tool"):
    return ToolCall(id=identity, name=name, arguments="{}")


@pytest.mark.parametrize(
    "replies",
    [
        [Reply(content="one"), Reply(content="two"), Reply(content="three")],
        [Reply(calls=[call(str(i)) for i in range(5)])],
        [Reply(content="one"), Reply(calls=[call("a"), call("b")])],
    ],
    ids=["text_only", "stopped_mid_batch", "unknown_tool"],
)
def test_replay_keeps_the_last_response_of_an_unfinished_run(tmp_path, replies):
    class Replies:
        def complete(self, messages, tools):
            return replies.pop(0)

    events: list[Progress] = []
    req = request(tmp_path)
    assert run_hygiene(req, client=Replies(), on_progress=events.append).outcome == "failed"
    _, replayed = saved_progress(next((req.output_dir / "runs").glob("*.json")))
    assert replayed == events


def test_replay_adds_no_response_when_the_token_budget_stopped_the_run(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", SECRET)

    class Costly:
        def chat(self, *_):
            return Reply(calls=[call("a", "scan")], input_tokens=50_000, output_tokens=1)

    settings = load_settings(
        overrides={
            "default_profile": "groq_free",
            "routes": ["groq_free"],
            "profiles": {"groq_free": {"free_eligible": True}},
        }
    )
    client = RoutedClient(
        settings,
        Budget(max_requests=5, max_tokens=20_000),
        allow_hosted=True,
        transport=cast(Any, Costly()),
    )
    events: list[Progress] = []
    req = request(tmp_path).model_copy(update={"allow_hosted": True})
    result = run_hygiene(req, client=client, on_progress=events.append)
    assert [d.code for d in result.errors] == ["budget_exhausted"]
    _, replayed = saved_progress(next((req.output_dir / "runs").glob("*.json")))
    assert replayed == loop_events(events)


def test_older_trace_without_last_response_still_replays(tmp_path):
    req = request(tmp_path)
    run_hygiene(req, client=ScriptedClient())
    path = next((req.output_dir / "runs").glob("*.json"))
    value = json.loads(path.read_text(encoding="utf-8"))
    del value["last_response"]
    path.write_text(json.dumps(value), encoding="utf-8")
    _, replayed = saved_progress(path)
    assert [e.kind for e in replayed][-3:] == ["response", "tool_call", "tool_result"]


def test_replay_refuses_altered_trace(tmp_path):
    req = request(tmp_path)
    run_hygiene(req, client=ScriptedClient())
    path = next((req.output_dir / "runs").glob("run_*[0-9a-f].json"))
    value = json.loads(path.read_text(encoding="utf-8"))
    value["histories"].pop("1")
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="trace_history_missing"):
        saved_progress(path)
