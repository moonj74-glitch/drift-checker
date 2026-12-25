from pathlib import Path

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
    try:
        os.symlink(outside, a / "notes" / "link")  # symlink inside root pointing outside
    except OSError as e:
        # Windows without symlink privilege (WinError 1314) or restricted FS:
        # skip gracefully; the mock test below still proves no-follow behavior.
        try:
            import pytest; pytest.skip(f"symlink creation unavailable: {e}")
        except Exception:
            print(f"SKIP symlink creation unavailable: {e}"); return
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


def test_linked_root_and_ancestors_never_traversed_mock(tmp_path, monkeypatch):
    """Synthetic metadata mock: a root that is itself a symlink must never be
    scandir'd, and _safe_probe through it must fail closed - lstat only, no follow."""
    import os, stat as statmod
    from pathlib import Path
    from drift_checker import scan as scanmod

    rootlink = tmp_path / "rootlink"          # exists on disk, but metadata mock says symlink
    rootlink.mkdir()
    target = rootlink / "secret.txt"

    scandir_calls = []
    real_scandir = os.scandir
    def spy_scandir(p):
        scandir_calls.append(str(p))
        return real_scandir(p)
    real_lstat = os.lstat
    norm = lambda q: os.path.normcase(os.path.normpath(str(q)))
    def fake_lstat(p):
        st = real_lstat(p)  # let FileNotFoundError propagate unchanged
        if norm(p) == norm(rootlink):  # normalized: Windows case-insensitive spellings
            # pretend the metadata says: symlink
            return os.stat_result((statmod.S_IFLNK | 0o777,) + st[1:])
        return st
    monkeypatch.setattr(os, "scandir", spy_scandir)
    monkeypatch.setattr(os, "lstat", fake_lstat)

    import os as _os
    norm = lambda q: _os.path.normcase(_os.path.normpath(str(q)))
    files = list(scanmod.iter_files(rootlink))
    assert files == []
    assert not any(norm(c) == norm(rootlink) or norm(c).startswith(norm(rootlink) + _os.sep) for c in scandir_calls), scandir_calls

    ok, reason = scanmod._safe_probe(target, [rootlink])
    assert ok is False and "never probed" in reason
    # normal approved directory still passes
    real = tmp_path / "realroot"; real.mkdir()
    (real / "f.txt").write_text("x")
    ok2, _ = scanmod._safe_probe(real / "f.txt", [real])
    assert ok2 is True
    # missing reference inside a real root stays probeable (reported dead, not followed)
    ok3, _ = scanmod._safe_probe(real / "missing.txt", [real])
    assert ok3 is True
    monkeypatch.undo()



def test_denied_metadata_fails_closed_never_probed(tmp_path, monkeypatch):
    """PermissionError (or any non-FileNotFoundError OSError) on lstat must fail
    closed: _safe_probe refuses, _ancestors_no_links refuses, nothing is probed."""
    import os
    from pathlib import Path
    from drift_checker import scan as scanmod

    a = tmp_path / "homeA"
    (a / "notes").mkdir(parents=True)
    (a / "notes" / "note.md").write_text("see `locked/secret.txt` and `gone.txt`\n")

    real_lstat = os.lstat
    def fake_lstat(p):
        if str(p).endswith("locked"):
            raise PermissionError(13, "Permission denied", str(p))
        return real_lstat(p)
    monkeypatch.setattr(os, "lstat", fake_lstat)

    probed = []
    real_exists = Path.exists
    def spy_exists(self):
        probed.append(str(self))
        return real_exists(self)
    monkeypatch.setattr(Path, "exists", spy_exists)

    ok, reason = scanmod._safe_probe(a / "notes" / "locked" / "secret.txt", [a])
    assert ok is False and "denied" in reason
    assert scanmod._ancestors_no_links(str(a / "notes" / "locked")) is False
    dead = scanmod.find_dead_links([a])
    unv = scanmod.find_unverified_links([a])
    monkeypatch.undo()
    assert not any("locked" in p for p in probed), probed  # never probed
    assert any("locked/secret.txt" in u["path"] for u in unv)  # recorded unverified
    # missing child semantics preserved: gone.txt is still dead
    assert any(d["missing_path"] == "gone.txt" for d in dead)


def test_validate_root_arg_and_cli_guard(tmp_path, monkeypatch):
    """CLI must validate roots (lexical absolute, existing, link-free, ancestors)
    BEFORE transcriber.approved() resolves anything; normal roots still work."""
    import os, sys, io
    from pathlib import Path
    from drift_checker import scan as scanmod
    from drift_checker import cli

    good = tmp_path / "homeA"; good.mkdir()
    missing = tmp_path / "nope"
    assert scanmod.validate_root_arg(str(good))[0] is True
    assert scanmod.validate_root_arg(str(missing))[0] is False
    assert scanmod.validate_root_arg("relative/path")[0] is False
    assert scanmod.validate_root_arg("https://example.org/x")[0] is False
    assert scanmod.validate_root_arg("\\\\server\\share")[0] is False

    # linked root refused
    link = tmp_path / "rootlink"
    try:
        os.symlink(good, link)
    except OSError:
        link = None
    if link is not None:
        assert scanmod.validate_root_arg(str(link))[0] is False

    # CLI: approved() must NOT be called when the guard refuses; must be called after for good roots
    calls = []
    real_approved = cli.t.approved
    def spy_approved(p, exists=True, folder=False):
        calls.append(str(p))
        return real_approved(p, exists=exists, folder=folder)
    monkeypatch.setattr(cli.t, "approved", spy_approved)
    err = io.StringIO(); old = sys.stderr; sys.stderr = err
    try:
        rc_missing = cli.main(["scan", "--roots", str(missing)])
        assert rc_missing == 2 and calls == [], "approved() ran before the root guard"
        assert "refusing root" in err.getvalue()
        calls.clear(); err.truncate(0); err.seek(0)
        rc_rel = cli.main(["scan", "--roots", "relative/path"])
        assert rc_rel == 2 and calls == []
        if link is not None:
            calls.clear(); err.truncate(0); err.seek(0)
            rc_link = cli.main(["scan", "--roots", str(link)])
            assert rc_link == 2 and calls == [], "approved() resolved the linked root before the guard"
        # normal root: guard passes first, then approved() runs
        calls.clear()
        rc_ok = cli.main(["scan", "--roots", str(good), "--json"])
        assert rc_ok == 0 and calls[0] == str(good)  # root passed the guard first, then approved()
    finally:
        sys.stderr = old



def test_lexical_rejects_make_zero_metadata_calls(monkeypatch):
    """Forbidden roots must be refused by PURE LEXICAL checks with ZERO lstat calls -
    no metadata access at all before the transcriber allowlist would even run."""
    import os
    from drift_checker.scan import validate_root_arg, _lexical_root_check
    calls = []
    real_lstat = os.lstat
    def spy_lstat(p):
        calls.append(str(p))
        return real_lstat(p)
    monkeypatch.setattr(os, "lstat", spy_lstat)
    forbidden = [
        r"C:\synthetic-outside-approved-home\x",
        r"//server/share",
        r"\\server\share",
        r"C:\Users\jason\OneDrive\Documents",
        r"C:\Users\jason\OneDrive - Personal\x",
        r"C:\a:b\c",
        r"D:\other-drive",
        r"C:\a\..\b",
        r"C:\a\b. ",
        r"https://example.org/x",
    ]
    for f in forbidden:
        ok, reason = validate_root_arg(f, home_prefixes=[r"C:\Users\jason\AI-Development-Team"])
        assert ok is False, f
    assert calls == [], f"lexical stage must not touch metadata, got {calls}"
    monkeypatch.undo()


def test_linked_ancestor_blocks_descendant_lstat(tmp_path, monkeypatch):
    """Fully MOCKED metadata trace (no real symlink - no WinError 1314): a linked
    ancestor must stop the component walk BEFORE any lstat of a descendant below it.
    Deterministic normcase/normpath comparison throughout."""
    import os, stat as statmod
    from drift_checker.scan import validate_root_arg
    norm = lambda q: os.path.normcase(os.path.normpath(str(q)))
    base = tmp_path / "home"
    link = base / "linked"
    child = link / "child" / "deep"

    calls = []
    def fake_lstat(p):
        np = norm(p)
        calls.append(np)
        if np == norm(link):
            return os.stat_result((statmod.S_IFLNK | 0o777,) + (0o777,) * 9)  # pretend symlink
        if np.startswith(norm(link) + os.sep):
            raise AssertionError("descendant below a link must never be lstat'ed: " + np)
        # every ancestor of tmp_path and everything inside it is a plain dir, except the link
        nt = norm(tmp_path)
        if np == nt or nt.startswith(np + os.sep) or np.startswith(nt + os.sep):
            return os.stat_result((statmod.S_IFDIR | 0o755,) + (0o755,) * 9)
        raise FileNotFoundError(np)
    monkeypatch.setattr(os, "lstat", fake_lstat)
    ok, reason = validate_root_arg(str(child))
    monkeypatch.undo()
    assert ok is False and "symlink" in reason
    assert norm(link) in calls                       # the link itself was checked
    assert not any(c.startswith(norm(link) + os.sep) for c in calls)  # nothing below it


def test_onedrive_substring_rule_zero_metadata_calls(tmp_path, monkeypatch):
    """Lexical rule aligned with transcriber: ANY case-insensitive 'onedrive'
    substring in a component is rejected (prefixed/suffixed too), with ZERO
    metadata calls. Same rule for reference classification where it would probe."""
    import os
    from pathlib import Path
    from drift_checker.scan import validate_root_arg, _classify_ref
    calls = []
    real_lstat = os.lstat
    def spy_lstat(p):
        calls.append(str(p))
        return real_lstat(p)
    monkeypatch.setattr(os, "lstat", spy_lstat)
    for comp in ["OneDrive", "onedrive-backup", "myonedrivefolder", "xONEDRIVEx"]:
        ok, _ = validate_root_arg(rf"C:\Users\jason\{comp}\docs")
        assert ok is False, comp
    assert calls == [], f"lexical stage must not touch metadata, got {calls}"
    monkeypatch.undo()
    # reference classification: a drive-path ref containing a onedrive substring is
    # unverified (never probed) even if prefixed/suffixed
    a = tmp_path / "homeA"; a.mkdir()
    note = a / "note.md"; note.write_text("x")
    for ref in [r"C:\x\myonedrive\f.txt", r"C:\x\onedrive2\f.txt", "C:/x/OneDriveX/f.txt"]:
        kind, _ = _classify_ref(ref, note, [a])
        assert kind == "unverified", ref
    # relative ref with onedrive substring in a component: unverified, never probed
    probed = []
    real_exists = Path.exists
    def spy_exists(self):
        probed.append(str(self))
        return real_exists(self)
    monkeypatch.setattr(Path, "exists", spy_exists)
    kind, _ = _classify_ref("sub/onedrive-backup/f.txt", note, [a])
    monkeypatch.setattr(Path, "exists", real_exists)
    assert kind == "unverified"
    assert not any("onedrive" in p.lower() for p in probed)


def test_safe_probe_absolute_ref_dotdot_normalized(tmp_path):
    """Absolute refs with raw dotdot: containment and probed path must be the same
    normalized path - no false approval of an escaping ref."""
    from pathlib import Path
    from drift_checker.scan import _safe_probe, _classify_ref
    a = tmp_path / "homeA"
    (a / "song").mkdir(parents=True)
    (a / "song" / "t.txt").write_text("x")
    outside = tmp_path / "outside.txt"; outside.write_text("secret")
    note = a / "song" / "note.md"; note.write_text("x")
    # absolute ref with dotdot that lexically escapes the root but whose raw form differs
    ref = str(a / "song" / ".." / ".." / "outside.txt")
    kind, val = _classify_ref(ref, note, [a])
    assert kind == "unverified", f"escaping dotdot abs ref must not be approved, got {kind}"
    ok, reason = _safe_probe(Path(ref), [a])
    assert ok is False
    # within-root dotdot absolute ref stays approved and probed path is normalized
    ref2 = str(a / "song" / ".." / "song" / "t.txt")
    kind2, val2 = _classify_ref(ref2, note, [a])
    assert kind2 == "approved_abs"
    assert str(val2) == os.path.normpath(ref2) if (os := __import__("os")) else False
    ok2, _ = _safe_probe(val2, [a])
    assert ok2 is True


# From main 4e8bde3 (note-relative fix), kept so the candidate does not lose main's guarantees.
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


def test_own_report_is_not_rescanned_as_a_note(tmp_path):
    """A second scan must not count the first report's path lists as new
    dead or unverified references (it used to go 2 -> 5 -> 6 dead links)."""
    home = tmp_path / "home"
    (home / "sub").mkdir(parents=True)
    (home / "sub" / "note.md").write_text(
        "see `gone.txt` and `../sub/also-gone.md`\n", encoding="utf-8")
    first = scan([home])
    assert len(first["dead_links"]) == 2
    (home / "NOTES - Drift Checker - 2026-01-01.md").write_text(report_text(first), encoding="utf-8")
    # the same report saved under another name (--out) is recognised too
    (home / "sub" / "my-report.md").write_text(report_text(first), encoding="utf-8")
    second = scan([home])
    assert len(second["dead_links"]) == 2
    assert second["unverified_links"] == []
    assert {d["referenced_in"] for d in second["dead_links"]} == {str(home / "sub" / "note.md")}


def test_a_chosen_folder_inside_dist_is_still_scanned(tmp_path):
    home = tmp_path / "dist" / "build" / "home"
    (home / "node_modules").mkdir(parents=True)
    for name in ("a.txt", "b.txt", "node_modules/c.txt"):
        (home / name).write_text("same words")
    (home / "note.md").write_text("see `gone.txt`")
    result = scan([home])
    assert [sorted(Path(p).name for p in d["paths"]) for d in result["duplicates"]] == [["a.txt", "b.txt"]]
    assert [d["missing_path"] for d in result["dead_links"]] == ["gone.txt"]


def test_the_same_folder_twice_is_not_a_duplicate(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.txt").write_text("only one")
    assert scan([tmp_path, tmp_path, tmp_path / "in"])["duplicates"] == []


def test_product_names_and_versions_are_not_missing_files(tmp_path):
    (tmp_path / "note.md").write_text("`Node.js` `v0.8.14` `player.save` `three.js` `engine.js` `src/thing.xyz`")
    assert [d["missing_path"] for d in scan([tmp_path])["dead_links"]] == ["engine.js", "src/thing.xyz"]


def test_a_locked_file_does_not_end_the_comparison(tmp_path, monkeypatch):
    import drift_checker.scan as scanmod
    a, b = tmp_path / "a", tmp_path / "b"
    for home in (a, b):
        home.mkdir()
        for name in ("1-locked.txt", "2-changed.txt"):
            (home / name).write_text(f"{home.name} {name}")
    real = scanmod.sha256_file

    def locked(path):
        if path.name == "1-locked.txt":
            raise PermissionError(13, "in use")
        return real(path)
    monkeypatch.setattr(scanmod, "sha256_file", locked)
    result = scan([a], home2=str(b))
    assert result["home_compare"]["unreadable"] == ["1-locked.txt"]
    assert [s["path"] for s in result["home_compare"]["stale_copies"]] == ["2-changed.txt"]
    assert "could not be read: `1-locked.txt`" in report_text(result)


def test_a_folder_that_would_not_open_is_named_and_its_files_are_not_called_missing(tmp_path, monkeypatch):
    import os
    a, b = tmp_path / "a", tmp_path / "b"
    for home in (a, b):
        (home / "deep").mkdir(parents=True)
        (home / "deep" / "two.md").write_text("same", encoding="utf-8")
    (a / "only.md").write_text("x", encoding="utf-8")
    real = os.scandir

    def scandir(d):
        if str(d) == str(b / "deep"):
            raise PermissionError(13, "denied")
        return real(d)
    monkeypatch.setattr(os, "scandir", scandir)
    result = scan([a], home2=str(b))
    assert result["home_compare"]["only_in_a"] == ["only.md"]
    assert result["home_compare"]["unreadable"] == ["deep/two.md"]
    assert result["not_opened"] == [str(b / "deep")]
    assert f"would not open: `{b / 'deep'}`" in report_text(result)


def test_names_are_matched_the_way_this_computer_matches_them(tmp_path, monkeypatch):
    import os
    a, b = tmp_path / "a", tmp_path / "b"
    for home, name in ((a, "One.md"), (b, "one.md")):
        home.mkdir()
        (home / name).write_text(str(home), encoding="utf-8")
    monkeypatch.setattr(os.path, "normcase", lambda p: str(p).lower())  # as Windows does
    cmp_ = scan([a], home2=str(b))["home_compare"]
    assert [s["path"] for s in cmp_["stale_copies"]] == ["One.md"]
    assert cmp_["only_in_a"] == [] and cmp_["only_in_b"] == []


def test_notes_are_read_however_windows_saved_them(tmp_path):
    """Notepad and PowerShell can save a note as UTF-16; read as UTF-8 it had no links at all, so it looked fine."""
    for n, (codec, head) in enumerate([("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff"), ("utf-16-le", b""), ("utf-8", b"\xef\xbb\xbf"), ("utf-8", b"")]):
        home = tmp_path / f"home{n}"
        home.mkdir()
        (home / "present.txt").write_text("x", encoding="utf-8")
        (home / "note.txt").write_bytes(head + "see `gone-song.txt` and `present.txt`\r\n".encode(codec))
        assert [d["missing_path"] for d in find_dead_links([home])] == ["gone-song.txt"], (codec, head)
    old = tmp_path / "old"
    old.mkdir()
    (old / "Caf\u00e9 list.txt").write_text("x", encoding="utf-8")
    (old / "note.txt").write_bytes("the `Caf\u00e9 list.txt` file, and `Caf\u00e9 gone.txt`".encode("cp1252"))
    assert [d["missing_path"] for d in find_dead_links([old])] == ["Caf\u00e9 gone.txt"]


def test_a_note_that_cannot_be_read_is_named(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "locked.md").write_text("see `gone.txt`", encoding="utf-8")
    real = Path.read_bytes

    def held(self):
        if self.name == "locked.md":
            raise PermissionError("in use by another program")
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", held)
    result = scan([home])
    assert result["not_read"] == [str(home / "locked.md")]
    assert "NOT CHECKED, this note could not be read" in report_text(result)


def test_a_list_cut_short_says_so(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "note.md").write_text("\n".join(f"`gone-{i}.txt`" for i in range(53)), encoding="utf-8")
    text = report_text(scan([home]))
    assert text.count("referenced in") == 50 and "- ... and 3 more, not listed here" in text
