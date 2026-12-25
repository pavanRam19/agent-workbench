"""Dashboard behavior on real Streamlit test sessions, with offline clients only."""

import json
import queue
import threading
from pathlib import Path

import pytest

from docprep.agent.progress import Progress
from docprep.agent.scripted import ScriptedClient
from docprep.api import run_hygiene
from docprep.config import load_settings
from docprep.dashboard import UIEvent
from docprep.dashboard_view import (
    OFFLINE,
    added_text,
    block_key,
    frames,
    group_steps,
    history_text,
    log_rows,
    loop_label,
    outcome,
    overview,
    query_parts,
    recording_label,
    refused_call,
    run_history,
    saved_runs,
    status_line,
    tool_catalog,
    unfinished,
)
from docprep.llm import Reply, RouteUnavailable, ToolCall
from docprep.models import AcceptanceManifest, Limits, RunRequest

SECRET = "opaque_synthetic_credential"
DEFAULT_CHOICE = "OpenRouter free, then Groq"


def page():
    testing = pytest.importorskip("streamlit.testing.v1")
    app = testing.AppTest.from_file(str(Path(__file__).parents[1] / "app/dashboard.py"))
    return app.run(timeout=30)


def labelled(elements, label):
    return next(element for element in elements if element.label == label)


def tab(app, label):
    return labelled(app.tabs, label)


def press(app, label):
    labelled(app.button, label).click().run(timeout=30)
    assert not app.exception


def shown(block):
    kinds = ("markdown", "caption", "text", "code", "error", "warning", "info", "success")
    return "\n".join(str(item.value) for kind in kinds for item in getattr(block, kind))


def make_request(tmp_path, text="Synthetic guidance " * 100):
    source = tmp_path / "inputs"
    source.mkdir()
    (source / "a.txt").write_text(text, encoding="utf-8")
    return RunRequest(task="prepare", input_dir=source, output_dir=tmp_path / "output")


def choose(app, request, provider):
    labelled(app.text_input, "Input folder").set_value(str(request.input_dir))
    labelled(app.text_input, "Output folder").set_value(str(request.output_dir))
    labelled(app.selectbox, "Who drives the agent").select(provider)


def test_run_tab_shows_each_step_and_final_result(tmp_path):
    app = page()
    choose(app, make_request(tmp_path), OFFLINE)
    press(app, "Run agent")
    if "worker" in app.session_state:
        app.session_state.worker.join(timeout=30)
    app.run(timeout=30)
    text = shown(tab(app, "Agent run"))
    assert not app.exception and app.session_state.result.outcome == "done"
    for heading in ("1. SENT TO THE LLM", "2. LLM RESPONDS", "3. TOOL RUNS", "4. RESULT GOES BACK"):
        assert text.count(heading) == 1
    assert "You are DocPrep, an agent" in text and "Prepare this collection" in text
    assert "Loop 9" in text and "`finish`" in text and "Finished: done" in text
    assert "`find_duplicates`" not in text
    assert not labelled(app.button, "Run agent").disabled
    app.button_group[0].set_value(4).run(timeout=30)
    text = shown(tab(app, "Agent run"))
    assert "Loop 4" in text and "`find_duplicates`" in text and "`finish`" not in text
    press(app, "Show newest loop")
    assert "`finish`" in shown(tab(app, "Agent run"))


def test_live_choice_is_the_permission_and_keys_stay_hidden(tmp_path, monkeypatch):
    requests = []

    def fake_start(request, *, client=None):
        requests.append((request, client))
        worker = threading.Thread(target=lambda: None)
        worker.start()
        return queue.Queue(), worker

    monkeypatch.setattr("docprep.dashboard.start_run", fake_start)
    key_file = tmp_path / "keys.env"
    key_file.write_text(f"OPENROUTER_API_KEY={SECRET}\n", encoding="utf-8")
    app = page()
    assert [box.label for box in app.checkbox] == ["Copy sensitive raw quarantine originals"]
    assert labelled(app.selectbox, "Who drives the agent").value == DEFAULT_CHOICE
    documents = make_request(tmp_path)
    for provider in (DEFAULT_CHOICE, "Groq only", OFFLINE):
        choose(app, documents, provider)
        labelled(app.text_input, "Key file").set_value(str(key_file))
        press(app, "Run agent")
    live, groq, offline = (request for request, _ in requests)
    assert live.allow_hosted and live.confirm_groq_free_tier
    assert (live.profile, live.fallback_profiles) == ("openrouter_free", ["groq_free"])
    assert groq.profile == "groq_free" and groq.allow_hosted and groq.confirm_groq_free_tier
    assert not offline.allow_hosted and offline.env_file is None and requests[2][1] is not None
    assert SECRET not in shown(app)


def test_missing_input_folder_is_refused_without_a_run(tmp_path):
    app = page()
    labelled(app.text_input, "Input folder").set_value(str(tmp_path / "none"))
    press(app, "Run agent")
    assert any("does not exist" in item.value for item in app.error)
    assert "worker" not in app.session_state


def test_steps_and_status_follow_partial_progress():
    query = Progress("query", 1, {"messages": [{"role": "user", "content": "u"}]})
    wait = Progress("wait", 1, {"provider": "groq_free", "seconds": 59.0}, at=100.0)
    response = Progress("response", 1, {"content": "", "calls": ["scan"]})
    call = Progress("tool_call", 1, {"call_id": "a", "tool": "scan", "why": "x", "arguments": {}})
    assert "49 s" in status_line([query, wait], now=110.0)
    assert " 0 s" in status_line([query, wait], now=500.0)
    (step,) = group_steps([query, wait, response, call])
    assert step.response and step.actions[0].result is None
    assert "scan" in status_line([call])


def test_replay_is_labelled_and_plays_the_saved_run(tmp_path):
    request = make_request(tmp_path)
    result = run_hygiene(request, client=ScriptedClient())
    (request.output_dir / "runs" / "broken.json").write_text("{}", encoding="utf-8")
    runs, unreadable = saved_runs(tmp_path)
    assert [run.saved.run_id for run in runs] == [result.run_id] and unreadable == 1
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    press(app, "Load run")
    assert "Recording of an offline demo" in shown(tab(app, "Replay"))
    replay = lambda: shown(tab(app, "Replay"))  # noqa: E731
    assert "Loop 1" not in replay()
    press(app, "Next block")
    assert "Loop 1" in replay() and "`scan`" not in replay() and "4. RESULT GOES BACK" in replay()
    press(app, "Next block")
    assert "`scan`" in replay() and "Find and fingerprint" not in replay()
    press(app, "Next block")
    assert "Find and fingerprint" in replay() and "1 documents" not in replay()
    press(app, "Next block")
    assert "1 documents" in replay()
    press(app, "Show all")
    assert "`finish`" in replay() and "Finished: done" in replay()
    press(app, "Restart")
    press(app, "Play")
    assert app.session_state.playing and app.session_state.visible == 1
    app.session_state.visible = 20  # Playback moves on without re-rendering the buttons.
    labelled(app.button, "Next block").click()
    app.session_state.ticked = float("inf")
    app.run(timeout=30)
    assert app.session_state.visible == 21 and not app.session_state.playing
    press(app, "Play")
    press(app, "Pause")
    assert not app.session_state.playing


def saved_steps(tmp_path, client=None, **limits):
    request = RunRequest.model_validate(
        {**make_request(tmp_path).model_dump(), "limits": {"max_steps": 30, **limits}}
    )
    run_hygiene(request, client=client or ScriptedClient())
    return group_steps(saved_runs(tmp_path)[0][0].events)


def test_query_parts_are_exactly_the_messages_sent(tmp_path):
    steps = saved_steps(tmp_path)
    for index, step in enumerate(steps):
        parts = query_parts(steps, index)
        assert parts.system + parts.task + parts.earlier + parts.new == step.messages
    first, third = query_parts(steps, 0), query_parts(steps, 2)
    assert first.earlier == first.new == []
    assert [m["role"] for m in first.system + first.task] == ["system", "user"]
    assert [m["role"] for m in third.new] == ["assistant", "tool"]
    assert third.earlier == query_parts(steps, 1).new
    assert history_text(third.new, 5).startswith("[5] LLM\nCalls parse ")
    assert "[6] Tool result" in history_text(third.new, 5)


def test_text_replies_errors_and_several_calls_are_clear(tmp_path):
    def tool(identity, name, arguments='{"why":"x"}'):
        return ToolCall(id=identity, name=name, arguments=arguments)

    class Mixed:
        def __init__(self):
            self.replies = [
                Reply(content="All done!"),
                Reply(calls=[tool("a", "scan"), tool("b", "resolve_duplicate")]),
            ]

        def complete(self, messages, tools):
            return self.replies.pop(0)

    steps = saved_steps(tmp_path, Mixed(), max_steps=2)
    assert [loop_label(step) for step in steps] == ["text reply", "scan + 1 more, error"]
    assert added_text(steps[0], query_parts(steps, 1).new) == (
        "LLM: replied with text\nDocPrep: Use a tool; completion requires export/finish."
    )
    added = added_text(steps[1], [])
    assert "LLM: chose scan\nTool result: 1 documents" in added
    assert "LLM: chose resolve_duplicate\nTool error: invalid_arguments" in added
    assert frames(steps) == [(0, 1), (0, 2), (0, 4), (1, 1), (1, 2), (1, 3), (1, 4)]
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    press(app, "Load run")
    press(app, "Show all")
    text = shown(tab(app, "Replay"))
    assert "`scan`" in text and "`resolve_duplicate`" in text and "invalid_arguments" in text
    app.button_group[0].set_value(1).run(timeout=30)
    text = shown(tab(app, "Replay"))
    assert "All done!" in text and "No tool ran" in text


def progress(kind, step, **data):
    return UIEvent("progress", Progress(kind, step, data))


def test_live_view_follows_the_newest_answered_loop(tmp_path, monkeypatch):
    events, release = queue.Queue(), threading.Event()
    worker = threading.Thread(target=release.wait, daemon=True)

    def fake_start(request, *, client=None):
        worker.start()
        return events, worker

    def answer(step, tool):
        events.put(progress("response", step, content="", calls=[tool]))
        call = {"call_id": str(step), "tool": tool}
        events.put(progress("tool_call", step, **call, why="x", arguments={}))
        result = {"ok": True, "result": {"done": True}}
        events.put(progress("tool_result", step, **call, failed=False, result=result))

    monkeypatch.setattr("docprep.dashboard.start_run", fake_start)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    events.put(progress("query", 1, messages=messages))
    answer(1, "scan")
    events.put(progress("query", 2, messages=messages * 2))
    app = page()
    choose(app, make_request(tmp_path), OFFLINE)
    press(app, "Run agent")
    try:
        text = shown(tab(app, "Agent run"))
        assert "Loop 1" in text and "`scan`" in text and "Run finished" in text
        assert "Now: Sending query 2" in text
        answer(2, "parse")
        events.put(progress("query", 3, messages=messages * 3))
        app.run(timeout=30)
        assert "Loop 2" in shown(tab(app, "Agent run"))
        app.button_group[0].set_value(1).run(timeout=30)
        answer(3, "clean")
        events.put(progress("query", 4, messages=messages * 4))
        app.run(timeout=30)
        assert "Loop 1" in shown(tab(app, "Agent run"))
        press(app, "Show newest loop")
        text = shown(tab(app, "Agent run"))
        assert "Loop 3" in text and "`clean`" in text
    finally:
        release.set()


def test_run_that_stops_midway_is_not_shown_as_working(tmp_path):
    query = Progress("query", 1, {"messages": []})
    response = Progress("response", 1, {"content": "", "calls": ["scan", "parse"]})
    call = {"call_id": "a", "tool": "scan"}
    started = Progress("tool_call", 1, {**call, "why": "x", "arguments": {}})
    result = {"ok": True, "result": {"done": True}}
    ended = Progress("tool_result", 1, {**call, "failed": False, "result": result})
    assert loop_label(group_steps([query])[0]) == "no answer"
    assert loop_label(group_steps([query, response])[0]) == "not finished"
    (step,) = group_steps([query, response, started, ended])
    assert unfinished(step) == ["parse"] and loop_label(step) == "scan, not finished"

    class Unavailable(ScriptedClient):
        def complete(self, messages, tools):
            if len(messages) > 2:
                raise RouteUnavailable("synthetic")
            return super().complete(messages, tools)

    run_hygiene(make_request(tmp_path), client=Unavailable())
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    press(app, "Load run")
    press(app, "Show all")
    assert app.button_group[0].options == ["1 scan", "2 no answer"]


def test_blocks_still_to_come_use_the_dimmed_style():
    assert block_key("run", 3, True) == "run-block3"
    assert block_key("run", 3, False) == "run-block3-off"
    source = (Path(__file__).parents[1] / "app/dashboard.py").read_text(encoding="utf-8")
    assert '[class*="-off"] { opacity: 0.35; }' in source


def test_outcome_summarizes_results_in_words():
    state = {"documents": 60, "active": 58, "quarantine": 2, "reviews": 1, "next": "Call parse."}
    assert outcome({"ok": True, "result": state}) == (
        "60 documents: 58 active, 2 set aside, 1 for human review"
    )
    assert outcome({"ok": True, "result": {"published": True}}) == "Collection published"
    assert outcome({"ok": True, "result": {"done": True}}) == "Run finished"
    assert outcome({"ok": True, "result": {"documents": [{}, {}]}}) == "2 document previews"
    assert outcome({"error": "x", "next": "y"}) == "x: y"
    assert outcome({"ok": True, "result": {"other": 1}}) == "Tool completed"


def test_overview_is_first_and_matches_the_settings():
    settings = load_settings()
    facts = overview()
    groq = settings.profiles["groq_free"]
    assert facts.first_models == settings.profiles["openrouter_free"].free_models
    assert facts.fallback_model == groq.model
    tools = {tool.name for tool in tool_catalog()}
    assert {name for stage in facts.stages for name in stage.tools} <= tools
    rules = " ".join(stage.text for stage in facts.stages)
    limits = settings.thresholds
    for value in (f"{limits.near_dup_auto:.0%}", f"{limits.near_dup_review:.0%}"):
        assert value in rules
    assert str(limits.min_chars) in rules and str(settings.chunking.target_tokens) in rules
    app = page()
    assert app.tabs[0].label == "Overview"
    text = shown(app.tabs[0])
    assert "Find duplicates" in text and str(groq.model) in text
    assert all(model in text for model in facts.first_models)


def test_history_lists_finished_interrupted_and_damaged_logs(tmp_path):
    request = make_request(tmp_path)
    result = run_hygiene(request, client=ScriptedClient())
    logs = request.output_dir / "runs"
    lines = [
        {"timestamp": "2026-12-25T10:00:00+00:00", "event": "run_started"},
        {
            "timestamp": "2026-12-25T10:00:02+00:00",
            "event": "provider_attempt",
            "provider": "groq_free",
            "model": "openai/gpt-oss-120b",
            "attempt": 1,
        },
        {"timestamp": "2026-12-25T10:00:03+00:00", "event": "tool_failed", "step": 1, "tool": "x"},
        {"timestamp": "2026-12-25T10:01:05+00:00", "event": "quota_wait", "duration_ms": 59000.0},
    ]
    text = "\n".join(json.dumps({"run_id": "run_stopped", **line}) for line in lines)
    (logs / "run_stopped.log.jsonl").write_text(text + "\n{broken\n", encoding="utf-8")
    (logs / "run_empty.log.jsonl").write_text("not a log", encoding="utf-8")
    finished, stopped = run_history(tmp_path, saved_runs(tmp_path)[0])
    if finished.run_id != result.run_id:
        finished, stopped = stopped, finished
    assert (finished.run_id, finished.result, finished.llm) == (result.run_id, "done", "none")
    assert finished.replay and finished.tool_calls == 9 and finished.errors == 0
    assert finished.documents == 1
    assert (stopped.run_id, stopped.result) == ("run_stopped", "no ending in the log")
    assert stopped.llm == "groq_free openai/gpt-oss-120b" and stopped.replay is None
    assert (stopped.tool_calls, stopped.errors, stopped.requests, stopped.seconds) == (1, 1, 1, 65)
    assert [row["What happened"] for row in log_rows(stopped)] == [
        "Run started",
        "Asked openai/gpt-oss-120b (groq_free)",
        "x: error",
        "Waited 59 s for quota",
    ]


def test_history_tab_opens_a_run_in_replay(tmp_path):
    result = run_hygiene(make_request(tmp_path), client=ScriptedClient())
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    history = tab(app, "History")
    assert len(history.dataframe) == 2
    assert list(history.dataframe[0].value["Result"]) == ["done"]
    assert "scan: ok" in list(history.dataframe[1].value["What happened"])
    press(app, "Open in Replay")
    assert app.session_state.replay.saved.run_id == result.run_id
    assert app.session_state.visible == 0 and app.session_state.page_tab == "Replay"


def test_history_never_reports_success_without_a_readable_recording(tmp_path):
    request = make_request(tmp_path).model_copy(update={"limits": Limits(max_steps=2)})
    assert run_hygiene(request, client=ScriptedClient()).outcome == "partial"
    logs = request.output_dir / "runs"
    recording = next(path for path in logs.glob("*.json"))
    recording.write_text("{}", encoding="utf-8")
    assert run_history(tmp_path, saved_runs(tmp_path)[0])[0].result == "recording unreadable"
    recording.unlink()
    (run,) = run_history(tmp_path, [])
    assert run.result == "ended, result not saved"
    assert log_rows(run)[-1]["What happened"] == "Run ended"


def test_history_skips_log_lines_with_impossible_values(tmp_path):
    logs = tmp_path / "output" / "runs"
    logs.mkdir(parents=True)
    good = {"timestamp": "2026-12-25T10:00:00+00:00", "event": "run_started"}
    text = (
        json.dumps(good)
        + """
{"timestamp":"2026-12-25T10:00:01Z","event":"run_finished","counts":{"documents":NaN}}
{"timestamp":"9999-12-31T23:59:59Z","event":"run_finished"}
{"timestamp":"0001-01-01T00:00:00Z","event":"run_finished"}
"""
    )
    (logs / "run_odd.log.jsonl").write_text(text, encoding="utf-8")
    (run,) = run_history(tmp_path, [])
    assert run.result == "no ending in the log" and len(run.lines) == 1
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    assert not app.exception and "cannot be replayed" in shown(tab(app, "History"))


def test_history_shows_hostile_log_text_only_in_tables(tmp_path):
    logs = tmp_path / "output" / "runs"
    logs.mkdir(parents=True)
    line = {"timestamp": "2026-12-25T10:00:00+00:00", "event": "tool_completed"}
    line["tool"] = "![x](https://example.invalid/leak)"
    (logs / "run_hostile.log.jsonl").write_text(json.dumps(line), encoding="utf-8")
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    assert "example.invalid" in str(list(app.dataframe[1].value["What happened"]))
    assert "example.invalid" not in shown(app)


def test_messages_survive_a_tab_switch(tmp_path):
    app = page()
    press(app, "Send a call with missing fields")
    labelled(app.text_input, "Input folder").set_value(str(tmp_path / "none"))
    press(app, "Run agent")
    app.run(timeout=30)
    assert "invalid_arguments" in shown(tab(app, "Tools"))
    assert "does not exist" in shown(tab(app, "Agent run"))
    labelled(app.text_input, "Input folder").set_value(str(tmp_path)).run(timeout=30)
    assert "does not exist" not in shown(tab(app, "Agent run"))


def test_results_error_clears_after_a_successful_run(tmp_path):
    app = page()
    request = make_request(tmp_path)
    labelled(app.text_input, "Results folder").set_value(str(request.output_dir))
    press(app, "Read current bundle")
    app.run(timeout=30)
    assert "No valid current publication" in shown(tab(app, "Results"))
    choose(app, request, OFFLINE)
    press(app, "Run agent")
    app.session_state.worker.join(timeout=30)
    app.run(timeout=30)
    assert app.session_state.result.published
    assert "No valid current publication" not in shown(tab(app, "Results"))


def test_history_without_runs_says_so(tmp_path):
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    assert not app.exception and "No runs in this folder yet" in shown(tab(app, "History"))


def test_routed_recording_names_its_model(tmp_path):
    run_hygiene(make_request(tmp_path), client=ScriptedClient())
    saved = saved_runs(tmp_path)[0][0].saved
    assert saved.acceptance
    attempt = {"attempt": 1, "stage": "inference", "outcome": "success"}
    attempt |= {"provider": "groq_free", "model": "openai/gpt-oss-120b"}
    routed = {**saved.acceptance.model_dump(), "mode": "routed", "attempts": [attempt]}
    real = saved.model_copy(update={"acceptance": AcceptanceManifest.model_validate(routed)})
    label = recording_label(real)
    assert label == ("Recording of a real run", "groq_free openai/gpt-oss-120b")


def test_tools_tab_lists_schemas_and_shows_a_safe_error():
    catalog = tool_catalog()
    assert len(catalog) == 14
    assert all(tool.description for tool in catalog)
    assert all(row["Description"] for tool in catalog for row in tool.parameters)
    assert all(refused_call(tool.name)["error"] == "invalid_arguments" for tool in catalog)
    app = page()
    assert len(tab(app, "Tools").expander) == 14
    press(app, "Send a call with missing fields")
    text = shown(tab(app, "Tools"))
    assert "invalid_arguments" in text and "keeper" in text and "correct these fields" in text


def test_untrusted_text_is_never_rendered_as_markdown(tmp_path):
    hostile = "![x](https://example.invalid/leak) <script>alert(1)</script>"

    class Hostile(ScriptedClient):
        def complete(self, messages, tools):
            reply = super().complete(messages, tools)
            reply.content = hostile
            return reply

    assert run_hygiene(make_request(tmp_path), client=Hostile()).published
    trace = next((tmp_path / "output" / "runs").glob("*.json"))
    value = json.loads(trace.read_text(encoding="utf-8"))
    attempt = {"attempt": 1, "stage": "inference", "outcome": "success"}
    attempt |= {"provider": hostile, "model": hostile}
    for acceptance in (value["acceptance"], value["result"]["acceptance"]):
        acceptance.update(mode="routed", attempts=[attempt])
    trace.write_text(json.dumps(value), encoding="utf-8")
    app = page()
    labelled(app.text_input, "Runs folder").set_value(str(tmp_path)).run(timeout=30)
    press(app, "Load run")
    press(app, "Show all")
    rich = ("markdown", "caption", "error", "warning", "info", "success")
    assert any(item.value.startswith(hostile) for item in app.text)
    assert "example.invalid" not in status_line([Progress("attempt", 1, attempt)])
    assert not any("example.invalid" in i.value for kind in rich for i in getattr(app, kind))


def test_untrusted_chunk_id_is_never_a_markdown_label(tmp_path):
    request = make_request(tmp_path)
    bundle = run_hygiene(request, client=ScriptedClient()).output_paths["bundle"]
    rows = [json.loads(line) for line in (bundle / "chunks.jsonl").read_text().splitlines()]
    rows[0]["id"] = "![x](https://example.invalid/leak)"
    (bundle / "chunks.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    app = page()
    labelled(app.text_input, "Results folder").set_value(str(request.output_dir))
    press(app, "Read current bundle")
    assert not any("example.invalid" in item.label for item in app.expander)
    assert any("example.invalid" in item.value for item in tab(app, "Results").text)


def test_full_generation_search_saved_selection_and_context_apptest(tmp_path):
    source = tmp_path / "inputs"
    source.mkdir()
    for number in range(130):
        (source / f"{number:03}.txt").write_text(
            f"Synthetic topic {number}\n" + f"word{number} " * 100, encoding="utf-8"
        )
    request = RunRequest(task="prepare", input_dir=source, output_dir=tmp_path / "output")
    first = run_hygiene(request, client=ScriptedClient())
    second = run_hygiene(request, client=ScriptedClient())
    assert first.published and second.published
    app = page()
    labelled(app.text_input, "Results folder").set_value(str(request.output_dir))
    press(app, "Read current bundle")
    assert len(tab(app, "Results").expander) == 25
    number_input = labelled(app.number_input, "Chunk page (zero based)")
    number_input.set_value(4).run(timeout=30)
    assert len(tab(app, "Results").expander) == 25
    query = labelled(app.text_input, "Search source-only chunks")
    query.set_value("Synthetic topic 129").run(timeout=30)
    number_input.set_value(0).run(timeout=30)
    assert len(tab(app, "Results").expander) == 1
    assert any("Synthetic topic 129" in t.value for t in tab(app, "Results").text)
    saved = labelled(app.selectbox, "Saved committed generation")
    assert len(saved.options) == 2
    saved.select(first.output_paths["bundle"].name).run(timeout=30)
    assert not app.exception and app.session_state.bundle == str(first.output_paths["bundle"])


def test_selected_generation_reviews_quarantine_persist_on_rerun(tmp_path):
    source = tmp_path / "inputs"
    source.mkdir()
    request = RunRequest(task="prepare", input_dir=source, output_dir=tmp_path / "output")
    results = []
    for generation in ("first", "second"):
        for path in source.glob("*"):
            path.unlink()
        (source / (generation + "-base.txt")).write_text(" ".join(f"word{i}" for i in range(100)))
        (source / (generation + "-near.txt")).write_text(" ".join(f"word{i}" for i in range(120)))
        (source / (generation + "-short.txt")).write_text("too short")
        result = run_hygiene(request, client=ScriptedClient())
        assert result.published and result.review_count and result.quarantine_count
        results.append(result)
    app = page()
    labelled(app.text_input, "Results folder").set_value(str(request.output_dir))
    press(app, "Read current bundle")
    for result in reversed(results):
        saved = labelled(app.selectbox, "Saved committed generation")
        saved.select(result.output_paths["bundle"].name).run(timeout=20)
        for _ in range(2):
            results_tab = tab(app, "Results")
            assert not app.exception and len(results_tab.dataframe) == 2
            bundle = result.output_paths["bundle"]
            for frame, name in zip(
                results_tab.dataframe, ("review.jsonl", "quarantine/quarantine.jsonl"), strict=True
            ):
                expected = [json.loads(line) for line in (bundle / name).read_text().splitlines()]
                assert set(frame.value["doc_id"]) == {r["doc_id"] for r in expected}
            reports = [json.loads(record.value) for record in results_tab.json]
            reports = [value for value in reports if isinstance(value, dict) and "counts" in value]
            assert reports == [json.loads((bundle / "report.json").read_text())]
            app.run(timeout=20)
