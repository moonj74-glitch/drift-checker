# Drift Checker v1.0

Read-only scans that find drift in the shared homes: duplicate files (by
sha256), path references in notes that no longer exist, and — when comparing
two homes (`--home2`) — same-named files whose contents differ (stale copies).
Writes one Notes-Rule report; never modifies or deletes anything.

## Use

```
py -m drift_checker scan --roots C:\...\homeA [--home2 C:\...\homeB] [--out REPORT.md] [--json]
```

Default report: `NOTES - Drift Checker - <date>.md` in the first root.
Skips `.git`, `node_modules`, `__pycache__`, `.venv`, `dist`, `build`, and
files over 2 GB.

## Tests

```
py -m pytest tests/ -q
```

Synthetic fixtures only; no network, no paid APIs, no real personal data.
