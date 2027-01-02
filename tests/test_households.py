"""Household loans on the banks' own pages, read from trimmed copies of 2 January 2027."""

import re
from collections import Counter

import httpx
import pytest
from conftest import NOW, answer

from mkfin import apr
from mkfin.http import Fetcher
from mkfin.sources.household_pages import household_sources
from mkfin.validate import problems

#: id -> first rate, what follows it, longest term, highest amount, fees, СВТ
LOANS = {
    # Комерцијална банка
    "komercijalna consumer-no-insurance": (
        5.1,
        "36m→5.9 stated",
        95,
        2_600_000,
        "2000 + 300",
        5.56,
    ),
    "komercijalna consumer-insurance": (4.9, "36m→5.9 stated", 95, 2_600_000, "2000 + 300", 5.42),
    "komercijalna consumer-online": (5.1, "36m→5.9 stated", 95, 2_600_000, "", 5.53),
    "komercijalna consumer-pensioners-no-insurance": (
        7.43,
        "variable",
        60,
        300_000,
        "2% + 300",
        8.72,
    ),
    "komercijalna consumer-pensioners-life": (7.43, "variable", 95, 600_000, "2% + 300", 8.33),
    "komercijalna consumer-mortgage-no-insurance": (
        4.5,
        "36m→5.733 stated",
        180,
        None,
        "0.75% + 400",
        5.5,
    ),
    "komercijalna consumer-mortgage-life": (
        4.3,
        "36m→5.533 stated",
        180,
        None,
        "0.75% + 400",
        5.29,
    ),
    "komercijalna consumer-green": (6.958, "variable", 95, 25_000, "2% + 500", 7.8),
    "komercijalna consumer-green-mortgage": (6.458, "variable", 180, 50_000, "1.25% + 700", 6.88),
    # TABLE
}


@pytest.fixture(scope="module")
def offers():
    fetcher, found = Fetcher(transport=httpx.MockTransport(answer), delay=0), {}
    for source in household_sources():
        result = source.collect(fetcher, NOW)
        assert result.unread == {}, source.id
        found |= {o.id: apr.checked(o) for o in result.offers}
    return found


def full_id(key: str) -> str:
    return key.replace(" ", "-loan-", 1)


def _later(offer):
    if offer.rate_later:
        return f"{offer.rate_fixed_months}m→{offer.rate_later:g} {offer.rate_later_status}"
    return offer.rate_later_status or offer.rate_type


def _fees(offer):
    if offer.fees is None:
        return None
    return " + ".join(f"{f.percent:g}%" if f.fixed is None else f"{f.fixed:g}" for f in offer.fees)


def test_every_loan_is_listed(offers):
    assert set(offers) == {full_id(key) for key in LOANS}


@pytest.mark.parametrize("key", LOANS)
def test_values(offers, key):
    o = offers[full_id(key)]
    assert LOANS[key] == (
        o.rate, _later(o), o.term_max_months, o.amount_max, _fees(o), o.apr_published,
    )  # fmt: skip


def test_every_offer_is_plausible(offers):
    for offer in offers.values():
        assert problems(offer, NOW) == [], offer.id
        assert not offer.apr_published_too_low, offer.id
        assert offer.rate_qualifier == "exact", offer.id  # no "from" rates
        assert offer.rate > 0, offer.id


def test_both_stages_are_read_from_the_conditions(offers):
    """``conditions`` also holds examples and package rates; none of them may pass for a stage."""
    specs = {s.offer_id(b.institution): s for b in household_sources() for s in b.pages}
    for offer_id, spec in specs.items():
        offer = offers[offer_id]
        if spec.later is None:
            stages = (offer.rate_fixed_months, offer.rate_later, offer.rate_later_status)
            assert stages == (None, None, None), offer_id
            assert offer.rate_type == spec.rate_type
        else:
            assert offer.rate_type == "combined"
            assert offer.rate_fixed_months == spec.later.months, offer_id
            assert offer.rate_later >= offer.rate, offer_id
            assert offer.rate_later_status == ("stated" if spec.later.rate else "minimum"), offer_id


def test_the_apr_is_right_for_both_rates(offers):
    """A published СВТ is close to ours, or the example is for another term or amount."""
    for offer in offers.values():
        if offer.apr_published is not None:
            assert offer.apr_published >= offer.rate, offer.id
            assert re.search(r"СВТ [\d,]+% е (за|без) ", offer.conditions), offer.id


def test_no_loan_is_listed_twice(offers):
    numbers = Counter(
        (o.institution_id, o.segment, o.product, o.rate, _later(o), o.salary_in_bank, o.secured,
         o.term_max_months, o.amount_max, o.conditions)
        for o in offers.values()
    )  # fmt: skip
    assert max(numbers.values()) == 1
