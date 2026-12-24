"""Markdown for people: the run report and the body of the review pull request."""

from __future__ import annotations

from mkfin.changes import Difference, to_entries
from mkfin.models import Change, Institution
from mkfin.pipeline import Reading
from mkfin.store import Store

MAX_ROWS = 300


def _cell(value: object) -> str:
    text = "–" if value is None else str(value)
    text = text.replace("|", "\\|").replace("\n", " ").replace("@", "(at)")
    return text if len(text) <= 160 else text[:157] + "…"


def changes_table(entries: list[Change]) -> str:
    lines = [
        "| Institution | Offer | What | Old | New | Source |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for c in entries[:MAX_ROWS]:
        what = c.type if c.field is None else f"{c.type}: {c.field}"
        lines.append(
            f"| {_cell(c.institution)} | {_cell(c.product)}<br>`{c.offer_id}` | {what} "
            f"| {_cell(c.old)} | {_cell(c.new)} | [source]({c.source_url}) |"
        )
    if len(entries) > MAX_ROWS:
        lines.append(f"\n…and {len(entries) - MAX_ROWS} more in `data/changes.jsonl`.")
    return "\n".join(lines)


def pull_request(diff: Difference, reading: Reading, institutions: dict[str, Institution]) -> str:
    entries = to_entries(diff, institutions, reading.started_at.date())
    return "\n".join(
        [
            f"The check of {reading.started_at:%Y-%m-%d} found values that differ from the "
            "published data. Compare each row with its source, then merge to publish.",
            "",
            changes_table(entries),
            "",
            "- [ ] Every new value matches its source page",
            "",
        ]
    )


def run_report(store: Store, reading: Reading, diff: Difference) -> str:
    lines = [
        f"# Run report {reading.started_at:%Y-%m-%d %H:%M} UTC",
        "",
        f"- Offers read and valid: {len(reading.offers)}",
        f"- Confirmed without a change: {len(diff.confirmed)}",
        f"- Changed: {len(diff.changed)}, new: {len(diff.new)}, removed: {len(diff.removed)}",
        f"- Kept as they were (source not read, or value rejected): {len(diff.untouched)}",
        f"- Market series: {len(reading.market)}",
        "",
        "## Sources",
        "",
        "| Source | Status | Offers | Rejected | Out of scope | Error |",
        "| --- | --- | ---: | ---: | ---: | --- |",
    ]
    for s in reading.sources:
        lines.append(
            f"| {s.name} | {s.status} | {s.offers} | {s.rejected} | {s.skipped} "
            f"| {_cell(s.error)} |"
        )
    if reading.rejected or reading.unreadable:
        lines += ["", "## Not published", ""]
        lines += [f"- `{r.offer.id}`: {'; '.join(r.problems)}" for r in reading.rejected]
        lines += [
            f"- {source}: {_cell(p)}" for source, rows in reading.unreadable.items() for p in rows
        ]
    if diff.needs_review and store.offers():
        entries = to_entries(diff, store.institutions(), reading.started_at.date())
        lines += ["", "## Waiting for review", "", changes_table(entries)]
    return "\n".join(lines) + "\n"
