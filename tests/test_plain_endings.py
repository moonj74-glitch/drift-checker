"""A wrong name, folder or file must end in one plain sentence, never a traceback.
Vibe Computer Code found the walls of code by hand on Windows (VCC-SUITE-03, 2026-12-25).

Written by Claude (claude-opus-5-6)."""
from pathlib import Path

import pytest

from drift_checker import cli


def strict(p, exists=False, folder=False, **_):
    """The shared path rule, as it behaves on Jason's computer."""
    q = Path(p).resolve(strict=exists)
    if not exists and q.exists() and not folder:
        raise ValueError("Output already exists; use --resume only for an existing job.")
    return q


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.setattr(cli.t, "approved", strict)


def stopped(capsys, args):
    code = cli.run([str(a) for a in args])
    said = capsys.readouterr().err.strip()
    assert code == 2 and said.startswith("drift-checker stopped: ") and "\n" not in said and "Traceback" not in said, said
    return said


def test_a_report_already_there_or_nowhere_to_go_stops_before_the_scan(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "validate_root_arg", lambda r, h: (True, ""))
    monkeypatch.setattr(cli, "scan", lambda *a, **k: pytest.fail("the slow part ran first"))
    old = tmp_path / "old.md"
    old.write_text("keep me")
    assert "already exists" in stopped(capsys, ["scan", "--roots", tmp_path, "--out", old])
    assert old.read_text() == "keep me"
    assert "cannot find" in stopped(capsys, ["scan", "--roots", tmp_path, "--out", tmp_path / "none" / "n.md"])


def test_a_missing_root(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "validate_root_arg", lambda r, h: (True, ""))
    assert "cannot find" in stopped(capsys, ["scan", "--roots", tmp_path / "none"])
