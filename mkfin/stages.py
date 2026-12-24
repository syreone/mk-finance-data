"""Read the two stages of a loan rate from its conditions.

НБРМ's portal has one rate per loan. For a loan that is fixed at first and changes later, the
length of the fixed period and the later rate are only in the free text, worded differently by
every bank. What the text does not say clearly stays unknown: nothing here is a guess, and no
index (ЕУРИБОР, НРКС) is ever filled in from elsewhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from mkfin.models import Offer
from mkfin.sources.base import parse_percent

WORDS = {
    "една": 1, "две": 2, "три": 3, "четири": 4, "пет": 5, "шест": 6, "седум": 7, "осум": 8,
    "девет": 9, "десет": 10,
}  # fmt: skip
NUMBER = rf"(\d{{1,3}}|{'|'.join(WORDS)})"
UNIT = r"(годин\w*|месец\w*|м\b)"
PERCENT = r"(\d{1,2}(?:[.,]\d{1,3})?)\s?%"

FIRST = rf"првите\s+{NUMBER}\s*{UNIT}"
AFTER = rf"\bпосле\s+{NUMBER}\s*(?:-?[тврм]а)?\s*{UNIT}"
#: "После 120 или 60 месеци": the text covers several loans.
EITHER = rf"\bпосле\s+{NUMBER}\s+или\s+{NUMBER}\s*{UNIT}"
#: Words that only make sense if the rate changes during the loan.
LATER = r"\bпотоа\b|остатокот|останатиот|преостанатиот|по истекот на|од \w+та година"

#: The later rate itself, right where the later stage begins: ", 5,096% (6м ЕУРИБОР + …".
#: "3,7% + 6-месечен ЕУРИБОР" is a margin, not a rate.
STATED = (
    r"^[\s,;.:*–-]*(?:(?:а|и|односно|потоа|годишна|каматна|стапка|фиксна|променлива|варијабилна|од)"
    rf"[\s,:]+)*{PERCENT}(?!\s*\+)"
)
#: The level of an indexed rate on the day it was written: "(5,4% номинална годишна)".
CURRENT = rf"\(\s*{PERCENT}\s+номинална"
#: The least an indexed rate can be: "не пониско од 6,5%", "ЕУРИБОР* + 4,404%, минимум 7,00%".
MINIMUM = (
    rf"не\s+пониск\w+\s+од\s+{PERCENT}"
    r"|(?:еурибор|euribor|нркс)\W{0,4}(?:\d[\d.,]*\s*(?:%|пп|pp|п\.\s?п\.?|процентни поени)?)?"
    rf"\W{{0,4}}(?:минимум|мин\.)\s*{PERCENT}"
)

Status = Literal["stated", "minimum", "not_parsed"]


@dataclass(frozen=True)
class Stages:
    fixed_months: int | None
    later_rate: float | None
    status: Status


def _months(number: str, unit: str) -> int:
    count = WORDS.get(number.lower()) or int(number)
    return count * (12 if unit.lower().startswith("годин") else 1)


def _first(pattern: str, text: str) -> float | None:
    match = re.search(pattern, text, re.IGNORECASE)
    return parse_percent(next(g for g in match.groups() if g)) if match else None


def _later_text(text: str) -> tuple[str, str]:
    """The text before and in the later stage."""
    for pattern in (FIRST, AFTER, r"\bпотоа\b"):
        if match := re.search(pattern, text, re.IGNORECASE):
            return text[: match.start()], text[match.end() :]
    return "", text


def parse_stages(conditions: str | None, rate: float) -> Stages:
    """The fixed period and the later rate, as far as ``conditions`` state them."""
    text = conditions or ""
    periods = {
        _months(*m.groups())
        for pattern in (FIRST, AFTER)
        for m in re.finditer(pattern, text, re.IGNORECASE)
    }
    for match in re.finditer(EITHER, text, re.IGNORECASE):
        first, second, unit = match.groups()
        periods |= {_months(first, unit), _months(second, unit)}
    if len(periods) > 1:
        return Stages(None, None, "not_parsed")  # the text describes more than one loan
    fixed = periods.pop() if periods else None

    before, later = _later_text(text)
    quoted = [parse_percent(n) for n in re.findall(PERCENT, before)]
    if quoted and rate not in quoted:
        return Stages(None, None, "not_parsed")  # the text is about another rate
    if not fixed and not re.search(LATER, text, re.IGNORECASE):
        return Stages(None, None, "not_parsed")
    stated = _first(STATED, later) or _first(CURRENT, later)
    minimum = _first(MINIMUM, later)
    if stated is not None:
        return Stages(fixed, max(stated, minimum or 0), "stated")
    if minimum is not None:
        return Stages(fixed, minimum, "minimum")
    return Stages(fixed, None, "not_parsed")


def with_stages(offer: Offer) -> Offer:
    """Fill the rate stages of a loan whose rate changes on the way.

    A loan the source calls fixed counts too if its conditions name a later rate.
    """
    found = None
    if offer.kind == "loan" and (
        offer.rate_type == "combined" or re.search(LATER, offer.conditions or "", re.IGNORECASE)
    ):
        found = parse_stages(offer.conditions, offer.rate)
    return offer.model_copy(
        update={
            "rate_fixed_months": found.fixed_months if found else None,
            "rate_later": found.later_rate if found else None,
            "rate_later_status": found.status if found else None,
        }
    )
