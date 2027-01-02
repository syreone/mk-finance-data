"""ЕКС (effective annual rate) estimate, and the check of the published one.

The borrower receives the principal minus upfront fees and repays monthly
annuities plus any yearly fees. The monthly internal rate of return ``i`` solves

    net = sum(payment_k / (1 + i) ** k)

and the yearly figure is ``(1 + i) ** 12 - 1``. It is always an estimate.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from mkfin.models import AprEstimate, Fee, Offer
from mkfin.stages import with_stages
from mkfin.validate import EUR_IN_MKD

#: How far a published ЕКС may be below ours, in percentage points, before it is flagged.
TOLERANCE = 0.1

#: If a loan has no highest amount, its fixed fees are weighed against one typical amount for its
#: kind, in euros. With percent fees only, the amount makes no difference.
TYPICAL_AMOUNT_EUR = {
    "consumer": 5_000,
    "consumer, secured": 20_000,
    "housing": 75_000,
    "firm": 50_000,
}

#: How ``loan_pages`` names the bank's example in ``conditions``: amount, currency and term.
EXAMPLE = re.compile(r"СВТ [\d,]+% е за ([\d.]+) (ден\.|евра) на (\d+) (месеци|години)")


def annuity(principal: float, yearly_rate: float, months: int) -> float:
    """Monthly payment for a yearly nominal rate given in percent."""
    if months <= 0:
        raise ValueError("months must be positive")
    i = yearly_rate / 100 / 12
    if i == 0:
        return principal / months
    return principal * i / (1 - (1 + i) ** -months)


def monthly_irr(net: float, payments: Sequence[float]) -> float:
    """Monthly rate at which the payments are worth ``net`` today (bisection)."""
    if net <= 0 or sum(payments) < net:
        raise ValueError("payments must be worth at least the net amount")

    def present_value(i: float) -> float:
        value = 0.0
        for payment in reversed(payments):
            value = (value + payment) / (1 + i)
        return value

    low, high = 0.0, 1.0
    if present_value(high) > net:
        raise ValueError("rate is above 100% a month")
    for _ in range(100):
        middle = (low + high) / 2
        if present_value(middle) > net:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def estimate_apr(
    yearly_rate: float,
    months: int,
    fees: Sequence[Fee] = (),
    principal: float = 100_000.0,
    later: tuple[int, float] | None = None,
) -> float:
    """ЕКС in percent. Fixed fees must be in the principal's currency.

    ``later`` is the number of months at ``yearly_rate`` and the rate after them. The payment is
    then worked out again for the remaining balance and term.
    """

    def cost(fee: Fee, balance: float) -> float:
        return balance * (fee.percent or 0) / 100 + (fee.fixed or 0)

    payment = annuity(principal, yearly_rate, months)
    upfront = sum(cost(f, principal) for f in fees if f.period == "one_off")
    payments: list[float] = []
    balance = principal
    for month in range(1, months + 1):
        if later and month == later[0] + 1:
            yearly_rate = later[1]
            payment = annuity(balance, yearly_rate, months - later[0])
        balance -= payment - balance * yearly_rate / 1200
        due = payment
        # A yearly fee is charged on the remaining balance at each anniversary.
        if month % 12 == 0 and month < months:
            due += sum(cost(f, balance) for f in fees if f.period == "yearly")
        payments.append(due)
    i = monthly_irr(principal - upfront, payments)
    return ((1 + i) ** 12 - 1) * 100


def _in_currency(value: float, have: str, want: str) -> float:
    if have == want:
        return value
    return value * EUR_IN_MKD if want == "MKD" else value / EUR_IN_MKD


def _principal(offer: Offer) -> tuple[float, str] | None:
    """The amount of the estimate and its currency: the highest one, or else a typical one."""
    if offer.amount_max and offer.amount_currency:
        return offer.amount_max, offer.amount_currency
    if offer.kind != "loan":
        return None
    secured = offer.segment == "consumer" and offer.secured
    typical = TYPICAL_AMOUNT_EUR[f"{offer.segment}, secured" if secured else offer.segment]
    currency = "MKD" if offer.currency == "MKD" else "EUR"
    return _in_currency(typical, "EUR", currency), currency


def for_offer(offer: Offer) -> AprEstimate | None:
    """Estimate for one offer, or None where one would mislead.

    A loan whose rate changes on the way needs both stages: without the fixed period or the
    later rate there is no estimate for it.
    """
    if offer.kind == "deposit" or not offer.term_max_months:
        return None
    later = None
    if offer.rate_type == "combined" or offer.rate_later_status:
        if (
            offer.rate_fixed_months is None
            or offer.rate_later is None
            or offer.rate_qualifier != "exact"
        ):
            return None
        later = (offer.rate_fixed_months, offer.rate_later)
    fees = offer.fees or []
    found = _principal(offer)
    if found is None and any(f.fixed for f in fees):
        return None  # leasing without an amount
    principal, currency = found or (100_000.0, "EUR")
    fees = [
        f.model_copy(
            update={
                "fixed": _in_currency(f.fixed, f.fixed_currency, currency),
                "fixed_currency": currency,
            }
        )
        if f.fixed and f.fixed_currency
        else f
        for f in fees
    ]
    exact = offer.rate_qualifier == "exact"
    rate = offer.rate if exact else (offer.rate_max or offer.rate)
    value = estimate_apr(rate, offer.term_max_months, fees, principal, later)
    basis = "rate" if exact else "upper_bound"
    if later:
        basis = "minimum_later_rate" if offer.rate_later_status == "minimum" else "both_rates"
    return AprEstimate(
        value=round(value, 2),
        basis=basis,
        includes_fees=offer.fees is not None,
        term_months=offer.term_max_months,
    )


def for_example(offer: Offer) -> AprEstimate | None:
    """Our ЕКС for the amount and term of the bank's own example, if ``conditions`` names it.

    A later rate weighs less in a short loan, so an example is not compared with the longest term.
    """
    example = EXAMPLE.search(offer.conditions or "")
    if not example:
        return None
    amount, currency, term, unit = example.groups()
    return for_offer(
        offer.model_copy(
            update={
                "amount_max": float(amount.replace(".", "")),
                "amount_currency": "EUR" if currency == "евра" else "MKD",
                "term_max_months": int(term) * (12 if unit == "години" else 1),
            }
        )
    )


def published_too_low(offer: Offer) -> bool | None:
    """Is the published ЕКС below ours for the two rate stages and the fees we know of?

    Never true without ``apr_estimate``: that is the value to compare the loan by instead.
    """
    if offer.apr_published is None or offer.apr_estimate is None or offer.rate_later is None:
        return None
    estimate = for_example(offer) or offer.apr_estimate
    if round(estimate.value - offer.apr_published, 2) > TOLERANCE:
        return True
    # Above the least possible ЕКС is not the same as right.
    return None if estimate.basis == "minimum_later_rate" else False


def checked(offer: Offer) -> Offer:
    """The offer with every field we work out ourselves. ``apr_published`` is never touched."""
    offer = with_stages(offer)
    offer = offer.model_copy(update={"apr_estimate": for_offer(offer)})
    return offer.model_copy(update={"apr_published_too_low": published_too_low(offer)})


def shown(offer: Offer) -> float | None:
    """The ЕКС to rank by: the published one, or ours where that one is too low or missing."""
    if offer.apr_published is not None and not offer.apr_published_too_low:
        return offer.apr_published
    return offer.apr_estimate.value if offer.apr_estimate else None
