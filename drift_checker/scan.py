"""Read-only drift scans. Hashing is streamed; nothing is modified or deleted."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
MAX_HASH_BYTES = 2 * 1024**3  # skip files over 2 GB for hashing
PATH_PAT = re.compile(r"(?:`([^`\n]{5,260})`|\[[^\]]*\]\(([^)\n]{5,260})\))")
WIN_PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\)[^\s`\]\)\"']{3,260}")
URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
WIN_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def _is_uri(ref: str) -> bool:
    """True for URI schemes, but not Windows drive/UNC paths."""
    return bool(URI_SCHEME.match(ref)) and not bool(WIN_ABSOLUTE.match(ref))


def _is_local_reference(ref: str) -> bool:
    if _is_uri(ref) or ref.startswith(("/", "#")):
        return False
    if WIN_ABSOLUTE.match(ref):
        return True
    suffix = Path(ref).suffix
    return bool(suffix) and len(suffix) <= 5


def _resolve_reference(note: Path, ref: str) -> Path:
    path = Path(ref)
    if path.is_absolute() or WIN_ABSOLUTE.match(ref):
        return path
    return note.parent / path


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
                # Skip URLs/mailto/etc. before looking at filename suffixes;
                # https://example/app.min.js is not a local .js path.
                if not _is_local_reference(ref):
                    continue
                key = (ref, str(p))
                if key in seen:
                    continue
                seen.add(key)
                resolved = _resolve_reference(p, ref)
                if not resolved.exists():
                    dead.append({"referenced_in": str(p), "missing_path": ref,
                                 "resolved_path": str(resolved)})
    return dead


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
        "home_compare": compare_homes(roots[0], home2) if home2 and len(roots) >= 1 else None,
    }
