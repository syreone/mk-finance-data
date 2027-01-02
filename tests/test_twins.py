"""No household loan is published twice, from НБРМ's portal and from its bank's page."""

from datetime import timedelta

import pytest
from conftest import NOW, ROOT

from mkfin import pipeline
from mkfin.pipeline import Reading
from mkfin.store import Store
from mkfin.twins import PORTAL, repeated, same_loan

PAGE = {
    "id": "komercijalna-loan-consumer-insurance",
    "institution_id": "komercijalna",
    "segment": "consumer",
    "product": "Потрошувачки кредит (ненаменски)",
    "rate": 4.9,
    "rate_type": "combined",
    "amount_max": 2_600_000,
    "term_max_months": 95,
    "salary_in_bank": True,
    "secured": False,
    "conditions": "4,9% фиксна за првите 3 години, потоа 5,9% променлива; Со осигурување",
    "source": "komercijalna-household-loans",
}
#: The same loan as the portal words it: an older limit, and no fixed period that can be read.
ROW = PAGE | {
    "id": "komercijalna-loan-general-mkd-combined-95m",
    "amount_max": 2_000_000,
    "secured": True,
    "conditions": "Кредит со осигурување. Потоа променлива стапка 5,9%",
    "source": PORTAL,
}


@pytest.fixture
def page(make_offer):
    return make_offer(**PAGE)


@pytest.fixture
def row(make_offer):
    return make_offer(**ROW)


def test_the_same_loan_in_other_words(page, row):
    assert same_loan(page, row) and same_loan(row, page)


@pytest.mark.parametrize(
    "other",
    [
        {"rate": 5.1},
        {"conditions": "Потоа променлива стапка 7,65%"},
        {"rate_type": "fixed", "conditions": None},
        {"salary_in_bank": False},
        {"product": "Потрошувачки кредит за пензионери"},
        {"segment": "housing"},
        {"institution_id": "nlb"},
        {"term_max_months": 120},  # and another highest amount
    ],
)
def test_other_loans(page, make_offer, other):
    assert not same_loan(page, make_offer(**ROW | other))


def test_a_first_home_term_or_a_rounded_amount_hides_nothing(make_offer):
    housing = {"segment": "housing", "product": "Станбен кредит", "secured": True}
    page = make_offer(**PAGE | housing | {"term_max_months": 360, "amount_max": 18_500_000})
    limit = {"amount_max": 300_000, "amount_currency": "EUR", "term_max_months": 300}
    assert same_loan(page, make_offer(**ROW | housing | limit))


def test_a_new_portal_loan_that_is_read_from_a_page_is_refused(store, page, row):
    store.save_offers([page])
    reading = pipeline.validate(store, Reading(started_at=NOW, offers=[row]), NOW)
    assert reading.offers == []
    (refused,) = reading.rejected
    assert refused.offer.id == row.id and page.id in refused.problems[0]
    reading.answered = [(PORTAL, "komercijalna")]
    diff = pipeline.difference(store, reading)
    assert not diff.needs_review and [o.id for o in diff.untouched] == [page.id]


def test_the_portal_keeps_the_loans_it_confirms(store, page, row):
    store.save_offers([row])
    reading = pipeline.validate(store, Reading(started_at=NOW, offers=[page]), NOW)
    assert [r.offer.id for r in reading.rejected] == [page.id]
    # Both new, in one run: the portal's stays.
    assert repeated([page, row], [], NOW) == {page.id: row.id}


def test_a_portal_loan_that_went_stale_makes_room(page, row):
    old = row.model_copy(update={"checked_at": NOW - timedelta(days=31)})
    assert repeated([page], [old], NOW) == {}
    # Confirmed again later, it does not come back beside the loan from the page.
    assert repeated([row], [old, page], NOW) == {row.id: page.id}


def test_no_published_loan_is_there_twice():
    offers = [o for o in Store(ROOT).offers() if o.kind == "loan"]
    for row in (o for o in offers if o.source == PORTAL):
        for page in (o for o in offers if o.source != PORTAL):
            assert not same_loan(row, page), (row.id, page.id)
