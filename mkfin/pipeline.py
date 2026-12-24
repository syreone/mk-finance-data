"""fetch → validate → compare. Nothing here writes to ``data/`` except ``apply``."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from mkfin import apr
from mkfin.changes import Difference, compare, to_entries
from mkfin.confirm import unconfirmed
from mkfin.http import Fetcher, SourceError
from mkfin.models import Change, MarketSeries, Offer, SourceStatus
from mkfin.sources import nbrm_market
from mkfin.sources.base import OfferSource
from mkfin.sources.deposit_tables import deposit_tables
from mkfin.sources.firm_pages import firm_sources
from mkfin.sources.nbrm_portal import PortalSource
from mkfin.store import Store, dump
from mkfin.validate import problems

MARKET_NAMES = {
    "nbrm-interest-rates": ("НБРМ: каматни стапки", nbrm_market.NEW_BUSINESS),
    "nbrm-exchange-rate": ("НБРМ: среден курс на еврото", nbrm_market.RATES_SERVICE),
}


class Rejection(BaseModel):
    offer: Offer
    problems: list[str]


class Reading(BaseModel):
    """Everything one run read, kept in ``out/`` between the CLI steps."""

    started_at: datetime
    offers: list[Offer] = []
    rejected: list[Rejection] = []
    unreadable: dict[str, list[str]] = {}
    answered: list[tuple[str, str]] = []
    sources: list[SourceStatus] = []
    market: list[MarketSeries] = []


def offer_sources() -> list[OfferSource]:
    tables = deposit_tables()
    return [
        PortalSource("loan"),
        PortalSource("deposit", exclude=tuple(t.institutions[0] for t in tables)),
        *tables,
        *firm_sources(),
    ]


def _read_offers(source: OfferSource, fetcher: Fetcher, now: datetime, stored: Counter) -> Reading:
    reading = Reading(started_at=now)
    status = SourceStatus(id=source.id, name=source.name, url=source.url, status="ok")
    try:
        result = source.collect(fetcher, now)
    except Exception as error:  # one broken source must never stop the others
        status.status = "failing"
        status.error = f"{type(error).__name__}: {error}"[:300]
        reading.sources = [status]
        return reading
    reading.offers = result.offers
    if result.problems:
        reading.unreadable[source.id] = result.problems
    answered = {o.institution_id for o in result.offers}
    silent = [i for i in source.institutions if i not in answered and stored[(source.id, i)]]
    if silent:
        # An institution that vanishes from a source is a fault until shown otherwise.
        status.status = "failing"
        status.error = f"no offers any more from: {', '.join(silent)}"
    reading.answered = [(source.id, i) for i in sorted(answered)]
    if isinstance(source, PortalSource):
        reasons = unconfirmed(result.offers, fetcher)
        reading.offers = [o for o in result.offers if o.id not in reasons]
        reading.rejected = [
            Rejection(offer=o, problems=[reasons[o.id]]) for o in result.offers if o.id in reasons
        ]
    status.offers, status.skipped = len(result.offers), result.skipped
    status.rejected = len(result.problems)
    status.last_success = now if status.status == "ok" else None
    reading.sources = [status]
    return reading


def _read_market(fetcher: Fetcher, now: datetime, known: list[MarketSeries]) -> Reading:
    reading = Reading(started_at=now)
    by_id = {s.id: s for s in known}
    jobs = {
        "nbrm-interest-rates": lambda: nbrm_market.fetch_interest_rates(fetcher),
        "nbrm-exchange-rate": lambda: [
            nbrm_market.fetch_eur_rate(fetcher, now.date(), by_id.get("eur-mkd-middle-rate"))
        ],
    }
    for source_id, job in jobs.items():
        name, url = MARKET_NAMES[source_id]
        status = SourceStatus(id=source_id, name=name, url=url, status="ok", last_success=now)
        try:
            reading.market += job()
        except Exception as error:
            status.status, status.last_success = "failing", None
            status.error = f"{type(error).__name__}: {error}"[:300]
        reading.sources.append(status)
    return reading


def fetch(store: Store, now: datetime, snapshots: Path | None = None) -> Reading:
    """Read every source. Different hosts run side by side, one request at a time per source."""
    stored = Counter((o.source, o.institution_id) for o in store.offers())
    sources = offer_sources()

    def read(job: OfferSource | None) -> Reading:
        with Fetcher(snapshots) as fetcher:
            if job is None:
                return _read_market(fetcher, now, store.market())
            return _read_offers(job, fetcher, now, stored)

    total = Reading(started_at=now)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for part in pool.map(read, [None, *sources]):
            total.offers += part.offers
            total.rejected += part.rejected
            total.unreadable |= part.unreadable
            total.answered += part.answered
            total.sources += part.sources
            total.market += part.market
    return total


def validate(store: Store, reading: Reading, now: datetime) -> Reading:
    """Set aside offers that fail a check or are held back by a reviewer, and add ЕКС estimates."""
    held = store.held()
    accepted: list[Offer] = []
    for offer in reading.offers:
        found = problems(offer, now)
        if reason := held.get((offer.id, offer.rate)):
            found.append(f"held back in data/review.yaml: {reason}")
        if found:
            reading.rejected.append(Rejection(offer=offer, problems=found))
            continue
        accepted.append(offer.model_copy(update={"apr_estimate": apr.for_offer(offer)}))
    reading.offers = accepted
    for status in reading.sources:
        status.rejected = len(reading.unreadable.get(status.id, [])) + sum(
            r.offer.source == status.id for r in reading.rejected
        )
    return reading


def difference(store: Store, reading: Reading) -> Difference:
    return compare(
        store.offers(),
        reading.offers,
        {(source, institution) for source, institution in reading.answered},
        {r.offer.id for r in reading.rejected},
    )


def apply(store: Store, reading: Reading, *, accept_changes: bool) -> list[Change]:
    """Write a reading to ``data/``.

    Without ``accept_changes`` only dates move: offers whose values are the same get a
    new ``checked_at``. Everything else waits for a person to merge it.
    """
    diff = difference(store, reading)
    first_load = not store.offers()
    entries: list[Change] = []
    offers = [*diff.confirmed, *diff.untouched]
    if accept_changes:
        offers += [new for _, new in diff.changed] + diff.new
        if not first_load:  # the starting data set is not news
            entries = to_entries(diff, store.institutions(), reading.started_at.date())
            store.append_changes(entries)
    else:
        offers += [old for old, _ in diff.changed] + diff.removed
    store.save_offers(offers)

    fresh = {s.id: s for s in reading.market}
    merged = {s.id: s for s in store.market()} | fresh
    if merged:
        store.save_market([merged[k] for k in sorted(merged)])

    before = store.sources()
    for status in reading.sources:
        if status.last_success is None and status.id in before:
            status.last_success = before[status.id].last_success
    store.save_sources(reading.sources)
    return entries


def save_reading(store: Store, reading: Reading) -> None:
    store.write(store.out / "reading.json", dump(reading))


def load_reading(store: Store) -> Reading:
    path = store.out / "reading.json"
    if not path.exists():
        raise SourceError("nothing has been fetched yet: run 'python -m mkfin fetch' first")
    return Reading.model_validate_json(path.read_bytes())
