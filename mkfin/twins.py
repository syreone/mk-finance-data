"""Find a household loan that is read twice: from НБРМ's portal and from its bank's own page.

The portal's rows and the pages word the same loan differently, and the portal's limits are often
older, so names and conditions are not compared. Two loans of a bank are taken for one if the same
clients get the same rates, and the longest term or the highest amount is the same too.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

from mkfin.models import Offer
from mkfin.stages import with_stages
from mkfin.validate import STALE_AFTER, in_eur

PORTAL = "nbrm-portal-loans"
AMOUNT_GAP = 0.02  # 18.450.000 МКД on the portal is "300.000 ЕУР" or "18.500.000 МКД" on a page


def _agree(one: float | bool | None, other: float | bool | None) -> bool:
    """The same, as far as both are known."""
    return one is None or other is None or one == other


def _pensioners(offer: Offer) -> bool:
    return re.search("пензионер", offer.product, re.IGNORECASE) is not None


def same_loan(one: Offer, other: Offer) -> bool:
    one, other = with_stages(one), with_stages(other)
    if (one.institution_id, one.kind, one.segment) != (
        other.institution_id,
        other.kind,
        other.segment,
    ):
        return False
    kinds = {"combined" if o.rate_later_status else o.rate_type for o in (one, other)}
    if (
        one.rate != other.rate
        or len(kinds) > 1
        or not _agree(one.rate_later, other.rate_later)
        or not _agree(one.rate_fixed_months, other.rate_fixed_months)
        or not _agree(one.salary_in_bank, other.salary_in_bank)
        or _pensioners(one) != _pensioners(other)
    ):
        return False
    if one.term_max_months and one.term_max_months == other.term_max_months:
        return True
    if not one.amount_max or not other.amount_max:
        return False
    amounts = sorted(in_eur(o.amount_max, o) for o in (one, other))
    return amounts[1] - amounts[0] <= AMOUNT_GAP * amounts[1]


def repeated(read: Iterable[Offer], published: Iterable[Offer], now: datetime) -> dict[str, str]:
    """Offer id -> the loan that it repeats, for the loans of ``read`` that must not be published.

    The one that is already on show stays. Between two new ones, or two published ones, the
    portal's stays: it is the source that the bank itself reports to.
    """
    read = [o for o in read if o.kind == "loan" and o.segment != "firm"]
    fresh = {o.id: o for o in published if now - o.checked_at <= STALE_AFTER}
    known = {o.id: o for o in [*fresh.values(), *read] if o.kind == "loan" and o.segment != "firm"}
    portal = [o for o in known.values() if o.source == PORTAL]
    pages = [o for o in known.values() if o.source != PORTAL]
    found: dict[str, str] = {}
    for theirs in portal:
        for ours in pages:
            if same_loan(theirs, ours):
                keep_page = ours.id in fresh and theirs.id not in fresh
                loser, winner = (theirs, ours) if keep_page else (ours, theirs)
                found[loser.id] = winner.id
    ids = {o.id for o in read}
    return {loser: winner for loser, winner in found.items() if loser in ids}
