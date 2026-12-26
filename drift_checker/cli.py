"""Drift Checker CLI.

    py -m drift_checker scan --roots C:\\...\\homeA [--home2 C:\\...\\homeB] [--out REPORT.md] [--json]

Read-only: duplicate detection by hash, dead path references in notes, and
stale same-name copies when comparing two homes. Writes one Notes-Rule report.
"""
from __future__ import annotations

import argparse
import os
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "local-tape-transcriber"))

import transcriber as t  # approved-path rules

from . import __version__
from .scan import REPORT_HEADER, scan, validate_root_arg


SHOWN = 50


def _more(items) -> list:
    """Says so when a list is cut short."""
    return [f"- ... and {len(items) - SHOWN} more, not listed here"] if len(items) > SHOWN else []


def report_text(result: dict) -> str:
    today = dt.date.today().isoformat()
    dups = result["duplicates"]
    dead = result["dead_links"]
    unhashed = result.get("not_hashed", [])
    lines = [
        f"{REPORT_HEADER}{today}",
        f"{today} Drift Checker (Vibe, drift-checker {__version__}): read-only scan of {', '.join(result['roots'])}.",
        "Nothing was modified or deleted. Report only.",
        *[f"NOT CHECKED, this folder would not open: `{d}`" for d in result.get("not_opened", [])],
        *[f"NOT CHECKED, this note could not be read: `{d}`" for d in result.get("not_read", [])],
        *[f"NOT CHECKED for duplicates, too big or could not be read: `{d}`" for d in unhashed[:SHOWN]],
        *_more(unhashed),
        "",
        f"## Duplicates: {len(dups)} content group(s)",
    ]
    for d in dups[:SHOWN]:
        lines.append(f"- `{d['sha256'][:12]}…` → " + ", ".join(f"`{p}`" for p in d["paths"]))
    lines += _more(dups)
    lines.append("")
    lines.append(f"## Dead path references in notes: {len(dead)}")
    for d in dead[:SHOWN]:
        resolved = d.get("resolved_path")
        resolution = f" -> `{resolved}`" if resolved and resolved != d["missing_path"] else ""
        lines.append(f"- `{d['missing_path']}` referenced in `{d['referenced_in']}`{resolution}")
    lines += _more(dead)
    unv = result.get("unverified_links", [])
    lines.append("")
    lines.append(f"## Unverified references (never probed, check by hand): {len(unv)}")
    for u in unv[:SHOWN]:
        lines.append(f"- `{u['path']}` referenced in `{u['referenced_in']}` - {u['reason']}")
    lines += _more(unv)
    cmp_ = result.get("home_compare")
    if cmp_:
        lines += ["", f"## Home compare: {len(cmp_['stale_copies'])} stale copies, "
                       f"{len(cmp_['only_in_a'])} only in A, {len(cmp_['only_in_b'])} only in B"]
        for s in cmp_["stale_copies"][:SHOWN]:
            lines.append(f"- stale: `{s['path']}` (A and B differ)")
        lines += _more(cmp_["stale_copies"])
        for rel in cmp_["unreadable"][:SHOWN]:
            lines.append(f"- not compared, could not be read: `{rel}`")
        lines += _more(cmp_["unreadable"])
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="drift-checker", description=__doc__)
    p.add_argument("--version", action="version", version=f"drift-checker {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--roots", nargs="+", required=True)
    s.add_argument("--home2", help="second home to compare against the first root")
    s.add_argument("--out", help="write the report here (default: new NOTES - Drift Checker file in first root)")
    s.add_argument("--json", action="store_true")
    a = p.parse_args(argv)

    # Validate root arguments BEFORE approved() can resolve them. Stage 1 is pure
    # lexical validation against the transcriber home contract (zero metadata
    # calls); stage 2 walks components with lstat from the anchor down. No
    # resolving or traversal happens before this guard passes.
    _root = getattr(t, "ROOT", None)
    home_prefixes = ([str(_root)] if isinstance(_root, (str, os.PathLike)) else [str(x) for x in _root]) if _root else []
    for r in list(a.roots) + ([a.home2] if a.home2 else []):
        ok, reason = validate_root_arg(r, home_prefixes)
        if not ok:
            print(f"drift-checker: refusing root {r!r}: {reason}", file=sys.stderr)
            return 2
    roots = [t.approved(r, exists=True, folder=True) for r in a.roots]
    home2 = t.approved(a.home2, exists=True, folder=True) if a.home2 else None
    out = t.approved(a.out or str(roots[0] / f"NOTES - Drift Checker - {dt.date.today().isoformat()}.md"), exists=False)  # before the work, so a taken name is told at once
    result = scan(roots, home2=str(home2) if home2 else None)
    if a.json:
        print(json.dumps(result, indent=2))
    with out.open("x", encoding="utf-8") as f:  # "x": never over a file made meanwhile
        f.write(report_text(result))
    if not a.json:
        print(f"Duplicates: {len(result['duplicates'])}, dead links: {len(result['dead_links'])}, "
              f"unverified (not probed): {len(result.get('unverified_links', []))}; wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
