from datetime import timedelta

import pytest
from conftest import NOW
from pydantic import ValidationError

from mkfin.models import Fee
from mkfin.validate import doubtful_amounts, problems


def test_a_normal_offer_passes(make_offer):
    assert problems(make_offer(), NOW) == []


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"rate": 51}, "outside 0–25%"),
        ({"rate": -1}, "outside 0–25%"),
        ({"kind": "deposit", "segment": "term", "rate": 12}, "outside 0–10%"),
        ({"rate_qualifier": "range"}, "needs rate_max"),
        ({"fees": [Fee(name="Обработка", percent=8, period="one_off")]}, "outside 0–5%"),
        ({"apr_published": 70}, "outside 0–60%"),
        ({"apr_published": 3}, "below the rate"),
        ({"amount_max": 5e10}, "not plausible"),
        ({"amount_max": 100}, "not plausible"),
        ({"amount_currency": None}, "without a currency"),
        ({"amount_min": 7_000_000}, "amount_min is above"),
        ({"term_max_months": 900}, "outside 1–480 months"),
        ({"term_min_months": 300}, "term_min_months is above"),
        ({"kind": "deposit", "segment": "term", "term_max_months": None}, "without a term"),
        ({"checked_at": NOW + timedelta(days=3)}, "in the future"),
    ],
)
def test_nonsense_is_caught(make_offer, values, expected):
    assert any(expected in p for p in problems(make_offer(**values), NOW))


DEPOSIT = {"kind": "deposit", "segment": "term", "amount_max": None, "term_max_months": 12}


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"amount_max": 32_000}, "about 520 EUR"),
        ({"amount_max": 6_000_000, "amount_currency": "EUR"}, "about 6,000,000 EUR"),
        ({"amount_max": 32_000, "amount_currency": "EUR"}, None),
        ({"segment": "firm", "amount_max": 3_500_000, "amount_currency": "EUR"}, None),
        (DEPOSIT | {"amount_min": 50}, "about 0.81 EUR"),
        (DEPOSIT | {"amount_min": 50, "amount_currency": "EUR"}, None),
        (DEPOSIT | {"amount_min": 0}, None),
    ],
)
def test_a_doubtful_amount(make_offer, values, expected):
    assert problems(make_offer(**values), NOW) == []  # it is still published
    reasons = [why for _, why in doubtful_amounts([make_offer(**values)])]
    assert [expected in why for why in reasons] == ([True] if expected else [])


def test_the_same_loan_in_two_currencies(make_offer):
    denars = make_offer(amount_max=6_000_000)
    clause = {"id": "clause", "currency": "MKD_EUR", "amount_currency": "EUR"}
    assert doubtful_amounts([denars, make_offer(amount_max=100_000, **clause)]) == []
    ((offer, why),) = doubtful_amounts([make_offer(amount_max=10_000, **clause), denars])
    assert offer is denars and why == "10 times apart from `clause`"


def test_a_combined_rate_may_start_above_the_yearly_cost(make_offer):
    offer = make_offer(rate_type="combined", rate=5, apr_published=4.8)
    assert problems(offer, NOW) == []


def test_a_purpose_needs_its_phrase(make_offer):
    make_offer(segment="firm", purposes=["investment"], purpose_text="за инвестиции")
    for values in (
        {"purposes": ["investment"]},
        {"purpose_text": "за инвестиции"},
        {"purposes": [], "purpose_text": "за инвестиции"},
        {"purposes": ["housing"], "purpose_text": "за стан"},
        {"purposes": ["investment", "investment"], "purpose_text": "за инвестиции"},
    ):
        with pytest.raises(ValidationError):
            make_offer(segment="firm", **values)


def test_required_fields_and_segments(make_offer):
    with pytest.raises(ValidationError):
        make_offer(segment="term")
    with pytest.raises(ValidationError):
        make_offer(source_url="Стопанска банка")
    with pytest.raises(ValidationError):
        make_offer(rate=None)
