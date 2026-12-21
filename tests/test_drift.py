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


def test_relative_refs_escaping_root_never_probed(tmp_path, monkeypatch):
    from pathlib import Path
    from drift_checker.scan import find_dead_links, find_unverified_links
    a = tmp_path / "homeA"
    (a / "notes").mkdir(parents=True)
    (a / "song").mkdir()
    (a / "song" / "target.txt").write_text("data")
    refs = [
        r"..\..\OneDrive\synthetic-only.txt",   # OneDrive via .. escape
        r"..\..\outside.txt",                    # escapes the scan root
        r"..\song\target.txt",                    # legitimately within root via ..
    ]
    (a / "notes" / "note.md").write_text("\n".join(f"see `{r}`" for r in refs) + "\n")

    probed = []
    real_exists = Path.exists
    def spy_exists(self):
        probed.append(str(self))
        return real_exists(self)  # spy only; forbidden refs must never reach this call
    monkeypatch.setattr(Path, "exists", spy_exists)
    dead = find_dead_links([a])
    unv = find_unverified_links([a])
    monkeypatch.undo()

    for pth in probed:
        low = pth.lower().replace("\\", "/")
        assert "onedrive" not in low, pth
        assert not low.startswith("/tmp") or str(a).lower().replace("\\", "/") in low or low.startswith(str(tmp_path).lower().replace("\\", "/")), pth
        # every probe must stay inside the approved root
        assert low.startswith(str(a).lower().replace("\\", "/") + "/"), pth
    unv_paths = {u["path"] for u in unv}
    assert r"..\..\OneDrive\synthetic-only.txt" in unv_paths
    assert r"..\..\outside.txt" in unv_paths
    # within-root ../ ref is probed and NOT dead (target exists), not unverified
    assert r"..\song\target.txt" not in unv_paths
    assert dead == []


def test_relative_missing_within_root_still_dead(tmp_path):
    from drift_checker.scan import find_dead_links
    a = tmp_path / "homeA"
    (a / "notes").mkdir(parents=True)
    (a / "notes" / "note.md").write_text("see `..\\gone.txt`\n")
    dead = find_dead_links([a])
    assert [d["missing_path"] for d in dead] == [r"..\gone.txt"]


def test_reparse_points_never_traversed_or_probed(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    from drift_checker.scan import iter_files, find_dead_links, find_unverified_links, scan
    a = tmp_path / "homeA"
    outside = tmp_path / "outside"
    (a / "notes").mkdir(parents=True)
    outside.mkdir()
    (outside / "secret.txt").write_text("do not read")
    (a / "real.txt").write_text("normal")
    os.symlink(outside, a / "notes" / "link")  # symlink inside root pointing outside
    (a / "notes" / "note.md").write_text(
        "see `link/secret.txt`, `real.txt`, `missing.txt`, `..\\song\\target.txt`\n")
    (a / "song").mkdir()
    (a / "song" / "target.txt").write_text("data")

    probed = []
    real_exists = Path.exists
    def spy_exists(self):
        probed.append(str(self))
        return real_exists(self)
    monkeypatch.setattr(Path, "exists", spy_exists)
    files = [str(p) for p in iter_files(a)]
    dead = find_dead_links([a])
    unv = find_unverified_links([a])
    monkeypatch.undo()

    # Traversal never descended into the symlink: secret.txt never listed/read.
    assert not any("link" in f or "secret" in f for f in files), files
    assert any(f.endswith("real.txt") for f in files)
    # No exists() probe through the reparse point.
    assert not any("link" in p for p in probed), probed
    # link/secret.txt is unverified, never dead; real.txt probed and fine;
    # missing.txt dead; within-root ../ still probed and fine.
    unv_paths = {u["path"] for u in unv}
    assert "link/secret.txt" in unv_paths
    dead_paths = {d["missing_path"] for d in dead}
    assert "missing.txt" in dead_paths
    assert "link/secret.txt" not in dead_paths
    assert r"..\song\target.txt" not in dead_paths and r"..\song\target.txt" not in unv_paths
    result = scan([a])
    assert any("link/secret.txt" in u["path"] for u in result["unverified_links"])
