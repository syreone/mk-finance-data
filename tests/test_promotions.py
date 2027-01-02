"""An offer stops being current the day after the last day of its own promotion."""

import json
import shutil
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import ROOT

from mkfin import pipeline
from mkfin.build import build, split_by_age
from mkfin.pipeline import Reading
from mkfin.promotions import ended, last_day
from mkfin.report import run_report
from mkfin.twins import repeated

TTK_MORTGAGE = (
    "Наменски хипотекарен кредит со ризико животно осигурување - во промотивен период до "
    "28.02.2027 година 3,10% фиксна во првите 5 години, 5,596% (6м ЕУРИБОР + 3,00 процентни "
    "поени, не пониска од 4,50%) годишна, променлива по истекот на првите 5 години."
)


@pytest.mark.parametrize(
    ("conditions", "expected"),
    [
        (
            "Промо ФИКС СМАРТ со ризико животно осигурување - во промотивен период до "
            "31.01.2027 година",
            date(2027, 1, 31),
        ),
        (
            "ПРОМО ФИКС 15 - во промотивен период до 31.01.2027 година; Месечна исплата на "
            "камата или припис кон штедниот влог; Преност на платежна сметка на крајот од "
            "периодот на орочување.",
            date(2027, 1, 31),
        ),
        (TTK_MORTGAGE, date(2027, 2, 28)),
        (
            "дополнителни услови: дозволено пречекорување. Важност на промотивен период до "
            "31.12.2026.",
            date(2026, 12, 31),
        ),
        (
            "Понудата се однесува на промотивен орочен депозит, преку мобилно банкарство со "
            "важност до 31.12.2026",
            date(2026, 12, 31),
        ),
        (
            "Промотивен депозит орочен преку шалтер ; припис на камата месечно и рочно ; со "
            "важност до 31.08.2026",
            date(2026, 8, 31),
        ),
        ("во промотивен период до 1.2.2027", date(2027, 2, 1)),
        ("Промоција до 31.01.2027, продолжена до 28.02.2027", date(2027, 2, 28)),
    ],
)
def test_the_last_day_is_read_from_the_text(make_offer, conditions, expected):
    assert last_day(make_offer(conditions=conditions)) == expected


@pytest.mark.parametrize(
    "conditions",
    [
        None,
        "промо",
        "Промотивна понуда, без објавен краен датум; провизија најмногу 150.000 ден.",
        "во промотивен период до 31.02.2027",
        # a first day, not a last one
        "без можност за дополнителни уплати - промотивен производ со важност од 01.10.2026",
        # ТТК „СУПЕР станбен 5“ and Силк Роуд: only the fee is a promotion
        "сопствено учество од 10%; надомест за одобрување од 0,5% (најмалку 6.000, најмногу "
        "10.000 ден.) до 31.01.2027; без надомест за обработка и администрирање",
        "0,50% мин. 6.000 денари макс. 10.000 денари надоместок за одобрување кредит во "
        "промотивен период до 31.1.2027",
        "Сопствено учество од 10%; Без надоместок за проценка, промотивно до 31.12.2026",
        # Стопанска: only the notary's costs are paid
        "ПРОМОТИВНО Сите апликации примени од 01.10.2026 до 31.12.2026 добиваат: 100% покривање "
        "на нотарските трошоци",
        # the last day of something else
        "Промотивен кредит; отплата најдоцна до 30.11.2028",
        "Промотивна каматна стапка; 6м ЕУРИБОР од 3,162% важи до 30.06.2027",
        "страницата не кажува дали има надомест за исплата по 31.12.2026",
    ],
)
def test_other_dates_do_not_count(make_offer, conditions):
    assert last_day(make_offer(conditions=conditions)) is None


def test_the_promotion_can_be_in_the_name(make_offer):
    offer = make_offer(product="Промотивен кредит", conditions="Важи до 31.01.2027")
    assert last_day(offer) == date(2027, 1, 31)


@pytest.mark.parametrize(
    ("now", "over"),
    [
        (datetime(2027, 1, 30, 12, tzinfo=UTC), False),
        (datetime(2027, 1, 31, 12, tzinfo=UTC), False),
        (datetime(2027, 1, 31, 22, 59, tzinfo=UTC), False),  # 23:59 in Skopje
        (datetime(2027, 1, 31, 23, 0, tzinfo=UTC), True),  # midnight in Skopje
        (datetime(2027, 2, 1, 5, tzinfo=UTC), True),
    ],
)
@pytest.mark.parametrize("source", ["nbrm-portal-loans", "nlb-household-loans"])
def test_before_on_and_after_the_last_day(store, make_offer, now, over, source):
    """Also for a loan from the bank's own page, and however lately it was confirmed."""
    offer = make_offer(
        source=source,
        conditions="Промо ФИКС - во промотивен период до 31.01.2027 година",
        checked_at=now - timedelta(hours=1),
    )
    other = make_offer(id="nlb-loan-other", source=source, checked_at=now - timedelta(hours=1))
    assert ended(offer, now) == (date(2027, 1, 31) if over else None)

    current, stale = split_by_age([offer, other], now)
    assert [o.id for o in stale] == ([offer.id] if over else [])
    assert all(o.status == "stale" for o in stale) and other in current

    store.save_offers([offer, other])
    read = [o.model_copy(update={"checked_at": now}) for o in (offer, other)]
    reading = Reading(started_at=now, offers=read, answered=[(source, "nlb")])
    reading = pipeline.validate(store, reading, now)
    diff = pipeline.difference(store, reading)
    assert not diff.needs_review  # it is neither changed nor removed: a person decides
    assert [o.id for o in diff.untouched] == ([offer.id] if over else [])
    report = run_report(store, reading, diff)
    assert ("its promotion ended on 31.01.2027" in report) is over

    pipeline.apply(store, reading, accept_changes=False)
    checked = {o.id: o.checked_at for o in store.offers()}
    assert checked == {offer.id: offer.checked_at if over else now, other.id: now}


def test_an_extended_promotion_waits_for_a_person_and_is_then_current(store, make_offer):
    now = datetime(2027, 2, 1, 12, tzinfo=UTC)
    text = "Промо ФИКС - во промотивен период до {} година"
    old = make_offer(conditions=text.format("31.01.2027"), checked_at=now - timedelta(days=1))
    new = old.model_copy(update={"conditions": text.format("28.02.2027"), "checked_at": now})
    store.save_offers([old])
    reading = Reading(started_at=now, offers=[new], answered=[(old.source, "nlb")])
    reading = pipeline.validate(store, reading, now)
    pipeline.apply(store, reading, accept_changes=False)
    assert split_by_age(store.offers(), now)[0] == []
    pipeline.apply(store, reading, accept_changes=True)
    assert [o.conditions for o in split_by_age(store.offers(), now)[0]] == [new.conditions]


def test_a_promotion_that_is_over_hides_no_loan_on_the_banks_page(make_offer):
    now = datetime(2027, 2, 1, 12, tzinfo=UTC)
    portal = make_offer(
        segment="consumer", conditions="во промотивен период до 31.01.2027", checked_at=now
    )
    page = portal.model_copy(
        update={"id": "nlb-page", "source": "nlb-household-loans", "conditions": None}
    )
    assert repeated([page], [portal], now - timedelta(days=1)) == {"nlb-page": portal.id}
    assert repeated([page], [portal], now) == {}


PROKREDIT = "prokredit-loan-general-mkd-fixed-95m-unsecured-salary-f3e974"


def test_the_refinancing_loan_of_prokredit_is_corrected(store, make_offer):
    """The portal does not say that the 5,5% is for refinancing, nor that it goes on."""
    shutil.copy(ROOT / "data" / "corrections.yaml", store.data)
    row = store.corrections()[PROKREDIT]
    now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    portal = make_offer(
        id=PROKREDIT,
        institution_id="prokredit",
        segment="consumer",
        product="Потрошувачки кредит (ненаменски)",
        amount_max=1_500_000,
        apr_published=6.03,
        checked_at=now,
        **row.when,
    )
    assert ended(portal, now) == date(2026, 12, 31)

    def read(offer, day):
        return pipeline.validate(store, Reading(started_at=day, offers=[offer]), day)

    (offer,) = read(portal, now).offers
    assert offer.product == "Потрошувачки кредит за рефинансирање (наменски)"
    assert (offer.rate, offer.amount_max, offer.apr_published) == (5.5, 1_500_000, 6.03)
    assert "најмалку 70%" in offer.conditions and last_day(offer) == date(2027, 1, 31)
    assert "под 300.000 ден. банката ги применува условите од Пакет 3 (7,2%)" in offer.conditions
    assert offer.amount_min is None and offer.rate_later is None  # 7,2% is not a later rate
    (rejection,) = read(portal, datetime(2027, 2, 1, 12, tzinfo=UTC)).rejected
    assert "its promotion ended on 31.01.2027" in rejection.problems[0]

    # The proof is for 5,5% only: another rate does not get the new day.
    other = portal.model_copy(update={"rate": 5.9})
    assert not read(other, now).corrected


def test_the_published_files(store, make_offer):
    now = datetime(2027, 2, 1, 5, tzinfo=UTC)
    offer = make_offer(conditions="во промотивен период до 31.01.2027", checked_at=now)
    store.save_offers([offer])

    def ids(name):
        return [o["id"] for o in json.loads((store.root / "v1" / name).read_text())["items"]]

    build(store, now - timedelta(days=1))
    assert (ids("loans.json"), ids("loans/housing.json")) == ([offer.id], [offer.id])
    assert ids("loans-stale.json") == []
    build(store, now)
    assert (ids("loans.json"), ids("loans/housing.json")) == ([], [])
    assert ids("loans-stale.json") == [offer.id]
