"""Installed entry point independent of repository CWD, with no model/network."""

import subprocess
import sys
from importlib.metadata import entry_points
from pathlib import Path


def test_installed_entrypoint_independent_of_cwd(tmp_path):
    entry = next(
        entry for entry in entry_points(group="console_scripts") if entry.name == "docprep"
    )
    assert entry.value == "docprep.cli:app"
    executable = Path(sys.executable).with_name("docprep.exe")
    result = subprocess.run(
        [str(executable), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "samples" in result.stdout and "score" in result.stdout
