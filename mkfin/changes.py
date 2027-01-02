"""Compare confirmed offers with freshly read ones and describe the differences."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from mkfin.models import Change, Institution, Offer

FIELD_TYPES = {
    "rate": "rate",
    "rate_max": "rate",
    "rate_qualifier": "rate",
    "rate_type": "rate",
    "rate_fixed_months": "rate",
    "apr_published": "rate",
    "fees": "fee",
    "product": "condition",
    "amount_min": "condition",
    "amount_max": "condition",
    "amount_currency": "condition",
    "currency": "condition",
    "term_min_months": "condition",
    "term_max_months": "condition",
    "secured": "condition",
    "salary_in_bank": "condition",
    "conditions": "condition",
    "purposes": "condition",
}
FIELD_NAMES_MK = {
    "rate_max": "највисоката камата",
    "rate_qualifier": "начинот на искажување на каматата",
    "rate_type": "типот на камата",
    "rate_fixed_months": "периодот со фиксна камата",
    "fees": "надоместоците",
    "product": "името",
    "amount_min": "најмалиот износ",
    "amount_max": "најголемиот износ",
    "amount_currency": "валутата на износот",
    "currency": "валутата",
    "term_min_months": "најкраткиот рок",
    "term_max_months": "рокот",
    "secured": "обезбедувањето",
    "salary_in_bank": "условот за плата во банката",
    "conditions": "условите",
    "purposes": "намената",
}
CURRENCY_MK = {"MKD": "во денари", "EUR": "во евра", "MKD_EUR": "во денари со евроклаузула"}


@dataclass
class Difference:
    """What separates the confirmed data from the latest reading."""

    confirmed: list[Offer] = field(default_factory=list)  # same values, newer checked_at
    changed: list[tuple[Offer, Offer]] = field(default_factory=list)
    new: list[Offer] = field(default_factory=list)
    removed: list[Offer] = field(default_factory=list)
    untouched: list[Offer] = field(default_factory=list)  # their source did not answer

    @property
    def needs_review(self) -> bool:
        return bool(self.changed or self.new or self.removed)


def changed_fields(old: Offer, new: Offer) -> list[str]:
    return [name for name in FIELD_TYPES if getattr(old, name) != getattr(new, name)]


def _family(offer: Offer) -> tuple[Any, ...]:
    return (
        offer.institution_id,
        offer.source,
        offer.kind,
        offer.segment,
        offer.product,
        offer.currency,
        offer.rate_type,
        offer.term_max_months,
        offer.secured,
        offer.salary_in_bank,
        offer.amount_min,
    )


def rematch(
    old: dict[str, Offer], new: dict[str, Offer], rejected: set[str] = frozenset()
) -> dict[str, Offer]:
    """Keep the old id when an offer only had its wording or link changed.

    Ids carry a fingerprint of the description. If exactly one offer of a family
    disappeared and exactly one appeared, they are the same offer. One that was
    ``rejected`` or could not be read has not disappeared.
    """
    gone, came = defaultdict(list), defaultdict(list)
    for key, offer in old.items():
        if key not in new and key not in rejected:
            gone[_family(offer)].append(offer)
    for key, offer in new.items():
        if key not in old:
            came[_family(offer)].append(offer)
    result = dict(new)
    for family, arrivals in came.items():
        if len(arrivals) == 1 and len(gone[family]) == 1:
            del result[arrivals[0].id]
            kept_id = gone[family][0].id
            result[kept_id] = arrivals[0].model_copy(update={"id": kept_id})
    return result


def compare(
    stored: Iterable[Offer],
    fresh: Iterable[Offer],
    answered: set[tuple[str, str]],
    rejected: set[str] = frozenset(),
) -> Difference:
    """``answered`` holds the (source, institution) pairs that were read this time.

    An offer whose source failed, or whose new version failed validation, is left
    exactly as it was: it keeps its old ``checked_at`` and goes stale in time.
    """
    old = {o.id: o for o in stored}
    new = rematch(old, {o.id: o for o in fresh}, rejected)
    difference = Difference()
    for key, offer in old.items():
        if key in new:
            if changed_fields(offer, new[key]):
                difference.changed.append((offer, new[key]))
            else:
                difference.confirmed.append(new[key])
        elif (offer.source, offer.institution_id) in answered and key not in rejected:
            difference.removed.append(offer)
        else:
            difference.untouched.append(offer)
    difference.new = [o for key, o in new.items() if key not in old]
    return difference


def percent_mk(value: float) -> str:
    text = f"{value:.2f}" if round(value, 2) == value else f"{value:g}"
    return text.replace(".", ",") + "%"


def describe_mk(offer: Offer) -> str:
    """The product as it reads after „каматата на …“."""
    term = f" на {offer.term_max_months} месеци" if offer.term_max_months else ""
    currency = CURRENCY_MK[offer.currency]
    if offer.kind == "deposit":
        names = {
            "term": "орочени депозити",
            "savings": "детско штедење",
            "demand": "депозити по видување",
        }
        return f"{names[offer.segment]}{term} {currency}"
    if offer.segment == "housing":
        return f"станбени кредити {currency}"
    return f"„{offer.product}“ {currency}"


def _show(value: Any) -> str | float | None:
    if value is None or (isinstance(value, int | float) and not isinstance(value, bool)):
        return value
    if isinstance(value, bool):
        return "да" if value else "не"
    if isinstance(value, list) and value and isinstance(value[0], str):
        return ", ".join(value)
    if isinstance(value, list):
        return (
            "; ".join(
                f"{f.name} {percent_mk(f.percent) if f.percent is not None else ''}"
                f"{f'{f.fixed:g} {f.fixed_currency}' if f.fixed is not None else ''}".strip()
                for f in value
            )
            or "без надоместоци"
        )
    return str(value)


def sentence_mk(
    institution: str, kind: str, offer: Offer, name: str | None, old: Any, new: Any
) -> str:
    what = describe_mk(offer)
    if kind == "new":
        return f"{institution} објави нова понуда: {what}, со камата од {percent_mk(offer.rate)}"
    if kind == "removed":
        return f"{institution} повеќе не ја објавува понудата за {what}"
    if name in ("rate", "apr_published") and old is not None and new is not None:
        verb = "намали" if new < old else "зголеми"
        subject = "каматата на" if name == "rate" else "вкупниот трошок (ЕКС) за"
        particle = "ја" if name == "rate" else "го"
        return (
            f"{institution} {particle} {verb} {subject} {what} "
            f"од {percent_mk(old)} на {percent_mk(new)}"
        )
    return f"{institution} промени {FIELD_NAMES_MK.get(name or '', 'условите')} за {what}"


def to_entries(
    difference: Difference, institutions: dict[str, Institution], day: date
) -> list[Change]:
    entries: list[Change] = []

    def add(kind: str, offer: Offer, name: str | None = None, old: Any = None, new: Any = None):
        institution = institutions[offer.institution_id].short_name
        shown_old, shown_new = _show(old), _show(new)
        digest = hashlib.sha256(f"{day}|{offer.id}|{kind}|{name}|{shown_new}".encode())
        entries.append(
            Change(
                id=digest.hexdigest()[:12],
                date=day,
                type=kind,
                institution_id=offer.institution_id,
                institution=institution,
                offer_id=offer.id,
                kind=offer.kind,
                segment=offer.segment,
                product=offer.product,
                field=name,
                old=shown_old,
                new=shown_new,
                source_url=offer.source_url,
                text_mk=sentence_mk(institution, kind, offer, name, old, new),
            )
        )

    for old, new in difference.changed:
        names = changed_fields(old, new)
        for name in names:
            if name == "apr_published" and "rate" in names:
                continue  # it moved because the rate did
            add(FIELD_TYPES[name], new, name, getattr(old, name), getattr(new, name))
    for offer in difference.new:
        add("new", offer, new=offer.rate)
    for offer in difference.removed:
        add("removed", offer, old=offer.rate)
    return sorted(entries, key=lambda c: (c.institution_id, c.offer_id, c.type, c.field or ""))
