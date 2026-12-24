"""Sanity checks. An offer that fails goes to the run report, never to the API."""

from __future__ import annotations

from datetime import datetime, timedelta

from mkfin.models import Offer

RATE_LIMITS = {"loan": (0, 25), "leasing": (0, 25), "deposit": (0, 10)}
FEE_LIMIT = 5
APR_LIMIT = 60
AMOUNT_LIMITS_EUR = {"loan": (50, 25_000_000), "leasing": (50, 25_000_000), "deposit": (0, 5e6)}
TERM_LIMITS = {"loan": (1, 480), "leasing": (1, 240), "deposit": (1, 120)}
EUR_IN_MKD = 61.5  # only to compare orders of magnitude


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


def _amount_problems(offer: Offer) -> list[str]:
    found: list[str] = []
    low, high = AMOUNT_LIMITS_EUR[offer.kind]
    if (offer.amount_min or offer.amount_max) and offer.amount_currency is None:
        found.append("an amount without a currency")
    for name in ("amount_min", "amount_max"):
        value = getattr(offer, name)
        if value is None:
            continue
        in_eur = value / EUR_IN_MKD if offer.amount_currency == "MKD" else value
        minimum = 0 if name == "amount_min" else low
        if not minimum <= in_eur <= high:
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
