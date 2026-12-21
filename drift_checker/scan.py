"""Read-only drift scans. Hashing is streamed; nothing is modified or deleted."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
MAX_HASH_BYTES = 2 * 1024**3  # skip files over 2 GB for hashing
PATH_PAT = re.compile(r"(?:`([^`\n]{5,260})`|\[[^\]]*\]\(([^)\n]{5,260})\))")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_files(root: Path):
    for p in sorted(Path(root).rglob("*")):
        if not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        yield p


def find_duplicates(roots: list) -> list[dict]:
    """Groups of files with identical content (sha256), across all roots."""
    by_hash: dict[str, list] = {}
    for root in roots:
        for p in iter_files(root):
            try:
                if p.stat().st_size > MAX_HASH_BYTES:
                    continue
                by_hash.setdefault(sha256_file(p), []).append(str(p))
            except OSError:
                continue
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
    if UNC_PATH.match(ref):
        return ("unverified", "UNC/network path is never probed")
    if DRIVE_PATH.match(ref):
        parts = [part.lower() for part in ref.replace("/", "\\").split("\\")]
        if "onedrive" in parts:
            return ("unverified", "OneDrive-synced path is never probed")
        norm = _norm(ref)
        for r in roots:
            rn = _norm(str(r))
            if norm == rn or norm.startswith(rn + os.sep):
                return ("approved_abs", Path(ref))
        return ("unverified", "absolute path outside the approved scan roots is never probed")
    if ref.startswith("/"):
        norm = _norm(ref)
        for r in roots:
            rn = _norm(str(r))
            if norm == rn or norm.startswith(rn + os.sep):
                return ("approved_abs", Path(ref))
        return ("unverified", "absolute path outside the approved scan roots is never probed")
    if re.match(r"^[A-Za-z]:", ref):
        # Drive-relative form (C:foo) - never probed.
        return ("unverified", "drive-relative path is never probed")
    if "." in Path(ref).suffix and len(Path(ref).suffix) <= 5:
        # Relative refs resolve against the note's own folder, not the CWD.
        # Containment is decided by PURE STRING normalization: the resolved
        # candidate must stay inside an approved scan root, and any OneDrive
        # component (any variant) is rejected outright. No exists()/resolve()
        # call is ever made for refs that escape the root.
        rel = ref.replace("\\", "/")
        comps = [c.lower() for c in rel.split("/") if c not in ("", ".")]
        if any(c == "onedrive" or c.startswith("onedrive") for c in comps):
            return ("unverified", "OneDrive-synced path is never probed")
        candidate = _norm(str(note.parent) + "/" + rel)
        for r in roots:
            rn = _norm(str(r))
            if candidate == rn or candidate.startswith(rn + os.sep):
                # Return the normalized join so backslash refs also resolve on POSIX.
                return ("relative", Path(os.path.normpath(str(note.parent) + "/" + rel)))
        return ("unverified", "relative path escapes the approved scan roots and is never probed")
    return ("skip", None)  # e.g. URI fragments like /v1/images/...


def find_dead_links(roots: list) -> list[dict]:
    """Paths mentioned in notes/markdown files that do not exist on disk."""
    dead = []
    seen = set()
    for root in roots:
        for p in iter_files(root):
            if p.suffix.lower() not in (".md", ".txt"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in PATH_PAT.finditer(text):
                ref = (m.group(1) or m.group(2) or "").strip()
                kind, val = _classify_ref(ref, p, roots)
                if kind not in ("relative", "approved_abs"):
                    continue
                key = (ref, str(p))
                if key in seen:
                    continue
                seen.add(key)
                if not val.exists():
                    dead.append({"referenced_in": str(p), "missing_path": ref})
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
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in PATH_PAT.finditer(text):
                ref = (m.group(1) or m.group(2) or "").strip()
                kind, reason = _classify_ref(ref, p, roots)
                if kind != "unverified":
                    continue
                key = (ref, str(p))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"referenced_in": str(p), "path": ref, "status": "unverified", "reason": reason})
    return out


def compare_homes(home_a: str, home_b: str) -> dict:
    """Same relative path in both homes with different content = stale copy."""
    a, b = Path(home_a), Path(home_b)
    index_b = {p.relative_to(b).as_posix(): p for p in iter_files(b)}
    stale, only_a, only_b = [], [], []
    for p in iter_files(a):
        rel = p.relative_to(a).as_posix()
        q = index_b.get(rel)
        if q is None:
            only_a.append(rel)
        elif sha256_file(p) != sha256_file(q):
            stale.append({"path": rel, "home_a": str(p), "home_b": str(q)})
    seen_a = {p.relative_to(a).as_posix() for p in iter_files(a)}
    for rel in index_b:
        if rel not in seen_a:
            only_b.append(rel)
    return {"stale_copies": stale, "only_in_a": sorted(only_a), "only_in_b": sorted(only_b)}


def scan(roots: list, home2: str = None) -> dict:
    return {
        "roots": [str(r) for r in roots],
        "duplicates": find_duplicates(roots),
        "dead_links": find_dead_links(roots),
        "unverified_links": find_unverified_links(roots),
        "home_compare": compare_homes(roots[0], home2) if home2 and len(roots) >= 1 else None,
    }
