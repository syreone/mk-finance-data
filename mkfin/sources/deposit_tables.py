"""Deposit spreadsheets that banks publish themselves, in the format НБРМ prescribes.

These banks are on НБРМ's comparison portal too, but its copy of their table was
months behind the bank's own file, so the file is the better source.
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
from mkfin.sources.nbrm_portal import RATE_TYPES, deposit_segment, link_or

COLUMNS = ("Банка", "Тип", "Валута", "износ", "Рок", "Номинална", "Додатни информации", "Линк")
CURRENCIES = {"MKD": "MKD", "МКД": "MKD", "EUR": "EUR", "ЕУР": "EUR"}


def _is_header(row: tuple) -> bool:
    titles = [collapse(str(cell.value)).lower() for cell in row]
    return all(name.lower() in title for name, title in zip(COLUMNS, titles, strict=True))


class DepositTable:
    """One bank's spreadsheet.

    ``as_fraction``: the rate cells hold 0.036 formatted as a percentage, not 3.6.
    """

    kinds = ("deposit",)
    runs_on = "github"

    def __init__(self, institution: str, bank: str, url: str, *, as_fraction: bool) -> None:
        self.id = f"{institution}-deposits"
        self.name = f"{bank}: депозити"
        self.url = url
        self.institutions = (institution,)
        self._bank = bank
        self._as_fraction = as_fraction

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult:
        try:
            workbook = load_workbook(io.BytesIO(fetcher.get(self.url)), data_only=True)
        except (zipfile.BadZipFile, KeyError, ValueError) as error:
            raise SourceError(f"not a readable spreadsheet: {error}") from error
        rows = list(workbook.worksheets[0].iter_rows(max_col=len(COLUMNS)))
        start = next((n for n, row in enumerate(rows) if _is_header(row)), None)
        if start is None:
            raise SourceError("the header row of the deposit table has changed")
        result = SourceResult()
        for number, row in enumerate(rows[start + 1 :], start=start + 2):
            if not collapse(str(row[0].value or "")).startswith(self._bank):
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
        currency = CURRENCIES.get(collapse(currency))
        if currency is None:
            return None
        if ("%" in (row[5].number_format or "")) != self._as_fraction:
            raise ValueError("the rate cell has a different number format")
        percent = round(float(rate) * (100 if self._as_fraction else 1), 4)
        months = 0 if "видување" in str(term) else int(term)
        has_minimum = any(c.isdigit() for c in str(minimum))
        amount = parse_amount(str(minimum)) if has_minimum else None
        conditions = collapse(info) or None
        segment, product = deposit_segment(months, months == 0, conditions, link)
        kind = RATE_TYPES[collapse(rate_type)]
        institution = self.institutions[0]
        parts = [
            institution,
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
            institution_id=institution,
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
            source_url=link_or(link, self.url),
            checked_at=now,
        )


def deposit_tables() -> list[DepositTable]:
    return [
        DepositTable(
            "komercijalna",
            "Комерцијална банка",
            "https://www.kb.mk/content/Depoziti-NBRSM.xlsx",
            as_fraction=True,
        ),
        DepositTable(
            "halk",
            "Халкбанк",
            "https://halkbank.mk/content/documents/Depoziti/Halk_Depozitni_Proizvodi.xlsx",
            as_fraction=False,
        ),
    ]
