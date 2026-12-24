"""Комерцијална банка deposits, from the spreadsheet the bank publishes for НБРМ.

The bank reads as one of the portal's institutions too, but the portal stopped
picking up its deposit file, so the bank's own copy is the better source.
"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime

from openpyxl import load_workbook

from mkfin.http import Fetcher, SourceError
from mkfin.models import Offer
from mkfin.sources.base import (
    SourceResult,
    collapse,
    fingerprint,
    parse_amount,
    with_unique_ids,
)
from mkfin.sources.nbrm_portal import RATE_TYPES, deposit_segment

HEADER = [
    "Банка",
    "Тип на каматна стапка",
    "Валута",
    "Најмал износ",
    "Рок (во месеци)",
    "Номинална каматна стапка",
    "Додатни информации (услови и сл.)",
    "Линк кон податоци за депозитот",
]


class KomercijalnaDeposits:
    id = "komercijalna-deposits"
    name = "Комерцијална банка: депозити"
    url = "https://www.kb.mk/content/Depoziti-NBRSM.xlsx"
    institutions = ("komercijalna",)
    kinds = ("deposit",)

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult:
        try:
            workbook = load_workbook(io.BytesIO(fetcher.get(self.url)), data_only=True)
        except (zipfile.BadZipFile, KeyError, ValueError) as error:
            raise SourceError(f"not a readable spreadsheet: {error}") from error
        rows = list(workbook.worksheets[0].iter_rows(max_col=len(HEADER)))
        start = next(
            (n for n, r in enumerate(rows) if [collapse(str(c.value)) for c in r] == HEADER), None
        )
        if start is None:
            raise SourceError("the header row of the deposit table has changed")
        result = SourceResult()
        for number, row in enumerate(rows[start + 1 :], start=start + 2):
            if not collapse(str(row[0].value or "")).startswith("Комерцијална банка"):
                continue  # filling-in instructions below the table
            try:
                offer = self._parse(row, now)
            except (KeyError, ValueError, TypeError) as error:
                result.problems.append(f"row {number}: {error}"[:300])
                continue
            if offer is None:
                result.skipped += 1
            else:
                result.offers.append(offer)
        if not result.offers:
            raise SourceError("the deposit table is empty")
        result.offers = with_unique_ids(result.offers)
        return result

    def _parse(self, row: tuple, now: datetime) -> Offer | None:
        _, rate_type, currency, minimum, term, rate, info, link = (c.value for c in row)
        currency = collapse(currency)
        if currency not in ("MKD", "EUR"):
            return None
        if "%" not in (row[5].number_format or ""):
            raise ValueError("the rate cell is no longer formatted as a percentage")
        percent = round(float(rate) * 100, 4)
        months = 0 if "видување" in str(term) else int(term)
        has_minimum = any(c.isdigit() for c in str(minimum))
        amount = parse_amount(str(minimum)) if has_minimum else None
        conditions = collapse(info) or None
        segment, product = deposit_segment(months, months == 0, conditions, link)
        kind = RATE_TYPES[collapse(rate_type)]
        parts = [
            "komercijalna",
            "deposit",
            segment,
            currency.lower(),
            kind,
            f"{months}m",
            f"from-{amount or 0:.0f}",
            fingerprint(conditions, link),
        ]
        return Offer(
            id="-".join(parts),
            institution_id="komercijalna",
            kind="deposit",
            segment=segment,
            product=product,
            currency=currency,
            rate=percent,
            rate_type=kind,
            amount_min=amount,
            amount_currency=currency,
            term_min_months=months or None,
            term_max_months=months or None,
            conditions=conditions,
            source=self.id,
            source_url=collapse(link),
            checked_at=now,
        )
