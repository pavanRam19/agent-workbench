"""Scan errors remain source records without corrupting readable collection identity."""

from pathlib import Path

from docprep.scan import scan


def test_empty_unreadable_unsupported_do_not_abort_collection(tmp_path, monkeypatch):
    (tmp_path / "empty.txt").write_bytes(b"")
    (tmp_path / "private.txt").write_bytes(b"synthetic")
    (tmp_path / "unsupported.csv").write_bytes(b"one,two")
    (tmp_path / "good.txt").write_bytes(b"readable")
    original = Path.open

    def fail(path, *args, **kwargs):
        if path.name == "private.txt":
            raise PermissionError("synthetic denial")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail)
    records = scan(tmp_path)
    reasons = {r.document.path.name: r.issue for r in records}
    assert reasons == {
        "empty.txt": "empty",
        "private.txt": "unreadable",
        "unsupported.csv": "unsupported",
        "good.txt": None,
    }
