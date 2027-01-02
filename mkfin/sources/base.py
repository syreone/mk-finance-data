"""What every source has in common, and the parsing helpers they share."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from selectolax.lexbor import LexborHTMLParser

from mkfin.http import Fetcher, SourceError
from mkfin.models import Offer, RunsOn


@dataclass
class SourceResult:
    """Offers read from one source, before validation."""

    offers: list[Offer] = field(default_factory=list)
    skipped: int = 0  # rows outside the scope, e.g. deposits in USD
    problems: list[str] = field(default_factory=list)  # rows that could not be read
    #: Offer id -> why it could not be read. It is neither confirmed nor removed.
    unread: dict[str, str] = field(default_factory=dict)


class OfferSource(Protocol):
    id: str
    name: str
    url: str
    institutions: tuple[str, ...]  # every institution this source answers for
    kinds: tuple[str, ...]
    runs_on: RunsOn

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult: ...


def collapse(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def html_text(content: bytes) -> str:
    """Visible page text on one line, without menus, scripts and forms."""
    tree = LexborHTMLParser(content.decode("utf-8", errors="replace"))
    for node in tree.css("script,style,noscript,nav,header,footer,select"):
        node.decompose()
    if tree.body is None:
        raise SourceError("the page has no body")
    return collapse(tree.body.text(separator=" "))


def parse_percent(text: str) -> float:
    return float(text.replace("%", "").replace(" ", "").replace(",", "."))


def parse_amount(text: str) -> float:
    """'1 000 000', '500.000' and '500,000' are all whole amounts on these pages."""
    digits = re.sub(r"\D", "", text)
    if not digits:
        raise ValueError(f"no amount in {text!r}")
    return float(digits)


def fingerprint(*parts: str | None) -> str:
    """Short hash of descriptive text. Digits are dropped on purpose: a changed
    rate or amount inside a sentence must not turn the offer into a new one."""
    text = "|".join(re.sub(r"[\d.,\s%]+", " ", (p or "").lower()).strip() for p in parts)
    return hashlib.sha256(text.encode()).hexdigest()[:6]


def with_unique_ids(offers: list[Offer]) -> list[Offer]:
    """Drop exact repeats and number the offers that still share an id."""
    groups: dict[str, list[Offer]] = defaultdict(list)
    for offer in offers:
        if offer not in groups[offer.id]:
            groups[offer.id].append(offer)
    unique: list[Offer] = []
    for offer_id, group in groups.items():
        group.sort(key=lambda o: (o.amount_min or 0, o.amount_max or 0, o.rate, o.conditions or ""))
        for number, offer in enumerate(group, start=1):
            new_id = offer_id if number == 1 else f"{offer_id}-{number}"
            unique.append(offer.model_copy(update={"id": new_id}))
    return unique
