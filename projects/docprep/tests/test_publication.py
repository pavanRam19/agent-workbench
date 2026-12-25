"""Filesystem failure injection around the actual publication commit point."""

import json
from pathlib import Path

import pytest

from docprep.config import Settings
from docprep.errors import ProvenanceError, RunRefusedError
from docprep.output.writer import disjoint, publish, read_bundle, writer_lock
from docprep.workspace import Workspace


def ready(source):
    workspace = Workspace(source, Settings())
    workspace.scan()
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    workspace.check()
    workspace.chunk()
    return workspace


def test_changed_source_prevents_publication(tmp_path):
    source, output = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    (source / "a.txt").write_text("Guide words " * 100, encoding="utf-8")
    workspace = ready(source)
    (source / "a.txt").write_text("Changed source", encoding="utf-8")
    with writer_lock(output), pytest.raises(ProvenanceError, match="source_changed"):
        publish(workspace, output, "run")
    assert not (output / "current.json").exists()


@pytest.mark.parametrize("boundary", ["staging", "rename", "pointer"])
def test_precommit_failure_preserves_previous_success(tmp_path, monkeypatch, boundary):
    source, output = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    (source / "a.txt").write_text("Guide words " * 100, encoding="utf-8")
    with writer_lock(output):
        previous = publish(ready(source), output, "previous")
    original_write, original_rename, original_replace = Path.write_text, Path.rename, Path.replace

    def fail_write(path, *args, **kwargs):
        if boundary == "staging" and path.name == "report.json":
            raise OSError("synthetic failure")
        return original_write(path, *args, **kwargs)

    def fail_rename(path, *args, **kwargs):
        if boundary == "rename":
            raise OSError("synthetic failure")
        return original_rename(path, *args, **kwargs)

    def fail_replace(path, *args, **kwargs):
        if boundary == "pointer":
            raise OSError("synthetic failure")
        return original_replace(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_write)
    monkeypatch.setattr(Path, "rename", fail_rename)
    monkeypatch.setattr(Path, "replace", fail_replace)
    workspace = ready(source)
    with writer_lock(output), pytest.raises(OSError):
        publish(workspace, output, "next")
    assert read_bundle(output) == previous
    assert workspace.bundle is None


def test_reader_uses_one_generation(tmp_path):
    source, output = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    with writer_lock(output):
        first = publish(ready(source), output, "first")
        resolved = read_bundle(output)
        publish(ready(source), output, "second")
    assert resolved == first
    assert json.loads((resolved / "report.json").read_text())["run_id"] == "first"


@pytest.mark.parametrize(
    "pointer",
    [
        {},
        {"schema_version": 1, "run_id": "a", "bundle": "exports/../a"},
        {"schema_version": True, "run_id": "a", "bundle": "exports/a"},
        {"schema_version": 1, "run_id": 2, "bundle": "exports/2"},
        {"schema_version": 1, "run_id": "a", "bundle": "exports/b"},
    ],
)
def test_untrusted_pointer_is_refused(tmp_path, pointer):
    (tmp_path / "current.json").write_text(json.dumps(pointer), encoding="utf-8")
    with pytest.raises(ValueError):
        read_bundle(tmp_path)


def test_originals_immutable_and_raw_copy_opt_in(tmp_path):
    source, output = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    raw = b"synthetic@example.test"
    (source / "short.txt").write_bytes(raw)
    with writer_lock(output):
        first = publish(ready(source), output, "first")
        second = publish(ready(source), output, "second", copy_raw=True)
    assert (source / "short.txt").read_bytes() == raw
    assert len(list((first / "quarantine").iterdir())) == 1
    copies = list((second / "quarantine").glob("*.txt"))
    assert len(copies) == 1 and copies[0].read_bytes() == raw


def test_same_output_concurrent_writer_refused(tmp_path):
    with writer_lock(tmp_path), pytest.raises(RunRefusedError), writer_lock(tmp_path):
        pass


def test_directory_alias_and_both_direction_overlap_refused(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    for output in (source, source / "child", tmp_path):
        with pytest.raises(RunRefusedError):
            disjoint(source, output)
