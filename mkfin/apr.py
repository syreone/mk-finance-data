"""ЕКС (effective annual rate) estimate.

The borrower receives the principal minus upfront fees and repays monthly
annuities plus any yearly fees. The monthly internal rate of return ``i`` solves

    net = sum(payment_k / (1 + i) ** k)

and the yearly figure is ``(1 + i) ** 12 - 1``. It is always an estimate.
"""

from __future__ import annotations

from collections.abc import Sequence

from mkfin.models import AprEstimate, Fee, Offer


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
    yearly_rate: float, months: int, fees: Sequence[Fee] = (), principal: float = 100_000.0
) -> float:
    """ЕКС in percent. Fixed fees must be in the principal's currency."""

    def cost(fee: Fee, balance: float) -> float:
        return balance * (fee.percent or 0) / 100 + (fee.fixed or 0)

    payment = annuity(principal, yearly_rate, months)
    upfront = sum(cost(f, principal) for f in fees if f.period == "one_off")
    payments: list[float] = []
    balance = principal
    for month in range(1, months + 1):
        balance -= payment - balance * yearly_rate / 1200
        due = payment
        # A yearly fee is charged on the remaining balance at each anniversary.
        if month % 12 == 0 and month < months:
            due += sum(cost(f, balance) for f in fees if f.period == "yearly")
        payments.append(due)
    i = monthly_irr(principal - upfront, payments)
    return ((1 + i) ** 12 - 1) * 100


def for_offer(offer: Offer) -> AprEstimate | None:
    """Estimate for one offer, or None where one would mislead.

    A combined rate changes after the fixed period to a level that is not
    published as data, so no estimate is made for it.
    """
    if offer.kind == "deposit" or offer.rate_type == "combined" or not offer.term_max_months:
        return None
    fees = offer.fees or []
    if any(f.fixed for f in fees) and (
        offer.amount_max is None
        or {f.fixed_currency for f in fees if f.fixed} != {offer.amount_currency}
    ):
        return None
    exact = offer.rate_qualifier == "exact"
    rate = offer.rate if exact else (offer.rate_max or offer.rate)
    value = estimate_apr(rate, offer.term_max_months, fees, offer.amount_max or 100_000.0)
    return AprEstimate(
        value=round(value, 2),
        basis="rate" if exact else "upper_bound",
        includes_fees=offer.fees is not None,
        term_months=offer.term_max_months,
    )
