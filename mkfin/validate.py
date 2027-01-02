"""Sanity checks. An offer that fails goes to the run report, never to the API."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from mkfin.models import Offer
from mkfin.promotions import ended

RATE_LIMITS = {"loan": (0, 25), "leasing": (0, 25), "deposit": (0, 10)}
FEE_LIMIT = 5
APR_LIMIT = 60
AMOUNT_LIMITS_EUR = {"loan": (50, 25_000_000), "leasing": (50, 25_000_000), "deposit": (0, 5e6)}
STALE_AFTER = timedelta(days=30)  # how long an offer stays current without a confirmation
TERM_LIMITS = {"loan": (1, 480), "leasing": (1, 240), "deposit": (1, 120)}
EUR_IN_MKD = 61.5  # fixed: to compare orders of magnitude, and for fixed fees in the ЕКС estimate

# Outside these an amount may be right, so it is published, but a person should look at it.
USUAL_HOUSEHOLD_LOAN_EUR = (1_000, 1_000_000)
USUAL_DEPOSIT_MINIMUM_EUR = 1
USUAL_CURRENCY_GAP = 5  # times, between the same loan in denars and with a euro clause


def is_current(offer: Offer, now: datetime) -> bool:
    """Confirmed in the last 30 days, and not a promotion that is over."""
    return now - offer.checked_at <= STALE_AFTER and ended(offer, now) is None


def problems(offer: Offer, now: datetime) -> list[str]:
    found: list[str] = []
    low, high = RATE_LIMITS[offer.kind]
    for name in ("rate", "rate_max", "rate_later"):
        value = getattr(offer, name)
        if value is not None and not low <= value <= high:
            found.append(f"{name} {value} is outside {low}–{high}%")
    if offer.rate_qualifier == "range" and (offer.rate_max is None or offer.rate_max <= offer.rate):
        found.append("a range needs rate_max above rate")
    for fee in offer.fees or []:
        if fee.percent is not None and fee.percent > FEE_LIMIT:
            found.append(f"fee {fee.name!r} of {fee.percent}% is outside 0–{FEE_LIMIT}%")
    if offer.apr_published is not None:
        if not 0 <= offer.apr_published <= APR_LIMIT:
            found.append(f"published ЕКС {offer.apr_published} is outside 0–{APR_LIMIT}%")
        elif offer.rate_type == "fixed" and offer.apr_published < offer.rate - 0.01:
            found.append(f"published ЕКС {offer.apr_published} is below the rate {offer.rate}")
    found += _amount_problems(offer)
    found += _term_problems(offer)
    if offer.checked_at > now + timedelta(days=1):
        found.append("checked_at is in the future")
    return found


def in_eur(value: float, offer: Offer) -> float:
    return value / EUR_IN_MKD if offer.amount_currency == "MKD" else value


def doubtful_amounts(offers: Iterable[Offer]) -> list[tuple[Offer, str]]:
    """Amounts that may be in the wrong currency. They are reported and never changed."""
    found: list[tuple[Offer, str]] = []
    same_loan: dict[tuple[Any, ...], list[Offer]] = defaultdict(list)
    low, high = USUAL_HOUSEHOLD_LOAN_EUR
    for o in offers:
        if o.kind == "deposit" and o.amount_min:
            if (eur := in_eur(o.amount_min, o)) < USUAL_DEPOSIT_MINIMUM_EUR:
                found.append((o, f"a deposit from about {eur:.2f} EUR"))
        elif o.kind == "loan" and o.segment != "firm" and o.amount_max:
            if not low <= (eur := in_eur(o.amount_max, o)) <= high:
                found.append((o, f"a household loan up to about {eur:,.0f} EUR"))
            terms = (o.institution_id, o.product, o.rate_type, o.term_max_months, o.secured)
            same_loan[(*terms, o.salary_in_bank, o.conditions)].append(o)
    for group in same_loan.values():
        for o in group:
            for other in group:
                pair = (in_eur(o.amount_max, o), in_eur(other.amount_max, other))
                if o.currency < other.currency and max(pair) >= USUAL_CURRENCY_GAP * min(pair):
                    gap = max(pair) / min(pair)
                    found.append((o, f"{gap:.0f} times apart from `{other.id}`"))
    return found


def _amount_problems(offer: Offer) -> list[str]:
    found: list[str] = []
    low, high = AMOUNT_LIMITS_EUR[offer.kind]
    if (offer.amount_min or offer.amount_max) and offer.amount_currency is None:
        found.append("an amount without a currency")
    for name in ("amount_min", "amount_max"):
        value = getattr(offer, name)
        if value is None:
            continue
        euros = in_eur(value, offer)
        minimum = 0 if name == "amount_min" else low
        if not minimum <= euros <= high:
            found.append(f"{name} {value:.0f} {offer.amount_currency} is not plausible")
    if offer.amount_min and offer.amount_max and offer.amount_min > offer.amount_max:
        found.append("amount_min is above amount_max")
    return found


def _term_problems(offer: Offer) -> list[str]:
    found: list[str] = []
    low, high = TERM_LIMITS[offer.kind]
    for name in ("term_min_months", "term_max_months"):
        value = getattr(offer, name)
        if value is not None and not low <= value <= high:
            found.append(f"{name} {value} is outside {low}–{high} months")
    if offer.term_min_months and offer.term_max_months:
        if offer.term_min_months > offer.term_max_months:
            found.append("term_min_months is above term_max_months")
    elif offer.kind == "deposit" and offer.segment == "term" and not offer.term_max_months:
        found.append("a term deposit without a term")
    return found
