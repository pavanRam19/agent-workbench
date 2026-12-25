"""Optional Streamlit dashboard; run state changes occur only on this UI thread."""

import json
import queue
import time
from datetime import datetime
from pathlib import Path

import streamlit as st

from docprep.agent.scripted import ScriptedClient
from docprep.dashboard import (
    cleaned_context,
    generations,
    load_chunks,
    read_generation,
    search_chunks,
    start_run,
)
from docprep.dashboard_view import (
    LIVE_CHOICES,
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
    reached,
    recording_label,
    refused_call,
    run_history,
    run_problem,
    saved_runs,
    status_line,
    tool_catalog,
    unfinished,
)
from docprep.models import Limits, RunRequest
from docprep.output.writer import contained, read_bundle
from docprep.samples import generate_samples

SPEEDS = {"Slow": 4.0, "Normal": 2.5, "Fast": 1.2}
CATALOG = tool_catalog()
DESCRIPTIONS = {tool.name: tool.description for tool in CATALOG}
# Fixed styling only; never insert values here.
STYLE = """<style>
.block-container { padding: 3.8rem 2.5rem 1rem; }
[class*="-block1"] { border-left: 6px solid #2563eb; background: #2563eb0d; }
[class*="-block2"] { border-left: 6px solid #7c3aed; background: #7c3aed0d; }
[class*="-block3"] { border-left: 6px solid #d97706; background: #d977060d; }
[class*="-block4"] { border-left: 6px solid #059669; background: #0596690d; }
[class*="-off"] { opacity: 0.35; }
</style>"""

st.set_page_config(page_title="DocPrep agent", layout="wide")
state = st.session_state


# Model, tool and document text is untrusted: show it only with st.text, st.code or st.json.
def json_block(value):
    text = json.dumps(value, indent=2, ensure_ascii=False)
    height = 260 if text.count("\n") > 11 else "content"
    st.code(text, language="json", wrap_lines=True, height=height)


def plain(messages):
    return "\n".join(str(message.get("content") or "") for message in messages)


def block(place, view, number, title, shown):
    """One of the four fixed blocks; the key selects its colour in STYLE."""
    # Equal fixed heights keep all four blocks in one screen while recording.
    height = "content" if view == "overview" else 600
    box = place.container(border=True, key=block_key(view, number, shown), height=height)
    box.markdown(f"**{number}. {title}**")
    return box


def show_query(steps, index):
    parts = query_parts(steps, index)
    step = steps[index]
    st.markdown("**System prompt** (same in every loop)")
    st.code(plain(parts.system), language=None, wrap_lines=True, height=90)
    st.markdown("**User query**")
    st.code(plain(parts.task), language=None, wrap_lines=True)
    if index == 0:
        st.markdown("**Memory:** empty, this is the first loop")
    else:
        done = [f"{s.number} {loop_label(s)}" for s in steps[:index]]
        st.markdown("**Memory: all earlier loops**")
        st.code(" > ".join(done), language=None, wrap_lines=True)
        st.markdown(f"**New in this query: what loop {index} added**")
        st.code(added_text(steps[index - 1], parts.new), language=None, wrap_lines=True)
    with st.expander(f"All {len(step.messages)} messages sent, plus {len(CATALOG)} tools"):
        st.code(history_text(step.messages), language=None, wrap_lines=True, height=300)


def show_response(step):
    response = step.response
    if response.get("model"):
        st.text(f"{response['model']} ({response['provider']})")
    if response["content"]:
        st.text(response["content"])
    if not response["calls"]:
        st.warning("It answered with text and chose no tool.")
    for action in step.actions:
        st.markdown(f"Chooses tool `{action.call['tool']}`")
        st.text(f"Why: {action.call['why']}")
    if unfinished(step):
        st.text(f"Also chose (no result yet): {', '.join(unfinished(step))}")
    if response.get("input_tokens"):
        st.caption(f"{response['input_tokens']:,} tokens in, {response['output_tokens']:,} out")


def show_tools(step):
    if not step.actions:
        st.text("No tool ran.")
    for action in step.actions:
        name = action.call["tool"]
        st.markdown(f"DocPrep runs `{name}`")
        st.text(DESCRIPTIONS.get(name, "This tool does not exist."))
        arguments = {k: v for k, v in action.call["arguments"].items() if k != "why"}
        if arguments:
            json_block(arguments)
        else:
            st.text("Arguments: none, so it uses the whole collection.")


def show_results(step, last):
    if not step.actions:
        st.text("No tool result." if last else "The LLM is asked to use a tool.")
    for action in step.actions:
        if action.result is None:
            continue
        result = action.result["result"]
        if len(step.actions) > 1:
            st.text(f"{action.call['tool']}:")
        if action.result["failed"]:
            st.error("Error" if last else "Error: the LLM can correct this in the next loop")
        else:
            st.success("OK")
        st.text(outcome(result))
        nested = result.get("result")
        if not action.result["failed"] and isinstance(nested, dict) and nested.get("next"):
            st.text(f"Hint for the LLM: {nested['next']}")
        with st.expander("Full result"):
            json_block(result)


def show_loop(view, steps, index, shown):
    """One loop in four blocks; blocks after `shown` stay visible but dimmed and empty."""
    step, last = steps[index], index == len(steps) - 1
    columns = st.columns([1.6, 1, 1, 1.1], gap="small")
    with block(columns[0], view, 1, "SENT TO THE LLM", True):
        show_query(steps, index)
    with block(columns[1], view, 2, "LLM RESPONDS", shown >= 2):
        for switch in step.switches:
            st.text(f"{switch['provider']} attempt failed: {switch['code']}")
        if shown >= 2:
            show_response(step)
    with block(columns[2], view, 3, "TOOL RUNS", shown >= 3):
        if shown >= 3:
            show_tools(step)
    with block(columns[3], view, 4, "RESULT GOES BACK TO THE LLM", shown >= 4):
        if shown >= 4:
            show_results(step, last)


def pin(view):
    chosen = state[f"{view}_loop"]
    state[f"{view}_pinned"] = chosen - 1 if chosen else None


def show_loops(view, steps, current, shown, active):
    """Follow `current` until the viewer selects another loop in the strip."""
    pinned = state.get(f"{view}_pinned")
    if pinned is not None and pinned > current:
        pinned = state[f"{view}_pinned"] = None
    index = current if pinned is None else pinned
    state[f"{view}_loop"] = index + 1
    labels = {n: f"{n} {loop_label(steps[n - 1])}" for n in range(1, current + 2)}
    if active and shown < 4:
        # The strip must not give away blocks that are still to come.
        labels[current + 1] = f"{current + 1} now"
    title, strip, follow = st.columns([1, 8, 1.6], vertical_alignment="center")
    title.markdown(f"#### Loop {index + 1}")
    strip.pills(
        "Loops",
        list(labels),
        format_func=labels.__getitem__,
        key=f"{view}_loop",
        on_change=pin,
        args=(view,),
        label_visibility="collapsed",
    )
    if pinned is not None:
        follow.button(
            "Show newest loop",
            key=f"{view}_follow",
            on_click=set_replay,
            kwargs={f"{view}_pinned": None},
        )
    show_loop(view, steps, index, shown if index == current else 4)


def show_result(result):
    published = "Clean collection published" if result.published else "Nothing was published"
    message = (
        f"Finished: {result.outcome}. {published}: {result.document_count} documents, "
        f"{result.chunk_count} chunks, {result.quarantine_count} set aside, "
        f"{result.review_count} for human review."
    )
    if result.outcome == "done":
        st.success(message)
    else:
        st.error(message)
    if result.errors:
        st.text("Reason: " + ", ".join(error.code for error in result.errors))


def create_samples(source):
    if source.name != "inputs":
        st.error('The input folder must end in "inputs" to create samples there.')
        return
    try:
        generate_samples(source.parent)
    except ValueError as error:
        st.error(str(error))
    except OSError:
        st.error("The sample folder could not be written.")
    else:
        st.rerun()


def drain():
    """Move worker events into page state; True when the run has ended."""
    alive = state.worker.is_alive()
    while True:
        try:
            event = state.queue.get_nowait()
        except queue.Empty:
            return "result" in state or not alive
        if event.kind == "progress":
            state.events.append(event.value)
        else:
            state.result = event.value


def set_replay(**values):
    for name, value in values.items():
        state[name] = value


def next_block():
    """Read the position on click: playback moves on without re-rendering the buttons."""
    ahead = min(len(state.replay_frames), state.visible + 1)
    set_replay(playing=False, visible=ahead, replay_pinned=None)


def load_replay(run):
    steps = group_steps(run.events)
    set_replay(replay=run, replay_steps=steps, replay_frames=frames(steps))
    set_replay(visible=0, playing=False, ticked=0.0, replay_pinned=None)


def open_replay(run):
    load_replay(run)
    state.page_tab = "Replay"


st.html(STYLE)
overview_tab, run_tab, replay_tab, history_tab, tools_tab, results_tab = st.tabs(
    ["Overview", "Agent run", "Replay", "History", "Tools", "Results"],
    key="page_tab",
    on_change="rerun",
)

with overview_tab:
    facts = overview()
    st.header("DocPrep agent")
    st.markdown(
        "**DocPrep turns a folder of messy documents into a clean, searchable collection.** "
        "An LLM decides each step and calls tools. The tools do the work and enforce the rules."
    )
    st.subheader("What happens to the documents")
    for column, (number, stage) in zip(
        st.columns(len(facts.stages)), enumerate(facts.stages, 1), strict=True
    ):
        with column.container(border=True, height=290):
            st.markdown(f"**{number}. {stage.title}**")
            st.markdown(stage.text)
            st.markdown(" ".join(f"`{name}`" for name in stage.tools))
    loop, setup = st.columns([1.3, 1], gap="large")
    with loop:
        st.subheader("How the LLM works: one loop per tool")
        for column, (number, title, text) in zip(
            st.columns(4),
            (
                (1, "SENT TO THE LLM", "System prompt, user query and everything so far"),
                (2, "LLM RESPONDS", "Picks one tool and says why"),
                (3, "TOOL RUNS", "DocPrep checks the call and runs it"),
                (4, "RESULT GOES BACK", "Added to the next query, then the loop repeats"),
            ),
            strict=True,
        ):
            block(column, "overview", number, title, True).markdown(text)
        st.markdown("The loop ends when the LLM calls `finish` and nothing is left to do.")
    with setup:
        st.subheader("Which LLM answers")
        first, fallback = st.columns(2)
        first.markdown("**First: OpenRouter, free models**")
        models = "\n".join(f"{n}. {m}" for n, m in enumerate(facts.first_models, 1))
        first.code(models, language=None, wrap_lines=True)
        fallback.markdown("**Fallback: Groq, free tier**")
        fallback.code(facts.fallback_model, language=None, wrap_lines=True)

with run_tab:
    busy = "queue" in state
    fields = st.columns([1.3, 1.6, 1.2, 0.9, 0.7], vertical_alignment="bottom")
    driver = fields[0].selectbox("Who drives the agent", [*LIVE_CHOICES, OFFLINE])
    choice = LIVE_CHOICES.get(driver)
    source = fields[1].text_input("Input folder", "outputs/samples-dashboard/inputs")
    output = fields[2].text_input("Output folder", "outputs/dashboard")
    with fields[3].popover("More options"):
        key_file = st.text_input("Key file", ".env")
        preset = st.selectbox("Chunk preset", ["standard", "small", "large"])
        max_requests = st.number_input("Maximum requests", 1, 30, 30)
        raw = st.checkbox("Copy sensitive raw quarantine originals")
    started = fields[4].button("Run agent", type="primary", disabled=busy)
    if not Path(source).is_dir() and st.button("Create sample documents"):
        create_samples(Path(source))
    # Switching tabs reruns the page, so messages are kept in state rather than shown once.
    if started:
        state.refused = run_problem(Path(source)) is not None
        if not state.refused:
            request = RunRequest(
                task="Prepare this collection",
                input_dir=Path(source),
                output_dir=Path(output),
                profile=choice.profile if choice else None,
                fallback_profiles=list(choice.fallbacks) if choice else [],
                chunk_preset=preset,
                # Picking a live provider and selecting Run is the hosted permission. The
                # account owner has confirmed that this Groq account is on the free tier.
                allow_hosted=choice is not None,
                confirm_groq_free_tier=choice is not None,
                env_file=Path(key_file) if choice and key_file else None,
                copy_raw_quarantine=raw,
                limits=Limits(max_requests=int(max_requests)),
            )
            state.pop("result", None)
            set_replay(events=[], driver=driver, run_pinned=None)
            state.queue, state.worker = start_run(
                request, client=None if choice else ScriptedClient()
            )
            st.rerun()
    if state.get("refused") and (problem := run_problem(Path(source))):
        st.error(problem)

    @st.fragment(run_every=1.0 if busy else None)
    def monitor():
        if "queue" in state and drain():
            del state["queue"]
            state.unpublished = None
            st.rerun()
        if "driver" not in state:
            return
        if "queue" in state:
            st.info("Now: " + status_line(state.events))
        elif "result" in state:
            show_result(state.result)
        else:
            st.error("The run stopped unexpectedly.")
        steps = group_steps(state.events)
        if steps:
            # Tools take milliseconds, so the newest query is almost always unanswered.
            answered = [i for i, step in enumerate(steps) if step.response]
            current = answered[-1] if answered and "queue" in state else len(steps) - 1
            show_loops("run", steps, current, reached(steps[current]), "queue" in state)

    monitor()

# Runs before the Replay block, which plays the recordings found here.
with history_tab:
    root = Path(st.text_input("Runs folder", "outputs"))
    runs, unreadable = saved_runs(root)
    history = run_history(root, runs)
    if unreadable:
        st.caption(f"{unreadable} recordings could not be read.")
    if history:
        st.dataframe(
            [
                {
                    "Started": f"{run.started:%d %b %Y %H:%M}",
                    "Folder": run.folder,
                    "LLM": run.llm,
                    "Result": run.result,
                    "Documents": run.documents,
                    "Requests": run.requests,
                    "Tool calls": run.tool_calls,
                    "Tool errors": run.errors,
                    "Duration": f"{run.seconds // 60} min {run.seconds % 60} s",
                }
                for run in history
            ],
            hide_index=True,
        )
        picked = st.selectbox(
            "Run details",
            range(len(history)),
            format_func=lambda i: (
                f"{history[i].started:%d %b %H:%M:%S}, {history[i].folder}, {history[i].result}"
            ),
        )
        replay = history[picked].replay
        if replay:
            st.button("Open in Replay", on_click=open_replay, args=(replay,))
        else:
            st.text("There is no readable recording, so this run cannot be replayed.")
        st.dataframe(log_rows(history[picked]), hide_index=True)
    else:
        st.info("No runs in this folder yet.")

with replay_tab:
    bar = st.container(horizontal=True, vertical_alignment="center")
    with bar.popover("Choose run"):

        def run_name(index):
            run = runs[index]
            when = datetime.fromtimestamp(run.modified).strftime("%d %b %H:%M")
            title, detail = recording_label(run.saved)
            who = detail if title.endswith("real run") else "offline demo"
            return f"{when}, {who}, {len(run.saved.events)} tool calls, {run.saved.outcome}"

        if runs:
            chosen = st.selectbox("Saved run", range(len(runs)), format_func=run_name)
            if st.button("Load run"):
                load_replay(runs[chosen])
        else:
            st.info("No saved runs in this folder yet.")
        speed = st.selectbox("Speed", list(SPEEDS), index=1)
    if "replay" in state:
        count = len(state.replay_frames)
        ended = state.visible >= count
        follow = {"replay_pinned": None}
        for label, action, values, disabled in (
            (
                "Play",
                set_replay,
                {"playing": True, "ticked": 0.0, **follow},
                state.playing or ended,
            ),
            ("Pause", set_replay, {"playing": False}, not state.playing),
            ("Next block", next_block, {}, ended),
            ("Restart", set_replay, {"playing": False, "visible": 0, **follow}, False),
            ("Show all", set_replay, {"playing": False, "visible": count, **follow}, ended),
        ):
            bar.button(label, on_click=action, kwargs=values, disabled=disabled)
        title, detail = recording_label(state.replay.saved)
        bar.markdown(f":orange-background[**{title}**]")
        bar.text(detail)

        @st.fragment(run_every=SPEEDS[speed] if state.playing else None)
        def player():
            recording = state.replay
            # A full page rerun can arrive between ticks; it must not skip ahead.
            if state.playing and time.monotonic() - state.ticked >= SPEEDS[speed] * 0.8:
                state.ticked = time.monotonic()
                state.visible = min(count, state.visible + 1)
                if state.visible >= count:
                    state.playing = False
                    st.rerun()
            if state.visible >= count:
                show_result(recording.saved.result)
            if state.visible:
                current, shown = state.replay_frames[state.visible - 1]
                show_loops("replay", state.replay_steps, current, shown, state.visible < count)

        player()

with tools_tab:
    st.caption(f"{len(CATALOG)} custom tools, exactly as described to the LLM.")
    st.subheader("Error messages")
    names = [tool.name for tool in CATALOG]
    target = st.selectbox("Tool", names, index=names.index("resolve_duplicate"))
    if st.button("Send a call with missing fields"):
        state.refused_tool = target
    if state.get("refused_tool") == target:
        st.error("The tool did not run. This is what the LLM receives:")
        json_block(refused_call(target))
    st.subheader("Tool definitions")
    for tool in CATALOG:
        with st.expander(f"{tool.name}: {tool.description}"):
            st.table(tool.parameters)
            st.json(tool.schema, expanded=False)

with results_tab:
    folder = st.text_input("Results folder", output)
    if st.button("Read current bundle"):
        state.unpublished = None
        try:
            bundle = read_bundle(Path(folder))
            state.generations = generations(Path(folder))
            state.bundle = str(bundle)
            state.chunks = load_chunks(bundle)
        except (ValueError, OSError):
            state.unpublished = folder
    if state.get("unpublished") == folder:
        st.error("No valid current publication")
    if "generations" in state:
        selected = st.selectbox("Saved committed generation", state.generations)
        try:
            bundle = read_generation(Path(folder), selected)
            if str(bundle) != state.get("bundle"):
                state.bundle = str(bundle)
                state.chunks = load_chunks(bundle)
            st.json(json.loads(contained(bundle, "report.json").read_text(encoding="utf-8")))
            for name in ("review.jsonl", "quarantine/quarantine.jsonl"):
                lines = contained(bundle, name).read_text(encoding="utf-8").splitlines()
                st.dataframe([json.loads(line) for line in lines])
        except (ValueError, OSError):
            st.error("Invalid saved generation")
    query = st.text_input("Search source-only chunks")
    page = int(st.number_input("Chunk page (zero based)", min_value=0, value=0, step=1))
    matches, total = search_chunks(state.get("chunks", []), query, page)
    st.caption(f"{total} matches; page {page}; 25 per page")
    for number, chunk in enumerate(matches, page * 25 + 1):
        with st.expander(f"Match {number}"):
            st.text(chunk.id)
            st.text(chunk.text)
            st.json(chunk.source.model_dump(mode="json"))
            if "bundle" in state:
                try:
                    st.text(cleaned_context(Path(state.bundle), chunk))
                except (ValueError, OSError):
                    st.error("Invalid cleaned context")
