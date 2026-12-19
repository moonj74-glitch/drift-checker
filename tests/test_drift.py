from drift_checker.scan import find_dead_links, find_duplicates, scan
from drift_checker.cli import report_text


def make_home(tmp_path):
    a = tmp_path / "homeA"
    (a / "song").mkdir(parents=True)
    (a / "song" / "a.txt").write_bytes(b"same bytes")
    (a / "song" / "b.txt").write_bytes(b"same bytes")          # duplicate of a.txt
    (a / "song" / "c.txt").write_bytes(b"unique")
    (a / "song" / "NOTES - Vibe.md").write_text(
        "See `C:\\missing\\gone.txt` and [link](C:\\other\\nope.md) plus `/v1/images/generations` and `/AAA - Music Videos/`.\n",
        encoding="utf-8")
    (a / ".git" / "x").mkdir(parents=True)
    (a / ".git" / "x" / "dup.txt").write_bytes(b"same bytes")  # skipped dir
    return a


def test_duplicates_by_hash(tmp_path):
    a = make_home(tmp_path)
    dups = find_duplicates([a])
    assert len(dups) == 1 and len(dups[0]["paths"]) == 2
    assert all(".git" not in p for p in dups[0]["paths"])


def test_dead_links_found(tmp_path):
    a = make_home(tmp_path)
    dead = find_dead_links([a])
    paths = {d["missing_path"] for d in dead}
    assert "C:\\missing\\gone.txt" in paths and "C:\\other\\nope.md" in paths
    assert not any(p.startswith("/") for p in paths)  # URI fragments are not local links


def test_home_compare_stale_and_only_in(tmp_path):
    a = make_home(tmp_path)
    b = tmp_path / "homeB"
    (b / "song").mkdir(parents=True)
    (b / "song" / "a.txt").write_bytes(b"CHANGED")     # stale copy of a.txt
    (b / "song" / "c.txt").write_bytes(b"unique")     # same content
    (b / "song" / "new.txt").write_bytes(b"only in b")
    result = scan([a], home2=str(b))
    cmp_ = result["home_compare"]
    assert [s["path"] for s in cmp_["stale_copies"]] == ["song/a.txt"]
    assert set(cmp_["only_in_a"]) == {"song/b.txt", "song/NOTES - Vibe.md"}
    assert cmp_["only_in_b"] == ["song/new.txt"]


def test_report_is_notes_rule_format(tmp_path):
    a = make_home(tmp_path)
    result = scan([a])
    text = report_text(result)
    assert text.startswith("# NOTES - Drift Checker - ") and "read-only" in text.lower()
    assert "Duplicates: 1" in text and "Dead path references" in text


def test_relative_refs_resolve_against_note_not_process_cwd(tmp_path, monkeypatch):
    home = tmp_path / "home"
    notes = home / "notes"
    notes.mkdir(parents=True)
    (notes / "present.txt").write_text("beside the note", encoding="utf-8")
    note = notes / "note.md"
    note.write_text("`present.txt` and `missing.txt`", encoding="utf-8")

    cwd = tmp_path / "cwd"
    cwd.mkdir()
    # The old cwd-based code missed this note-relative dead reference.
    (cwd / "missing.txt").write_text("wrong directory", encoding="utf-8")
    monkeypatch.chdir(cwd)

    dead = find_dead_links([home])
    assert len(dead) == 1
    assert dead[0]["missing_path"] == "missing.txt"
    assert dead[0]["resolved_path"] == str(notes / "missing.txt")
    assert dead[0]["referenced_in"] == str(note)


def test_urls_with_file_suffixes_and_mailto_are_not_local_paths(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "note.md").write_text(
        "[app](https://example.com/app.min.js) "
        "[image](https://cdn.example.com/image.png) "
        "`mailto:person@example.com` `data:text/plain,hello.txt` "
        "`actual-missing.txt`",
        encoding="utf-8")
    dead = find_dead_links([home])
    assert [d["missing_path"] for d in dead] == ["actual-missing.txt"]
