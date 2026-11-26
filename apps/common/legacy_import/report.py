from datetime import datetime, timezone

from .runner import ImportReport


def render_markdown(report: ImportReport, *, dry_run: bool) -> str:
    """Counts only. No row data and no ids, so it is safe to keep in the repository."""
    total = lambda attr: sum(getattr(t, attr) for t in report.tables.values())  # noqa: E731
    lines = [
        "# Legacy Data Import Report",
        "",
        f"Run: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. {'DRY RUN (rolled back)' if dry_run else 'Committed'}.",
        f"Result: **{'OK, every check passed' if report.ok else 'FAILED, rolled back'}**.",
        "",
        f"Rows read: {total('legacy_rows')}. Loaded: {total('loaded')}. "
        f"Dropped (children of deleted parents): {sum(len(t.dropped_ids) for t in report.tables.values())}.",
        "",
        "## Per table (only tables with something to report, plus totals above)",
        "",
        "| Table | Read | Loaded | Dropped | Notes |",
        "|---|---|---|---|---|",
    ]
    for name, t in sorted(report.tables.items()):
        notes = [f"{n} {why}" for why, n in {**t.nulled, **t.unparsed}.items()]
        if len(t.dropped_ids) or notes or t.mismatches:
            lines.append(f"| `{name}` | {t.legacy_rows} | {t.loaded} | {len(t.dropped_ids)} | {'; '.join(notes)} |")
    empty = [n for n, t in sorted(report.tables.items()) if t.legacy_rows == 0]
    lines += ["", f"Empty in the legacy database ({len(empty)}): {', '.join(f'`{n}`' for n in empty)}.", ""]
    for name, data in report.links.items():
        lines += [
            f"## `{name}`",
            "",
            "| | Count |",
            "|---|---|",
            *[f"| {k} | {v} |" for k, v in data.items()],
            "",
        ]
    mismatches = [(n, m) for n, t in report.tables.items() for m in t.mismatches]
    lines += ["## Verification", ""]
    lines += (
        ["Row counts and column totals (booleans, integers, money, text lengths, non-NULL counts) recomputed from "
         "the raw legacy rows match PostgreSQL for every table, and all foreign keys hold."]
        if not mismatches
        else [f"- `{n}`: {m}" for n, m in mismatches]
    )  # fmt: skip
    if report.problems:
        lines += ["", "## Problems", "", *[f"- {p}" for p in report.problems]]
    return "\n".join(lines) + "\n"
