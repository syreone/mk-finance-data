"""fetch → validate → compare. Nothing here writes to ``data/`` except ``apply``."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import chain
from pathlib import Path

from pydantic import BaseModel

from mkfin import apr
from mkfin.changes import Difference, compare, to_entries
from mkfin.confirm import Example, page_examples, unconfirmed
from mkfin.http import Fetcher, SourceError
from mkfin.models import Change, MarketSeries, Offer, RunsOn, SourceStatus
from mkfin.promotions import ended
from mkfin.sources import nbrm_market
from mkfin.sources.base import OfferSource
from mkfin.sources.deposit_tables import deposit_tables
from mkfin.sources.firm_pages import firm_sources
from mkfin.sources.household_pages import household_sources
from mkfin.sources.nbrm_portal import PortalSource
from mkfin.store import Store, dump
from mkfin.twins import repeated
from mkfin.validate import problems

MARKET_NAMES = {
    "nbrm-interest-rates": ("НБРМ: каматни стапки", nbrm_market.NEW_BUSINESS),
    "nbrm-exchange-rate": ("НБРМ: среден курс на еврото", nbrm_market.RATES_SERVICE),
}
MARKET_RUNS_ON: RunsOn = "local"
EVERYWHERE: frozenset[RunsOn] = frozenset({"github", "local"})


class Rejection(BaseModel):
    offer: Offer
    problems: list[str]


class Reading(BaseModel):
    """Everything one run read, kept in ``out/`` between the CLI steps."""

    started_at: datetime
    offers: list[Offer] = []
    rejected: list[Rejection] = []
    unreadable: dict[str, list[str]] = {}
    unread: dict[str, str] = {}  # offer id -> why its page could not be read this time
    examples: dict[str, list[Example]] = {}  # offer id -> СВТ examples on the bank's page
    corrected: dict[str, str] = {}  # offer id -> what data/corrections.yaml changed, and why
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
        *household_sources(),
    ]


def runs_on() -> dict[str, RunsOn]:
    """Source id -> where it is read."""
    return dict.fromkeys(MARKET_NAMES, MARKET_RUNS_ON) | {s.id: s.runs_on for s in offer_sources()}


def places(only: RunsOn | None = None, env: Mapping[str, str] = os.environ) -> frozenset[RunsOn]:
    """Which sources this machine reads. НБРМ refuses GitHub's servers, so a workflow never asks."""
    here = EVERYWHERE
    if "true" in (env.get("CI"), env.get("GITHUB_ACTIONS")):
        here = frozenset({"github"})
    return here if only is None else here & {only}


def _read_offers(source: OfferSource, fetcher: Fetcher, now: datetime, stored: Counter) -> Reading:
    reading = Reading(started_at=now)
    status = SourceStatus(
        id=source.id, name=source.name, url=source.url, runs_on=source.runs_on, status="ok"
    )
    try:
        result = source.collect(fetcher, now)
    except Exception as error:  # one broken source must never stop the others
        status.status = "failing"
        status.error = f"{type(error).__name__}: {error}"[:300]
        reading.sources = [status]
        return reading
    reading.offers = result.offers
    reading.unread = result.unread
    if lines := result.problems + [f"`{i}`: {why}" for i, why in result.unread.items()]:
        reading.unreadable[source.id] = lines
    if result.unread:
        status.error = f"{len(result.unread)} offers could not be read: " + "; ".join(
            f"{i}: {why}" for i, why in result.unread.items()
        )
        status.error = status.error[:300]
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
        reading.examples = page_examples(reading.offers, fetcher)
    status.offers, status.skipped = len(result.offers), result.skipped
    status.rejected = len(result.problems) + len(result.unread)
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
        status = SourceStatus(
            id=source_id,
            name=name,
            url=url,
            runs_on=MARKET_RUNS_ON,
            status="ok",
            last_success=now,
        )
        try:
            reading.market += job()
        except Exception as error:
            status.status, status.last_success = "failing", None
            status.error = f"{type(error).__name__}: {error}"[:300]
        reading.sources.append(status)
    return reading


def fetch(
    store: Store,
    now: datetime,
    snapshots: Path | None = None,
    where: frozenset[RunsOn] = EVERYWHERE,
) -> Reading:
    """Read every source of ``where``.

    The banks are read side by side. The sources of one bank take turns and share one client, so
    that no address, ``robots.txt`` included, is asked for twice. So do all the local sources.
    """
    stored = Counter((o.source, o.institution_id) for o in store.offers())
    sources = [s for s in offer_sources() if s.runs_on in where]
    banks: dict[str, list[OfferSource]] = defaultdict(list)
    for source in sources:
        if source.runs_on == "github":
            banks[source.institutions[0]].append(source)
    groups = list(banks.values())
    if "local" in where:
        groups.insert(0, [s for s in sources if s.runs_on == "local"])

    def read(group: list[OfferSource]) -> list[Reading]:
        local = group[0].runs_on == "local"
        with Fetcher(snapshots, once_a_day=local) as fetcher:
            market = [_read_market(fetcher, now, store.market())] if local else []
            return market + [_read_offers(s, fetcher, now, stored) for s in group]

    total = Reading(started_at=now)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for part in chain.from_iterable(pool.map(read, groups)):
            total.offers += part.offers
            total.rejected += part.rejected
            total.unreadable |= part.unreadable
            total.unread |= part.unread
            total.examples |= part.examples
            total.answered += part.answered
            total.sources += part.sources
            total.market += part.market
    return total


def validate(store: Store, reading: Reading, now: datetime) -> Reading:
    """Correct known errors, set aside offers that fail a check, are held back by a reviewer or
    whose promotion is over, and add ЕКС estimates."""
    held, corrections = store.held(), store.corrections()
    accepted: list[Offer] = []
    for offer in reading.offers:
        known = corrections.get(offer.id)
        if known and known.fits(offer):
            values = ", ".join(
                f"{name} {getattr(offer, name)} → {value}" for name, value in known.set.items()
            )
            reading.corrected[offer.id] = f"{values}: {known.reason}"
            offer = known.corrected(offer)
        found = problems(offer, now)
        if reason := held.get((offer.id, offer.rate)):
            found.append(f"held back in data/review.yaml: {reason}")
        if last := ended(offer, now):
            found.append(
                f"its promotion ended on {last:%d.%m.%Y}, so it is stale; if [the bank's page]"
                f"({offer.source_url}) shows that it goes on, correct data/corrections.yaml"
            )
        if found:
            reading.rejected.append(Rejection(offer=offer, problems=found))
            continue
        accepted.append(apr.checked(offer))
    twins = repeated(accepted, store.offers(), now)
    reading.offers = [o for o in accepted if o.id not in twins]
    reading.rejected += [
        Rejection(offer=o, problems=[f"the same loan is published as {twins[o.id]}"])
        for o in accepted
        if o.id in twins
    ]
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
        {r.offer.id for r in reading.rejected} | set(reading.unread),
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

    # Sources that this run did not read keep their last status.
    before, known = store.sources(), runs_on()
    read = {s.id for s in reading.sources}
    kept = [
        status.model_copy(update={"runs_on": known[status.id]})
        for status in before.values()
        if status.id in known and status.id not in read
    ]
    for status in reading.sources:
        if status.last_success is None and status.id in before:
            status.last_success = before[status.id].last_success
    store.save_sources([*reading.sources, *kept])
    return entries


def save_reading(store: Store, reading: Reading) -> None:
    store.write(store.out / "reading.json", dump(reading))


def load_reading(store: Store) -> Reading:
    path = store.out / "reading.json"
    if not path.exists():
        raise SourceError("nothing has been fetched yet: run 'python -m mkfin fetch' first")
    return Reading.model_validate_json(path.read_bytes())
