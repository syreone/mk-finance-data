"""Markdown for people: the run report and the body of the review pull request."""

from __future__ import annotations

from mkfin.changes import Difference, to_entries
from mkfin.models import Change, Institution, Offer
from mkfin.pipeline import Reading
from mkfin.store import Store
from mkfin.validate import doubtful_amounts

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


def lost_purposes(diff: Difference) -> list[str]:
    """Loans whose page no longer has the phrase that proves their published purpose."""
    lost = [old for old, new in diff.changed if old.purpose_text and not new.purpose_text]
    if not lost:
        return []
    return [
        "",
        "## Purpose phrases that are gone from the bank's page",
        "",
        "Merging publishes these loans without a purpose. If the page only words it differently, "
        "do not merge: update the phrase in `mkfin/sources/firm_pages.py`.",
        "",
        "| Offer | Published purpose | Lost phrase | Source |",
        "| --- | --- | --- | --- |",
        *(
            f"| {_offer(o)} | {', '.join(o.purposes)} | „{_cell(o.purpose_text)}“ "
            f"| [page]({o.source_url}) |"
            for o in lost
        ),
    ]


def pull_request(diff: Difference, reading: Reading, institutions: dict[str, Institution]) -> str:
    entries = to_entries(diff, institutions, reading.started_at.date())
    return "\n".join(
        [
            f"The check of {reading.started_at:%Y-%m-%d} found values that differ from the "
            "published data. Compare each row with its source, then merge to publish.",
            "",
            changes_table(entries),
            *lost_purposes(diff),
            "",
            "- [ ] Every new value matches its source page",
            "",
        ]
    )


def _offer(offer: Offer) -> str:
    return f"{offer.institution_id}: {_cell(offer.product)}<br>`{offer.id}`"


def apr_section(reading: Reading) -> list[str]:
    """What we found about the published ЕКС, for a person to look at."""
    lines: list[str] = []
    low = [o for o in reading.offers if o.apr_published_too_low]
    if low:
        lines += [
            "",
            "## Published ЕКС below the two rate stages",
            "",
            "The published value is kept and flagged. The computed one leaves out every fee.",
            "",
            "| Offer | Rates | Published | Computed |",
            "| --- | --- | ---: | ---: |",
        ]
    for o in low:
        least = o.rate_later_status == "minimum"
        lines.append(
            f"| {_offer(o)} | {o.rate:g}% for {o.rate_fixed_months} months, then "
            f"{'at least ' if least else ''}{o.rate_later:g}%, {o.term_max_months} in all "
            f"| {o.apr_published:.2f} | {'≥ ' if least else ''}{o.apr_estimate.value:.2f} |"
        )

    compared, rows = 0, []
    for o in reading.offers:
        values = sorted({e.apr for e in reading.examples.get(o.id, []) if e.fits(o)})
        compared += bool(values)
        if values and o.apr_published not in values:
            shown = ", ".join(f"{v:.2f}" for v in values)
            rows.append(
                f"| {_offer(o)} | {o.rate:g}%, {o.term_max_months} months "
                f"| {o.apr_published:.2f} | {shown} | [page]({o.source_url}) |"
            )
    if reading.examples:
        lines += [
            "",
            "## Published ЕКС and the СВТ on the bank's page",
            "",
            f"Compared where the page has an example with the same rate and term: {compared} "
            f"offers, {len(rows)} different.",
        ]
    if rows:
        lines += [
            "",
            "| Offer | Rate and term | Published | On the page | Source |",
            "| --- | --- | ---: | ---: | --- |",
            *rows,
        ]

    unchecked = [o for o in reading.offers if o.rate_later_status and o.apr_estimate is None]
    if unchecked:
        lines += ["", "## Two-stage loans whose ЕКС could not be checked", ""]
    for o in unchecked:
        missing = []
        if o.rate_fixed_months is None:
            missing.append("the fixed period")
        if o.rate_later is None:
            missing.append("the later rate")
        lines.append(
            f"- `{o.id}`: the conditions do not clearly give {' or '.join(missing)}"
            if missing
            else f"- `{o.id}`: the rate is a range or the term is not known"
        )
    return lines


def amount_section(reading: Reading) -> list[str]:
    """Known errors that were corrected, and amounts that a person should compare with the page."""
    lines: list[str] = []
    if reading.corrected:
        lines += ["", "## Corrected by data/corrections.yaml", ""]
        lines += [f"- `{offer}`: {_cell(what)}" for offer, what in reading.corrected.items()]
    published = {o.id for o in reading.offers}
    doubtful = doubtful_amounts([*reading.offers, *(r.offer for r in reading.rejected)])
    if doubtful:
        lines += [
            "",
            "## Amounts that look implausible",
            "",
            "Nothing was changed. Compare each one with its source; a proven error goes to "
            "`data/corrections.yaml`.",
            "",
            "| Offer | Amount | Why | Passed the checks | Source |",
            "| --- | ---: | --- | --- | --- |",
        ]
    for o, why in doubtful:
        amount = o.amount_min if o.kind == "deposit" else o.amount_max
        lines.append(
            f"| {_offer(o)} | {amount:,.0f} {o.amount_currency} | {why} "
            f"| {'yes' if o.id in published else 'no'} | [page]({o.source_url}) |"
        )
    return lines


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
    lines += amount_section(reading)
    lines += apr_section(reading)
    if reading.rejected or reading.unreadable:
        lines += ["", "## Not published", ""]
        lines += [f"- `{r.offer.id}`: {'; '.join(r.problems)}" for r in reading.rejected]
        lines += [
            f"- {source}: {_cell(p)}" for source, rows in reading.unreadable.items() for p in rows
        ]
    if diff.needs_review and store.offers():
        entries = to_entries(diff, store.institutions(), reading.started_at.date())
        lines += ["", "## Waiting for review", "", changes_table(entries), *lost_purposes(diff)]
    return "\n".join(lines) + "\n"
