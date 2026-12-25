"""Stage gates, repeat safety and nontransitive duplicate ownership."""

import pytest

from docprep.config import Settings
from docprep.models import Stage
from docprep.workspace import Workspace


def make_workspace(tmp_path, texts):
    for name, text in texts.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    workspace = Workspace(tmp_path, Settings())
    workspace.scan()
    return workspace


def test_prerequisites_and_reparse_invalidation(tmp_path):
    workspace = make_workspace(tmp_path, {"a.txt": "safety guide " * 100})
    with pytest.raises(ValueError):
        workspace.chunk()
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    workspace.check()
    workspace.chunk()
    item = workspace.active()[0]
    assert not workspace.missing()
    workspace.published_version = workspace.version
    workspace.parse([item.document.doc_id])
    assert item.document.stages == {Stage.parsed}
    assert not item.chunks and item.document.metadata is None
    assert workspace.published_version != workspace.version


def test_invalidated_duplicate_decision_restores_source(tmp_path):
    workspace = make_workspace(
        tmp_path, {"a.txt": "safety guide " * 100, "b.txt": "safety guide " * 100}
    )
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    assert len(workspace.active()) == 1
    group = next(iter(workspace.groups.values()))
    workspace.parse([group.keeper])
    assert len(workspace.active()) == 2
    assert not workspace.groups
    assert not any(f.kind == "duplicate" for f in workspace.findings)


def test_near_drop_requires_inspection_and_keeper_match(tmp_path):
    text = " ".join(f"word{i}" for i in range(100))
    workspace = make_workspace(tmp_path, {"a.txt": text, "b.txt": text + " appendix"})
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    group = next(iter(workspace.groups.values()))
    with pytest.raises(ValueError, match="inspect"):
        workspace.resolve_duplicate(group.id, group.keeper)
    with pytest.raises(ValueError, match="resolve_duplicate"):
        workspace.quarantine_document(group.members[0], "duplicate")
    workspace.inspect(group_id=group.id)
    workspace.resolve_duplicate(group.id, group.keeper)
    workspace.resolve_duplicate(group.id, group.keeper)
    assert len(workspace.active()) == 1
    assert len(workspace.quarantine) == 1


def test_borderline_review_retention_and_source_merge(tmp_path):
    words = [f"word{i}" for i in range(180)]
    workspace = make_workspace(
        tmp_path, {"a.txt": " ".join(words), "b.txt": " ".join(words[:160] + ["extra"] * 20)}
    )
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    assert workspace.reviews and len(workspace.active()) == 2
    workspace.check()
    workspace.chunk()
    assert not workspace.missing()


def test_secret_redacted_flagged_not_quarantined_and_repeat_safe(tmp_path):
    workspace = make_workspace(
        tmp_path, {"a.txt": "guide words " * 100 + " jane@example.test sk-abcdefghijklmnopqrstuv"}
    )
    workspace.parse()
    workspace.clean()
    original = workspace.active()[0].dedupe_text
    workspace.find_duplicates()
    workspace.check()
    workspace.clean()
    workspace.check()
    item = workspace.active()[0]
    assert item.mapped
    assert item.dedupe_text == original
    assert "[SECRET]" in item.mapped.text and "[EMAIL]" in item.mapped.text
    assert not workspace.quarantine
    assert len(workspace.findings) == 2


def test_quarantine_cannot_hide_unprocessed_valid_source(tmp_path):
    workspace = make_workspace(tmp_path, {"a.txt": "valid guide " * 100})
    key = next(iter(workspace.items))
    with pytest.raises(ValueError):
        workspace.quarantine_document(key, "unsupported")


def test_three_exact_copies_merge_all_originals(tmp_path):
    workspace = make_workspace(
        tmp_path, dict.fromkeys(("a.txt", "b.txt", "c.txt"), "safety guide " * 100)
    )
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    workspace.check()
    workspace.chunk()
    assert len(workspace.active()) == 1
    meta = workspace.active()[0].document.metadata
    assert meta and len(meta.represented_sources) == 2


def test_similarity_chain_does_not_drop_distinct_member(tmp_path):
    words = [f"word{i}" for i in range(180)]
    texts = {
        "a.txt": " ".join(words),
        "b.txt": " ".join(words[:174] + ["extra"] * 6),
        "c.txt": " ".join(words[:166] + ["extra"] * 14),
    }
    workspace = make_workspace(tmp_path, texts)
    workspace.parse()
    workspace.clean()
    workspace.find_duplicates()
    # No uninspected near member is ever automatically dropped by a chain.
    assert len(workspace.active()) == 3 and workspace.reviews
    for group in list(workspace.groups.values()):
        workspace.inspect(group_id=group.id)
        if group.score < 0.90:
            with pytest.raises(ValueError, match="below near"):
                workspace.resolve_duplicate(group.id, group.keeper)


def test_unknown_ids_and_invalid_preset_do_not_mark_completion(tmp_path):
    workspace = make_workspace(tmp_path, {"a.txt": "safety guide " * 100})
    with pytest.raises(ValueError, match="unknown"):
        workspace.parse(["unknown"])
    with pytest.raises(ValueError, match="preset"):
        workspace.chunk(preset="made-up")
    assert Stage.chunked not in workspace.active()[0].document.stages


def test_agent_presets_selectable_and_explicit_policy_pinned(tmp_path):
    from docprep.config import ChunkPreset, load_settings  # noqa: PLC0415 - focused contract

    settings = load_settings()
    assert not settings.chunking_pinned
    pinned = load_settings(overrides={"chunking": {"target_tokens": 200}})
    assert pinned.chunking_pinned and pinned.chunking.target_tokens == 200
    assert Settings(chunking=ChunkPreset(target_tokens=200)).chunking_pinned
