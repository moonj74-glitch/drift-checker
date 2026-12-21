from drift_checker.scan import find_dead_links, find_unverified_links, find_duplicates, scan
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
    # Absolute drive paths outside the approved roots are NOT probed/flagged dead;
    # they are reported unverified instead.
    assert not any(p.startswith("C:") for p in paths)
    assert not any(p.startswith("/") for p in paths)  # URI fragments are not local links


def test_nonapproved_refs_recorded_unverified_and_never_probed(tmp_path, monkeypatch):
    from pathlib import Path
    from drift_checker.scan import find_dead_links, find_unverified_links, scan
    a = tmp_path / "homeA"
    a.mkdir()
    refs = [
        r"E:\recordings\take1.wav",
        r"\\fileserver\share\mix.txt",
        r"C:\Users\jason\OneDrive\Documents\song.md",
        "E:/forward/slash/take2.wav",
        r"C:\missing\gone.txt",
    ]
    body = "\n".join(f"see `{r}`" for r in refs) + "\n"
    (a / "note.md").write_text(body, encoding="utf-8")

    probed = []
    real_exists = Path.exists
    def spy_exists(self):
        probed.append(str(self))
        return real_exists(self)
    monkeypatch.setattr(Path, "exists", spy_exists)

    dead = find_dead_links([a])
    unv = find_unverified_links([a])
    monkeypatch.undo()

    # No probe of any non-approved reference (no E:, UNC, or OneDrive path touched).
    for pth in probed:
        low = pth.lower()
        assert not low.startswith("e:"), pth
        assert not pth.startswith("\\"), pth
        assert "onedrive" not in low, pth
    # All five refs recorded as unverified with a reason; none flagged dead.
    unv_paths = {u["path"] for u in unv}
    for r in refs:
        assert r in unv_paths, r
    assert all(u["status"] == "unverified" and u["reason"] for u in unv)
    assert dead == []
    # scan() surfaces the unverified list alongside dead links.
    result = scan([a])
    assert len(result["unverified_links"]) == len(refs) and result["dead_links"] == []


def test_approved_root_absolute_refs_still_checked(tmp_path):
    from drift_checker.scan import find_dead_links
    a = tmp_path / "homeA"
    (a / "song").mkdir(parents=True)
    (a / "song" / "exists.txt").write_text("data")
    note = a / "note.md"
    # Absolute refs INSIDE the approved scan root are still probed.
    note.write_text(f"see `{a / 'song' / 'exists.txt'}` and `{a / 'song' / 'missing.txt'}`\n")
    dead = find_dead_links([a])
    missing = {d["missing_path"] for d in dead}
    assert str(a / "song" / "missing.txt") in missing
    assert str(a / "song" / "exists.txt") not in missing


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


def test_dead_links_resolve_relative_to_note_not_cwd(tmp_path, monkeypatch):
    from drift_checker.scan import find_dead_links
    sub = tmp_path / "notes"; sub.mkdir()
    (sub / "target.txt").write_text("data")
    (sub / "note.md").write_text("see `target.txt`, [r](https://example.org/report.md), `gone.txt`\n")
    monkeypatch.chdir("/")  # CWD must not affect resolution
    dead = find_dead_links([tmp_path])
    assert [d["missing_path"] for d in dead] == ["gone.txt"]
