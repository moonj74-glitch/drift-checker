"""Read-only drift scans. Hashing is streamed; nothing is modified or deleted."""
from __future__ import annotations

import hashlib
import os
import re
import stat as _stat
from pathlib import Path
from urllib.parse import unquote

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
MAX_HASH_BYTES = 2 * 1024**3  # skip files over 2 GB for hashing
# A name with no folder in it is only taken for a file when it ends like one ("v1.2.3" does not), and product names never are.
FILE_TYPES = set(".md .txt .pdf .docx .doc .rtf .odt .xlsx .csv .json .html .htm .css .js .cjs .mjs .ts .tsx .py .ps1 .bat .sh .toml .yaml .yml "
                 ".xml .ini .log .zip .epub .mp3 .wav .flac .m4a .mp4 .mov .mkv .png .jpg .jpeg .webp .gif .svg .srt .vtt .lrc".split())
PRODUCT_NAMES = {"node.js", "next.js", "vue.js", "three.js", "react.js", "express.js", "p5.js", "d3.js"}
PATH_PAT = re.compile(r"(?:(?<!`)(?P<ticks>`+)(?P<code>[^`\n]+)(?P=ticks)(?!`)|\[[^\]]*\]\((?P<link>[^)\n]{5,260})\))")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_reparse(st) -> bool:
    """True for symlinks and (on Windows) any reparse point: junctions, mount
    points, OneDrive placeholders. Uses lstat-style metadata only."""
    if _stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", None)
    if attrs is not None and attrs & getattr(_stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        return True
    return False


def _ancestors_no_links(path_str: str) -> bool:
    """True only if EVERY component from the filesystem root down to path_str
    (inclusive) is free of symlinks/reparse points. lstat only - never stat,
    never follows. Missing intermediate components are fine (nothing to follow)."""
    norm = os.path.normpath(path_str)
    anchor, rest = os.path.splitdrive(norm)
    if anchor:
        cur = anchor + os.sep          # Windows drive anchor, e.g. C:\
    elif norm.startswith(os.sep):
        cur = os.sep                  # POSIX absolute root
    else:
        cur = ""                      # relative path: walk components from CWD
    parts = [c for c in rest.split(os.sep) if c]
    for comp in parts:
        cur = cur + comp if not cur.endswith(os.sep) else cur + comp
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return True  # genuinely absent: nothing there to follow
        except OSError:
            return False  # denied/unreadable metadata: fail closed, never followed
        if _is_reparse(st):
            return False
        cur = cur + os.sep
    return True


def _lexical_root_check(raw, home_prefixes=()) -> tuple:
    r"""Pure STRING validation of a root argument. Makes ZERO metadata calls
    (no lstat/stat/resolve/probe). On Windows the drive-letter form only: C:\ or
    C:/, no other drive, no extra colons. No URLs, no UNC (backslash or
    forward-slash), no OneDrive component (any variant), no dotdot component, no
    trailing space/dot component, and - when the transcriber home root(s) are
    known - the path must be inside one of them. Returns (ok, reason)."""
    p = str(raw)
    if "://" in p or p.startswith("//") or p.startswith("\\\\"):
        return False, "network/URL path is not a local root"
    if os.name == "nt":
        m = re.match(r"^([A-Za-z]):[\\/]", p)
        if not m:
            return False, "root must be an absolute drive path (C:\\... or C:/...)"
        if m.group(1).upper() != "C":
            return False, "only the C: drive is an allowed root"
        if p.count(":") != 1:
            return False, "extra colon in path"
    elif not p.startswith("/"):
        return False, "root must be an absolute local path"
    raw_parts = [c for c in p.replace("/", "\\").split("\\") if c and c != ":"]
    for c in raw_parts:
        if c == "..":
            return False, "dotdot component"
        if c != c.rstrip(" ."):
            return False, "trailing space or dot in a path component"
        if "onedrive" in c.lower():
            return False, "OneDrive-synced path (component matches)"  # substring rule, same as transcriber
    if home_prefixes:
        np = _norm(p)
        homes = [h for h in home_prefixes if h]
        if homes and not any(np == _norm(str(h)) or np.startswith(_norm(str(h)) + os.sep) for h in homes):
            return False, "outside the allowed home root"
    return True, None


def _component_guard(path_str: str) -> tuple:
    """lstat component-by-component FROM THE ANCHOR DOWN toward the path, stopping
    at the first link/reparse point, denial, or missing component. Never lstats a
    descendant ahead of its ancestors. Returns (ok, reason)."""
    norm = os.path.normpath(path_str)
    anchor, rest = os.path.splitdrive(norm)
    if anchor:
        cur = anchor + os.sep
    elif norm.startswith(os.sep):
        cur = os.sep
    else:
        cur = ""
    for comp in [c for c in rest.split(os.sep) if c]:
        cur = cur + comp if not cur.endswith(os.sep) else cur + comp
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            return False, "missing component: " + comp
        except OSError:
            return False, "metadata denied at component: " + comp
        if _is_reparse(st):
            return False, "symlink/reparse point at component: " + comp
        cur = cur + os.sep
    return True, None


def validate_root_arg(raw, home_prefixes=()) -> tuple:
    """Pre-flight guard for a CLI root argument, run BEFORE any resolving
    (approved()/realpath) or traversal. Stage 1 is pure lexical (zero metadata
    calls); stage 2 walks components from the anchor down with lstat only,
    stopping at the first problem. Returns (ok, reason)."""
    ok, reason = _lexical_root_check(raw, home_prefixes)
    if not ok:
        return False, reason
    return _component_guard(str(raw))


def iter_files(root: Path, not_opened: list | None = None):
    """Fail-closed no-follow traversal: the root itself AND its ancestors are
    lstat-checked before any scandir; never descends into or yields anything
    behind a symlink / reparse point. scandir + lstat-style metadata only.
    A folder that would not open is added to `not_opened`: what it holds is not known, not absent."""
    root = Path(root)
    if not _ancestors_no_links(str(root)):
        return  # root or an ancestor is a link/reparse point: never traversed
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            if not_opened is not None:
                not_opened.append(d)
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)  # lstat semantics, no follow
            except OSError:
                continue
            if _is_reparse(st):
                continue  # never traverse, read, or probe through reparse points
            p = Path(e.path)
            if e.is_dir(follow_symlinks=False):
                if e.name not in SKIP_DIRS:  # below the chosen folder only: the folder itself may sit inside a "dist"
                    stack.append(p)
            elif e.is_file(follow_symlinks=False):
                yield p


def _safe_probe(target: Path, roots: list):
    """No-follow safety check for a candidate probe path. Returns (ok, reason).

    The normalized string must stay inside an approved root AND every component
    from the root down must be free of symlinks/reparse points (lstat only -
    no exists()/stat()/open() on the final target)."""
    norm = _norm(str(target))
    base = None
    for r in roots:
        rn = _norm(str(r))
        if norm == rn or norm.startswith(rn + os.sep):
            base = rn
            break
    if base is None:
        return False, "path escapes the approved scan roots and is never probed"
    # The approved root itself and its ancestors must be link-free too:
    # a root that is itself a symlink/reparse point is never probed through.
    if not _ancestors_no_links(base):
        return False, "the approved scan root or one of its ancestors is a symlink/reparse point and is never probed"
    # Walk components from the root boundary downward with lstat metadata only.
    rel = norm[len(base):].lstrip(os.sep)
    cur = base
    if rel:
        for comp in rel.split(os.sep):
            cur = cur + os.sep + comp
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                return True, None  # missing path: safe to report as dead, nothing to follow
            except OSError:
                return False, "metadata denied or unreadable; the path is never probed"  # fail closed
            if _is_reparse(st):
                return False, "path crosses a symlink/reparse point and is never probed"
    return True, None


def find_duplicates(roots: list, not_hashed: list | None = None) -> list[dict]:
    """Groups of files with identical content (sha256), across all roots.
    A file too big or refused is added to `not_hashed`: whether it has a double is not known."""
    not_hashed = [] if not_hashed is None else not_hashed
    by_hash: dict[str, list] = {}
    seen = set()  # a folder given twice, or inside another, is still one copy of each file
    for root in roots:
        for p in iter_files(root):
            key = _norm(str(p))
            if key in seen:
                continue
            seen.add(key)
            try:
                if p.stat().st_size > MAX_HASH_BYTES:
                    not_hashed.append(p)
                    continue
                by_hash.setdefault(sha256_file(p), []).append(str(p))
            except OSError:
                not_hashed.append(p)
    return [{"sha256": h, "paths": paths} for h, paths in sorted(by_hash.items()) if len(paths) > 1]


DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
UNC_PATH = re.compile(r"^\\\\")


def _norm(path_str: str) -> str:
    """Pure string normalization - no filesystem probing."""
    return os.path.normcase(os.path.normpath(path_str))


def _classify_ref(ref: str, note: Path, roots: list):
    """Classify a reference found in a note.

    Returns (kind, target_or_reason). Only kinds "relative" and "approved_abs"
    may ever be probed with exists(); everything else is reported unverified or
    skipped without touching the filesystem.
    """
    if "://" in ref:
        return ("url", None)  # URL, never a local path even with a file suffix
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:", ref):
        return ("url", None)  # mailto:, data:, tel: and other URI schemes (a drive letter is one character)
    if UNC_PATH.match(ref):
        return ("unverified", "UNC/network path is never probed")
    if DRIVE_PATH.match(ref):
        parts = [part.lower() for part in ref.replace("/", "\\").split("\\")]
        if any("onedrive" in part for part in parts):
            return ("unverified", "OneDrive-synced path is never probed")  # substring rule, same as transcriber
        norm = _norm(ref)
        for r in roots:
            rn = _norm(str(r))
            if norm == rn or norm.startswith(rn + os.sep):
                return ("approved_abs", Path(os.path.normpath(ref)))  # probed path == normalized containment path
        return ("unverified", "absolute path outside the approved scan roots is never probed")
    if ref.startswith("/"):
        norm = _norm(ref)
        for r in roots:
            rn = _norm(str(r))
            if norm == rn or norm.startswith(rn + os.sep):
                return ("approved_abs", Path(os.path.normpath(ref)))
        return ("unverified", "absolute path outside the approved scan roots is never probed")
    if re.match(r"^[A-Za-z]:", ref):
        # Drive-relative form (C:foo) - never probed.
        return ("unverified", "drive-relative path is never probed")
    if not re.search(r"[\\/]", ref) and (Path(ref).suffix.lower() not in FILE_TYPES or ref.lower() in PRODUCT_NAMES):
        return ("skip", None)  # a version number or a product name, not a file
    if "." in Path(ref).suffix and len(Path(ref).suffix) <= 5:
        # Relative refs resolve against the note's own folder, not the CWD.
        # Containment is decided by PURE STRING normalization: the resolved
        # candidate must stay inside an approved scan root, and any OneDrive
        # component (any variant) is rejected outright. No exists()/resolve()
        # call is ever made for refs that escape the root.
        rel = ref.replace("\\", "/")
        comps = [c.lower() for c in rel.split("/") if c not in ("", ".")]
        if any("onedrive" in c for c in comps):
            return ("unverified", "OneDrive-synced path is never probed")  # substring rule, same as transcriber
        candidate = _norm(str(note.parent) + "/" + rel)
        for r in roots:
            rn = _norm(str(r))
            if candidate == rn or candidate.startswith(rn + os.sep):
                # Return the normalized join so backslash refs also resolve on POSIX.
                return ("relative", Path(os.path.normpath(str(note.parent) + "/" + rel)))
        return ("unverified", "relative path escapes the approved scan roots and is never probed")
    return ("skip", None)  # e.g. URI fragments like /v1/images/...


REPORT_HEADER = "# NOTES - Drift Checker - "


def read_note(path: Path) -> str:
    """The words of a note, however Windows saved it. Notepad and PowerShell can write "Unicode" (UTF-16) files, and
    older programs the Windows Western set; read as UTF-8 the first is noise with every link lost, and the second
    turns a name like "Caf\u00e9.md" into one that seems to be missing."""
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if data[:3] == b"\xef\xbb\xbf":
        data = data[3:]
    half = data[:400]
    for start, codec in ((1, "utf-16-le"), (0, "utf-16-be")):  # UTF-16 without its mark: every other byte is empty
        if len(half) >= 8 and half[start::2].count(0) > 0.8 * len(half[start::2]) and half[1 - start::2].count(0) < 0.1 * len(half):
            return data.decode(codec, errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _is_own_report(text: str) -> bool:
    """True for a report this tool wrote. Its path lists are output, not
    references, so re-reading them would count every dead link again (and
    resolve relative ones against the wrong folder) on each later scan."""
    return text.lstrip("\ufeff").startswith(REPORT_HEADER)


def _refs(text: str):
    """Every path a note mentions, in `code` or as a [link](path). A link loses its #heading and its %20s first;
    a "#" that does not follow a file's ending ("C#/plan.md", "Issue #12.md") is part of the name."""
    for m in PATH_PAT.finditer(text):
        if m["link"] is not None:
            ref = unquote(re.sub(r"(^|\.(?:md|txt|html?))#.*$|(\.\w{1,5})#[^/\\]*$", r"\1\2", m["link"].strip()))
        else:
            ref = m["code"].strip()
            if not 5 <= len(m["code"]) <= 260:
                continue
        if ref and "\0" not in ref:
            yield ref


def find_dead_links(roots: list, not_read: list | None = None) -> list[dict]:
    """Paths mentioned in notes/markdown files that do not exist on disk.
    A note that could not be read is added to `not_read`: its links are not known, not fine."""
    dead = []
    seen = set()
    for root in roots:
        for p in iter_files(root):
            if p.suffix.lower() not in (".md", ".txt"):
                continue
            try:
                text = read_note(p)
            except OSError:
                if not_read is not None:
                    not_read.append(p)
                continue
            if _is_own_report(text):
                continue
            for ref in _refs(text):
                kind, val = _classify_ref(ref, p, roots)
                if kind not in ("relative", "approved_abs"):
                    continue
                key = (ref, str(p))
                if key in seen:
                    continue
                seen.add(key)
                ok, why = _safe_probe(val, roots)
                if not ok:
                    continue  # recorded by find_unverified_links; never probed
                if not val.exists():
                    dead.append({"referenced_in": str(p), "missing_path": ref, "resolved_path": str(val)})
    return dead


def find_unverified_links(roots: list) -> list[dict]:
    """Local-looking references that are deliberately NEVER probed (no exists()
    call): UNC paths, OneDrive-synced paths, and absolute paths outside the
    approved scan roots. Recorded so a human can verify them by hand."""
    out = []
    seen = set()
    for root in roots:
        for p in iter_files(root):
            if p.suffix.lower() not in (".md", ".txt"):
                continue
            try:
                text = read_note(p)
            except OSError:
                continue  # named by find_dead_links
            if _is_own_report(text):
                continue
            for ref in _refs(text):
                kind, val = _classify_ref(ref, p, roots)
                if kind not in ("unverified", "relative", "approved_abs"):
                    continue
                if kind in ("relative", "approved_abs"):
                    ok, why = _safe_probe(val, roots)
                    if ok:
                        continue  # legitimately probeable: handled by find_dead_links
                    reason = why
                else:
                    reason = val
                key = (ref, str(p))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"referenced_in": str(p), "path": ref, "status": "unverified", "reason": reason})
    return out


def compare_homes(home_a: str, home_b: str) -> dict:
    """Same relative path in both homes with different content = stale copy."""
    a, b = Path(home_a), Path(home_b)
    # On Windows "One.md" and "one.md" are one name, so names are matched the way this computer matches them.
    key = lambda rel: os.path.normcase(rel).replace("\\", "/")  # noqa: E731
    closed_a, closed_b = [], []
    index_a = {key(p.relative_to(a).as_posix()): p for p in iter_files(a, closed_a)}
    index_b = {key(p.relative_to(b).as_posix()): p for p in iter_files(b, closed_b)}
    closed_a = [key(d.relative_to(a).as_posix()) for d in closed_a]
    closed_b = [key(d.relative_to(b).as_posix()) for d in closed_b]

    def hidden(name, closed):  # it may well be there, in a folder that would not open
        return any(d == "." or name.startswith(d + "/") for d in closed)

    stale, only_a, only_b, unreadable = [], [], [], []
    for name, p in index_a.items():
        rel = p.relative_to(a).as_posix()
        q = index_b.get(name)
        if q is None:
            (unreadable if hidden(name, closed_b) else only_a).append(rel)
            continue
        try:
            differs = sha256_file(p) != sha256_file(q)
        except OSError:
            unreadable.append(rel)  # locked or refused: say so and go on
            continue
        if differs:
            stale.append({"path": rel, "home_a": str(p), "home_b": str(q)})
    for name, q in index_b.items():
        if name not in index_a:
            (unreadable if hidden(name, closed_a) else only_b).append(q.relative_to(b).as_posix())
    return {"stale_copies": stale, "only_in_a": sorted(only_a), "only_in_b": sorted(only_b),
            "unreadable": sorted(unreadable)}


def scan(roots: list, home2: str = None) -> dict:
    not_opened = []
    for r in [*roots, *([home2] if home2 else [])]:
        for _ in iter_files(r, not_opened):
            pass
    not_read, not_hashed = [], []
    dead = find_dead_links(roots, not_read)
    return {
        "roots": [str(r) for r in roots],
        "not_opened": sorted({str(d) for d in not_opened}),
        "duplicates": find_duplicates(roots, not_hashed),
        "not_hashed": sorted({str(p) for p in not_hashed}),
        "not_read": sorted({str(p) for p in not_read}),
        "dead_links": dead,
        "unverified_links": find_unverified_links(roots),
        "home_compare": compare_homes(roots[0], home2) if home2 and len(roots) >= 1 else None,
    }
