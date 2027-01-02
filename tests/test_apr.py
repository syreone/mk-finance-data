from pathlib import Path

import pytest

from mkfin import apr
from mkfin.models import Fee
from mkfin.store import Store
from mkfin.validate import EUR_IN_MKD


def fee(period="one_off", **values):
    return Fee(name="Надомест", period=period, **values)


def test_annuity_matches_a_known_table():
    # 100,000 at 6% for 60 months: the textbook payment is 1,933.28.
    assert apr.annuity(100_000, 6, 60) == pytest.approx(1933.28, abs=0.005)


def test_interest_free_loan_is_split_evenly():
    assert apr.annuity(1200, 0, 12) == 100
    assert apr.estimate_apr(0, 12) == pytest.approx(0, abs=1e-6)


def test_without_fees_the_estimate_is_the_compounded_rate():
    assert apr.estimate_apr(6, 60) == pytest.approx(((1 + 0.06 / 12) ** 12 - 1) * 100, abs=1e-6)


def test_readme_example():
    # 10,000 at 6% for 60 months with a 1% fee upfront: 9,900 received, 193.33 a month.
    assert apr.annuity(10_000, 6, 60) == pytest.approx(193.33, abs=0.005)
    value = apr.estimate_apr(6, 60, [fee(percent=1)], principal=10_000)
    assert value == pytest.approx(6.61, abs=0.005)
    # The definition itself: the payments, discounted at the answer, are worth 9,900.
    i = (1 + value / 100) ** (1 / 12) - 1
    assert sum(193.328 / (1 + i) ** k for k in range(1, 61)) == pytest.approx(9900, abs=0.1)


def test_one_payment_loan_by_hand():
    # Borrow 1,000 less 10, pay back 1,010 a month later: i = 1010 / 990 - 1.
    expected = ((1010 / 990) ** 12 - 1) * 100
    assert apr.estimate_apr(12, 1, [fee(percent=1)], 1000) == pytest.approx(expected, abs=1e-6)


def test_every_fee_raises_the_estimate():
    base = apr.estimate_apr(5, 36)
    yearly = apr.estimate_apr(5, 36, [fee("yearly", percent=0.25)])
    upfront = apr.estimate_apr(5, 36, [fee(fixed=500, fixed_currency="MKD")])
    assert yearly > base
    assert upfront > base


def test_offer_estimates(make_offer):
    exact = apr.for_offer(make_offer(rate=6))
    assert (exact.value, exact.basis, exact.includes_fees) == (6.17, "rate", False)
    span = apr.for_offer(make_offer(rate=5, rate_max=7, rate_qualifier="range", fees=[]))
    assert (span.value, span.basis, span.includes_fees) == (7.23, "upper_bound", True)


@pytest.mark.parametrize(
    "values",
    [
        {"rate_type": "combined"},
        {"term_max_months": None},
        {"kind": "deposit", "segment": "term"},
        {
            "kind": "leasing",
            "segment": "vehicle",
            "amount_max": None,
            "fees": [Fee(name="x", fixed=50, fixed_currency="EUR", period="one_off")],
        },
    ],
)
def test_no_estimate_where_it_would_mislead(make_offer, values):
    assert apr.for_offer(make_offer(**values)) is None


def test_impossible_cash_flows_are_refused():
    with pytest.raises(ValueError):
        apr.monthly_irr(1000, [100])


def test_a_fee_in_another_currency_is_converted(make_offer):
    """As in most housing loans: the limits are in euros and the fees in denars."""
    loan = {"rate": 4.8, "term_max_months": 360, "currency": "MKD_EUR"}
    denars = make_offer(
        **loan,
        amount_max=30_000,
        amount_currency="EUR",
        fees=[fee(fixed=6_150, fixed_currency="MKD")],
    )
    euros = denars.model_copy(update={"fees": [fee(fixed=100, fixed_currency="EUR")]})
    assert apr.for_offer(denars) == apr.for_offer(euros)
    assert apr.for_offer(denars).value > apr.for_offer(make_offer(**loan)).value
    # The other way round: a limit in denars and a fee in euros.
    limit = {"amount_max": 30_000 * EUR_IN_MKD, "amount_currency": "MKD"}
    assert apr.for_offer(euros.model_copy(update=limit)) == apr.for_offer(euros)
    assert denars.fees[0].fixed == 6_150  # the published fee stays as it is


@pytest.mark.parametrize(
    ("segment", "secured", "euros"),
    [
        ("consumer", None, 5_000),
        ("consumer", True, 20_000),
        ("housing", True, 75_000),
        ("firm", True, 50_000),
    ],
)
@pytest.mark.parametrize("currency", ["MKD", "MKD_EUR", "EUR"])
def test_without_a_highest_amount_a_typical_one_is_used(
    make_offer, segment, secured, euros, currency
):
    loan = make_offer(
        segment=segment,
        secured=secured,
        currency=currency,
        amount_max=None,
        amount_currency=None,
        fees=[fee(fixed=5_000, fixed_currency="MKD")],
    )
    typical = {"amount_max": euros, "amount_currency": "EUR"}
    if currency == "MKD":
        typical = {"amount_max": euros * EUR_IN_MKD, "amount_currency": "MKD"}
    assert apr.for_offer(loan) == apr.for_offer(loan.model_copy(update=typical))
    assert apr.checked(loan).amount_max is None  # the published amount stays unknown


def test_a_flag_never_comes_without_an_estimate(make_offer):
    """The bank's example has a term, but the loan has none: nothing to compare it by."""
    offer = apr.checked(
        make_offer(
            rate=3.95,
            rate_type="combined",
            term_max_months=None,
            apr_published=4.0,
            conditions="3,95% фиксна за првите 10 години, потоа 6% променлива; "
            "СВТ 4% е за 75.000 евра на 300 месеци",
        )
    )
    assert offer.rate_later == 6 and apr.for_example(offer).value > 4.1
    assert offer.apr_estimate is None and offer.apr_published_too_low is None


def test_every_flag_in_the_published_data_has_an_estimate():
    """A reader that compares by ``apr_estimate`` must always find it."""
    offers = Store(Path(__file__).parent.parent).offers()
    flagged = [o for o in offers if o.apr_published_too_low]
    assert flagged and all(o.apr_estimate for o in flagged)
