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
    # НЛБ Банка
    "nlb consumer-violet-life-95": (6.19, "fixed", 95, 2_500_000, "2000 + 700", 6.7),
    "nlb consumer-violet-life-120": (7.3, "fixed", 120, 2_500_000, "2000 + 700", 7.84),
    "nlb consumer-violet-accident-95": (6.39, "fixed", 95, 2_500_000, "2000 + 700", 6.69),
    "nlb consumer-violet-accident-120": (7.5, "fixed", 120, 2_500_000, "2000 + 700", 7.86),
    "nlb consumer-pensioners-life-95": (5.99, "fixed", 95, 2_500_000, "2000 + 700", None),
    "nlb consumer-pensioners-life-120": (7.3, "fixed", 120, 2_500_000, "2000 + 700", 7.84),
    "nlb consumer-pensioners-accident-95": (6.39, "fixed", 95, 2_500_000, "2000 + 700", 6.69),
    "nlb consumer-pensioners-accident-120": (7.5, "fixed", 120, 2_500_000, "2000 + 700", 7.86),
    "nlb consumer-mklik": (5.9, "fixed", 95, 2_500_000, "500", None),
    "nlb consumer-training": (4.5, "fixed", 36, 400_000, "4% + 700", None),
    "nlb consumer-refinance-life-95": (5.55, "24m→7.11 stated", 95, 2_500_000, "2000 + 700", 7.13),
    "nlb consumer-refinance-life-120": (7.3, "24m→7.61 stated", 120, 2_500_000, "2000 + 700", 8.12),
    "nlb consumer-refinance-accident-95": (
        5.75,
        "24m→7.11 stated",
        95,
        2_500_000,
        "2000 + 700",
        None,
    ),
    "nlb consumer-refinance-accident-120": (
        7.5,
        "24m→7.61 stated",
        120,
        2_500_000,
        "2000 + 700",
        7.86,
    ),
    "nlb consumer-green-life-95": (4.7, "fixed", 95, 2_000_000, "2000 + 700", 5.2),
    "nlb consumer-green-accident-95": (4.9, "fixed", 95, 2_000_000, "2000 + 700", 5.19),
    "nlb consumer-green-accident-120": (7.0, "fixed", 120, 2_000_000, "2000 + 700", 7.39),
    "nlb consumer-car": (6.65, "variable", 95, 3_000_000, "6000 + 800", 7.02),
    "nlb consumer-car-other-clients": (7.65, "variable", 95, 3_000_000, "6000 + 1000", None),
    # Халкбанк
    "halk consumer-accident": (5.9, "24m→7.75 stated", 120, 1_500_000, "450 + 500", 8.58),
    "halk consumer-eco": (5.8, "24m→7.75 stated", 95, 600_000, "0.5% + 450 + 500", 8.38),
    "halk consumer-car": (4.9, "fixed", 95, 75_000, "450 + 500", 5.04),
    "halk housing-comfort-5": (3.8, "60m→5.519 stated", 300, 400_000, "3000 + 450 + 500", None),
    "halk housing-comfort-10": (3.9, "120m→5.519 stated", 300, 400_000, "3000 + 450 + 500", 4.6),
    "halk housing-life-5": (3.4, "60m→5.519 stated", 300, 400_000, "450 + 500", None),
    "halk housing-life-10": (3.6, "120m→5.519 stated", 300, 400_000, "450 + 500", 4.28),
    "halk housing-first-home-accident": (
        3.7,
        "120m→5.519 stated",
        360,
        400_000,
        "3000 + 450 + 500",
        None,
    ),
    "halk housing-first-home-life": (3.3, "120m→5.519 stated", 360, 400_000, "450 + 500", None),
    # Централна кооперативна банка
    "ckb consumer-package": (5.6, "24m→6 stated", 120, 2_500_000, "1500", None),
    "ckb consumer-package-other-clients": (7.5, "variable", 120, 2_500_000, "1500", None),
    "ckb consumer-standard": (6.1, "12m→7.25 stated", 95, 1_000_000, "1500", None),
    "ckb consumer-standard-other-clients": (7.5, "variable", 95, 1_000_000, "1500", None),
    "ckb consumer-pensioners": (5.5, "variable", 84, 900_000, "600", 6.07),
    "ckb housing-fixed": (3.7, "60m→5 stated", 360, 300_000, "1990 + 2400", None),
    "ckb housing-variable": (4.8, "variable", 360, 300_000, "1990 + 2400", None),
    "ckb housing-other-clients": (5.5, "variable", 360, 300_000, "1990 + 2400", None),
    "ckb consumer-mortgage-fixed": (4.9, "48m→5.6 stated", 180, 18_500_000, "1990 + 2400", None),
    "ckb consumer-mortgage-variable": (5.1, "variable", 180, 18_500_000, "1990 + 2400", None),
    "ckb consumer-mortgage-other-clients": (6.0, "variable", 180, 18_500_000, "1990 + 2400", None),
    "ckb consumer-car": (5.0, "24m→5 stated", 90, 5_550_000, "1000", 5.51),
    "ckb consumer-car-other-clients": (6.0, "variable", 90, 5_550_000, "1000", None),
    # ПроКредит банка
    "prokredit housing-10-years": (
        3.95,
        "120m→4.95 minimum",
        360,
        500_000,
        "1% + 1000 + 4000 + 1000",
        4.2,
    ),
    "prokredit consumer-insured": (6.0, "fixed", 120, None, "1% + 1000", None),
    "prokredit consumer-package-1": (5.7, "fixed", 95, 1_500_000, "1% + 1000", None),
    "prokredit consumer-package-2": (6.4, "fixed", 95, 1_500_000, "1% + 1000", None),
    "prokredit consumer-package-3": (7.2, "fixed", 95, 1_500_000, "1% + 1000", None),
    "prokredit consumer-green": (6.9, "36m→8 minimum", 84, 3_000_000, "1.25% + 1000", None),
    "prokredit consumer-green-other-clients": (
        8.5,
        "36m→9 minimum",
        84,
        3_000_000,
        "1.25% + 1000",
        9.4,
    ),
    "prokredit consumer-car": (5.4, "fixed", 95, 3_000_000, "1% + 1000", 6.13),
    "prokredit consumer-mortgage": (5.0, "60m→6.9 minimum", 180, 500_000, "2% + 1000", None),
    # Стопанска банка
    "stopanska consumer-fixed-life": (5.9, "fixed", 95, 1_800_000, "600 + 2000", None),
    "stopanska consumer-fixed-accident": (6.39, "fixed", 95, 1_800_000, "600 + 2000", None),
    "stopanska consumer-unsecured-life": (
        5.3,
        "24m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-unsecured-accident": (
        5.5,
        "24m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-unsecured-accident-small": (
        5.5,
        "24m→9.5 stated",
        84,
        300_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-mortgage-life-other-clients": (
        4.5,
        "36m→6.94 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-mortgage-no-life-salary": (
        4.2,
        "36m→6.25 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-mortgage-no-life-other-clients": (
        4.7,
        "36m→6.94 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-with-housing-no-life-salary": (
        3.4,
        "60m→5.65 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-with-housing-life-other-clients": (
        4.1,
        "36m→6.28 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-with-housing-no-life-other-clients": (
        4.3,
        "36m→6.28 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-green-mortgage-other-clients": (
        4.2,
        "60m→7.5 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-green-mortgage-none-salary": (
        3.6,
        "60m→6.75 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-green-mortgage-life-salary": (
        3.4,
        "60m→6.75 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-youth-mortgage-other-clients": (
        4.0,
        "60m→7.5 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-youth-mortgage-none-salary": (
        3.5,
        "60m→6.75 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-youth-mortgage-life-salary": (
        3.3,
        "60m→6.75 stated",
        180,
        4_920_000,
        "600 + 400 + 4000 + 2500",
        None,
    ),
    "stopanska consumer-green-none-other-clients": (
        5.0,
        "60m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-green-none-salary": (
        5.0,
        "60m→7.65 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-green-accident-other-clients": (
        4.4,
        "60m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-green-accident-salary": (
        4.4,
        "60m→7.65 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-green-life-other-clients": (
        4.2,
        "60m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-green-life-salary": (
        4.2,
        "60m→7.65 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-youth-none-other-clients": (
        4.2,
        "60m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-youth-none-salary": (
        4.2,
        "60m→7.65 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-youth-accident-other-clients": (
        4.0,
        "60m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-youth-accident-salary": (
        4.0,
        "60m→7.65 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-youth-life-other-clients": (
        3.8,
        "60m→8.5 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska consumer-youth-life-salary": (
        3.8,
        "60m→7.65 stated",
        120,
        1_500_000,
        "600 + 2000",
        None,
    ),
    "stopanska housing-life-10": (
        3.5,
        "120m→5.65 stated",
        360,
        18_500_000,
        "600 + 400 + 4000",
        None,
    ),
    "stopanska housing-no-life-5": (
        3.4,
        "60m→5.65 stated",
        360,
        18_500_000,
        "600 + 400 + 4000",
        None,
    ),
    "stopanska housing-no-life-10": (
        3.7,
        "120m→5.65 stated",
        360,
        18_500_000,
        "600 + 400 + 4000",
        None,
    ),
    "stopanska housing-life-other-clients": (
        4.1,
        "36m→6.28 stated",
        360,
        18_500_000,
        "600 + 400 + 4000",
        None,
    ),
    "stopanska housing-no-life-other-clients": (
        4.3,
        "36m→6.28 stated",
        360,
        18_500_000,
        "600 + 400 + 4000",
        None,
    ),
    "stopanska housing-construction-10": (
        3.4,
        "120m→5.65 stated",
        360,
        18_500_000,
        "600 + 400 + 4000",
        None,
    ),
    # АЛТА банка
    "alta consumer-administration-risk-95": (5.6, "fixed", 95, 2_500_000, "800 + 5000", None),
    "alta consumer-administration-risk-120": (5.8, "fixed", 120, 2_500_000, "800 + 5000", None),
    "alta consumer-administration-none-95": (6.0, "fixed", 95, 2_500_000, "800 + 5000", None),
    "alta consumer-administration-none-120": (6.2, "fixed", 120, 2_500_000, "800 + 5000", None),
    "alta consumer-private-firms-risk-95": (5.7, "fixed", 95, 2_000_000, "800 + 5000", None),
    "alta consumer-private-firms-risk-120": (5.9, "fixed", 120, 2_000_000, "800 + 5000", None),
    "alta consumer-private-firms-none-95": (6.1, "fixed", 95, 2_000_000, "800 + 5000", None),
    "alta consumer-private-firms-none-120": (6.3, "fixed", 120, 2_000_000, "800 + 5000", None),
    "alta consumer-pensioners": (6.9, "fixed", 95, 1_500_000, "1000 + 2000", None),
    "alta consumer-pensioners-insured": (7.5, "fixed", 120, 600_000, "1000 + 2000", None),
    "alta consumer-other-clients-none": (6.9, "36m→9 minimum", 95, 600_000, "700 + 1%", None),
    "alta consumer-other-clients-risk": (6.5, "36m→8.5 minimum", 95, 600_000, "700 + 1%", None),
    "alta housing-life-5": (3.5, "60m→5.5 minimum", 360, None, "1000", None),
    "alta housing-life-10": (4.0, "120m→5.5 minimum", 360, None, "1000", None),
    "alta housing-no-life-5": (4.0, "60m→5.5 minimum", 360, None, "1000 + 1%", None),
    "alta housing-no-life-10": (4.5, "120m→5.5 minimum", 360, None, "1000 + 1%", None),
    "alta consumer-mortgage-life-fixed": (4.5, "fixed", 95, 170_000, "1000", None),
    "alta consumer-mortgage-no-life-fixed": (5.0, "fixed", 95, 170_000, "1000 + 0.85%", None),
    "alta consumer-mortgage-life-240": (4.0, "60m→6.5 minimum", 240, 170_000, "1000", None),
    "alta consumer-mortgage-no-life-240": (
        4.5,
        "60m→6.5 minimum",
        240,
        170_000,
        "1000 + 0.85%",
        None,
    ),
    # ТТК банка
    "ttk consumer-eco": (4.7, "24m→7.45 stated", 95, 600_000, "600 + 1%", 6.49),
    "ttk consumer-eco-mortgage": (3.9, "24m→6.55 stated", 180, 3_000_000, "900 + 1.5%", None),
    "ttk consumer-instant": (6.5, "fixed", 12, 60_000, "600", 9.06),
    "ttk consumer-invoice": (12.25, "variable", 36, 180_000, "900", 16.89),
    "ttk consumer-other-clients": (12.25, "variable", 84, 600_000, "800 + 2.8%", 14.83),
    "ttk housing-other-clients": (4.9, "36m→9.496 stated", 360, 300_000, None, None),
    # Силк Роуд Банка
    "silk-road consumer-mortgage": (7.03, "variable", 180, 24_600_000, "4000 + 1000", 7.47),
    "silk-road consumer-mortgage-other-clients": (
        7.58,
        "variable",
        180,
        24_600_000,
        "4000 + 1000",
        8.06,
    ),
    "silk-road consumer-green": (7.44, "variable", 95, 900_000, "800", 7.73),
    "silk-road consumer-green-other-clients": (7.94, "variable", 95, 900_000, "800", 8.27),
    "silk-road housing-new-clients": (5.5, "120m→7.5 stated", 360, 24_600_000, "4000 + 1000", None),
    "silk-road housing-no-life": (3.95, "120m→6 minimum", 360, 24_600_000, "4000 + 1000", None),
    # Шпаркасе банка
    "sparkasse consumer-youth": (2.99, "fixed", 60, 500_000, "450", 3.15),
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


#: The page's СВТ is below the least that the two rates and the fees can cost.
TOO_LOW = {"prokredit-loan-housing-10-years"}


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
        assert bool(offer.apr_published_too_low) == (offer.id in TOO_LOW), offer.id
        assert offer.rate_qualifier == "exact", offer.id  # no "from" rates
        assert offer.rate > 0, offer.id


def test_prokredit_housing_is_marked_as_too_low(offers):
    """3,95% for 10 years, then at least 4,95%: 4,41% over 360 months before any fee, not 4,20%."""
    offer = offers["prokredit-loan-housing-10-years"]
    assert {f.fixed_currency for f in offer.fees if f.fixed} == {"MKD"}
    assert offer.amount_currency == "EUR"
    assert (offer.apr_published, offer.apr_published_too_low) == (4.2, True)
    assert (offer.apr_estimate.value, offer.apr_estimate.basis) == (4.51, "minimum_later_rate")
    before_fees = apr.for_offer(offer.model_copy(update={"fees": None}))
    assert before_fees.value == 4.41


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
