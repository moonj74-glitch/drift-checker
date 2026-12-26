"""The four faults a full code check found on 2026-12-26. Made-up notes only."""
import pytest

from drift_checker import scan as scan_mod
from drift_checker.cli import report_text
from drift_checker.scan import find_dead_links, find_unverified_links, scan


def dead(tmp_path, words):
    (tmp_path / "note.md").write_text(words, "utf-8")
    return [d["missing_path"] for d in find_dead_links([tmp_path])]


@pytest.mark.parametrize("words", ["Run `git` before `docs/setup.md`.", "``git`` then `docs/setup.md`", "``docs/setup.md``", "`` `docs/setup.md` ``"])
def test_a_short_word_in_code_does_not_hide_the_next_path(tmp_path, words):
    assert dead(tmp_path, words) == ["docs/setup.md"]


def test_an_encoded_link_that_works_is_not_dead(tmp_path):
    (tmp_path / "My Notes.md").write_text("x", "utf-8")
    (tmp_path / "Café.md").write_text("x", "utf-8")
    assert dead(tmp_path, "[a](My%20Notes.md) [b](Caf%C3%A9.md) [c](Not%20Here.md) [d](a%00b.md)") == ["Not Here.md"]


def test_a_link_to_a_heading_is_checked_as_its_file(tmp_path):
    (tmp_path / "here.md").write_text("x", "utf-8")
    here = (tmp_path / "here.md").as_posix()
    words = f"[a](docs/gone.md#install) [b](here.md#install) [c](<none>) [d](#install) [e]({here}#install) [f](gone.md#x)"
    assert dead(tmp_path, words) == ["docs/gone.md", "gone.md"]


def test_a_number_sign_in_a_folder_name_is_part_of_the_path(tmp_path):
    assert dead(tmp_path, "[a](C#/plan.md) [b](notes/C#/gone.md#top) [c](docs/x.md#a#b)") == ["C#/plan.md", "notes/C#/gone.md", "docs/x.md"]


def test_a_number_sign_in_a_file_name_is_part_of_the_name(tmp_path):
    (tmp_path / "Take #2.md").write_text("words", "utf-8")
    words = "[a](notes/C# basics.md) [b](Issue #12.md) [c](Take%20%232.md) [d](notes/C# basics.md#top) [e](#12.md)"
    assert sorted(set(dead(tmp_path, words))) == ["Issue #12.md", "notes/C# basics.md"]


def test_an_encoded_network_path_is_still_never_probed(tmp_path):
    assert dead(tmp_path, "[a](%5C%5Cserver%5Cshare%5Ca.md)") == []
    assert [u["path"] for u in find_unverified_links([tmp_path])] == ["\\\\server\\share\\a.md"]


def test_files_left_out_of_the_duplicate_check_are_named(tmp_path, monkeypatch):
    for name in "a.bin", "b.bin":
        (tmp_path / name).write_bytes(b"0123456789")
    monkeypatch.setattr(scan_mod, "MAX_HASH_BYTES", 1)
    text = report_text(scan([tmp_path]))
    assert all(any("NOT CHECKED" in line and name in line for line in text.splitlines()) for name in ("a.bin", "b.bin"))


def test_a_heading_with_a_slash_is_still_a_heading(tmp_path):
    assert dead(tmp_path, "[a](docs/gone.md#install/linux) [b](#section/example.md)") == ["docs/gone.md"]


def test_a_space_that_belongs_to_the_name_is_kept(tmp_path):
    (tmp_path / " Draft.md").write_text("words", "utf-8")
    assert dead(tmp_path, "[a](%20Draft.md) [b]( %20Draft.md )") == []


def test_a_short_name_with_spaces_round_it_is_checked(tmp_path):
    assert dead(tmp_path, "See ` a.md ` first.") == ["a.md"]
