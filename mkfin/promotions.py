"""The last day of an offer's own promotion, read from its text.

НБРМ's portal can keep listing an offer after that day, and the bank's page can keep showing the
number. So once the day has passed, nothing but a person can say that the offer still stands.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from mkfin.models import Offer

SKOPJE = ZoneInfo("Europe/Skopje")

PROMOTION = re.compile(r"\bпромо", re.IGNORECASE)
LAST_DAY = re.compile(
    r"\bдо\s+(?:и\s+со\s+)?(\d{1,2})\s?[./]\s?(\d{1,2})\s?[./]\s?(20\d\d)(?!\d)", re.IGNORECASE
)
#: A part of the text that names a fee is about the fee: "0,50% надомест за одобрување во
#: промотивен период до 31.1.2027", "апликации до 31.12.2026 добиваат 100% од нотарските трошоци".
FEE = re.compile(r"надомест|провизи|трошо", re.IGNORECASE)
#: A date after one of these is the last day of something else: "отплата најдоцна до 30.11.2028",
#: "6м ЕУРИБОР од 3,162% важи до 30.06.2027".
NOT_THE_OFFER = re.compile(r"отплат|ЕУРИБОР|НРКС", re.IGNORECASE)
PARTS = re.compile(r";|\.\s+(?=[A-ZА-ШЅЈЌЃЉЊЏ])")


def last_day(offer: Offer) -> date | None:
    """The last day of the offer's promotion, or None if its text names none.

    A promotion of a fee only does not count: the offer itself stays when it ends.
    """
    promoted = PROMOTION.search(offer.product) is not None
    found: list[date] = []
    for part in PARTS.split(offer.conditions or ""):
        if FEE.search(part):
            continue
        promoted = promoted or PROMOTION.search(part) is not None
        if not promoted:
            continue
        for match in LAST_DAY.finditer(part):
            if NOT_THE_OFFER.search(part, 0, match.start()):
                break
            day, month, year = map(int, match.groups())
            try:
                found.append(date(year, month, day))
            except ValueError:  # 31.02.2027: nothing to go by
                continue
    return max(found, default=None)


def ended(offer: Offer, now: datetime) -> date | None:
    """The last day of the offer's promotion, if it is over in Skopje. The day itself counts."""
    last = last_day(offer)
    return last if last and now.astimezone(SKOPJE).date() > last else None
