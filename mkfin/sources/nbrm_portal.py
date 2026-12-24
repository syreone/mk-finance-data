"""sporedi.nbrm.mk: the central bank's comparison of household loans and deposits.

Banks and savings houses report these offers to НБРМ in one common format, so a
single source covers all of them. The portal's own page loads the same two lists
without a login (``POST .../loan`` and ``POST .../deposit`` with an empty filter).

Its ``bank`` list is deliberately never requested: we do not need it, and it
carries the e-mail addresses of bank staff.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from mkfin.http import Fetcher, SourceError
from mkfin.models import Offer
from mkfin.sources.base import SourceResult, collapse, fingerprint, with_unique_ids

API = "https://sporedi.nbrm.mk/to/api/public"
SITE = "https://sporedi.nbrm.mk/"
SKOPJE = ZoneInfo("Europe/Skopje")

INSTITUTIONS = {
    "Стопанска Банка АД Скопје": "stopanska",
    "ТТК Банка АД Скопје": "ttk",
    "Комерцијална Банка АД Скопје": "komercijalna",
    "ФУЛМ штедилница ДОО Скопје": "fulm",
    "Штедилницa Можности - Скопје": "moznosti",
    "М Банка АД Скопје": "m-banka",
    "НЛБ банка АД Скопје": "nlb",
    "Силк Роуд Банка АД Скопје": "silk-road",
    "АЛТА банка AД Битола": "alta",
    "Универзална инвестициона банка АД Скопје": "univerzalna",
    "Халкбанк АД Скопје": "halk",
    "Централна кооперативна банка АД Скопје": "ckb",
    "Шпаркасе банка АД Скопје": "sparkasse",
    "ПроKредит банка АД Скопје": "prokredit",
}
LOAN_TYPES = {
    "Потрошувачки-ненаменски": ("consumer", "Потрошувачки кредит (ненаменски)", "general"),
    "Потрошувачки-наменски": ("consumer", "Потрошувачки кредит (наменски)", "purpose"),
    "Потрошувачки-пензионери": ("consumer", "Потрошувачки кредит за пензионери", "pensioners"),
    "Станбени": ("housing", "Станбен кредит", "housing"),
}
RATE_TYPES = {"Фиксна": "fixed", "Варијабилна": "variable", "Комбинирана": "combined"}
CURRENCIES = {"МКД": "MKD", "ЕУР": "EUR"}
CHILDREN = ("детск", "малолетн", "detsk", "ververicka", "pcelka")


def confirmed_at(row: dict[str, Any]) -> datetime:
    """When the portal last read this row from the institution (local time)."""
    return datetime.fromisoformat(row["timestamp"]).replace(tzinfo=SKOPJE, microsecond=0)


def link_or(row_link: str | None, fallback: str) -> str:
    """A few rows hold a page title instead of a link; the portal is then the source."""
    link = (row_link or "").strip()
    return link if link.startswith(("http://", "https://")) else fallback


def institution_of(row: dict[str, Any]) -> str:
    name = collapse(row["bankDescription"])
    if name not in INSTITUTIONS:
        raise ValueError(f"unknown institution {name!r}")
    return INSTITUTIONS[name]


def parse_loan(row: dict[str, Any]) -> Offer | None:
    amount_currency = CURRENCIES.get(row["currencyDescription"])
    if amount_currency is None:
        return None
    institution = institution_of(row)
    segment, product, type_id = LOAN_TYPES[row["loanTypeDescription"]]
    currency = "MKD_EUR" if row["foreignExchangeClause"] else amount_currency
    rate_type = RATE_TYPES[row["interesetRateTypeDescription"]]
    salary = row["incomeTypeDescription"] == "Банката"
    conditions = collapse(row["additionalData"]) or None
    term = row["deadlineMonths"]
    secured = row["isLoanSecured"]
    parts = [
        institution,
        "loan",
        type_id,
        currency.replace("_", "-").lower(),
        rate_type,
        f"{term}m",
        "secured" if secured else "unsecured",
        "salary" if salary else "any-income",
        fingerprint(conditions, row["urlLoan"]),
    ]
    return Offer(
        id="-".join(parts),
        institution_id=institution,
        kind="loan",
        segment=segment,
        product=product,
        currency=currency,
        rate=row["nominalInterestRate"],
        rate_type=rate_type,
        amount_max=row["maxAmount"],
        amount_currency=amount_currency,
        term_max_months=term,
        secured=secured,
        salary_in_bank=salary,
        conditions=conditions,
        apr_published=row["totalCostRate"],
        source="nbrm-portal-loans",
        source_url=link_or(row["urlLoan"], f"{SITE}loans"),
        checked_at=confirmed_at(row),
    )


def deposit_segment(term: int, sight: bool, *hints: str | None) -> tuple[str, str]:
    if any(word in (hint or "").lower() for hint in hints for word in CHILDREN):
        return "savings", "Детско штедење"
    if sight or term == 0:
        return "demand", "Депозит по видување"
    return "term", "Орочен депозит"


def parse_deposit(row: dict[str, Any]) -> Offer | None:
    currency = CURRENCIES.get(row["currencyDescription"])
    if currency is None:
        return None
    institution = institution_of(row)
    term = row["deadlineMonths"]
    conditions = collapse(row["additionalData"]) or None
    segment, product = deposit_segment(term, row["isSightDeposit"], conditions, row["urlDeposit"])
    rate_type = RATE_TYPES[row["interesetRateTypeDescription"]]
    # The field is called maxAmount, but the portal shows it as "Минимален износ на депозит".
    minimum = row["maxAmount"]
    parts = [
        institution,
        "deposit",
        segment,
        currency.lower(),
        rate_type,
        f"{term}m",
        f"from-{minimum:.0f}",
        fingerprint(conditions, row["urlDeposit"]),
    ]
    return Offer(
        id="-".join(parts),
        institution_id=institution,
        kind="deposit",
        segment=segment,
        product=product,
        currency=currency,
        rate=row["nominalInterestRate"],
        rate_type=rate_type,
        amount_min=minimum,
        amount_currency=currency,
        term_min_months=term or None,
        term_max_months=term or None,
        conditions=conditions,
        source="nbrm-portal-deposits",
        source_url=link_or(row["urlDeposit"], f"{SITE}deposits"),
        checked_at=confirmed_at(row),
    )


class PortalSource:
    """One of the portal's two lists."""

    runs_on = "local"  # the portal refuses GitHub's servers

    def __init__(self, kind: str, *, exclude: tuple[str, ...] = ()) -> None:
        self.kinds = (kind,)
        self.id = f"nbrm-portal-{kind}s"
        self.name = f"НБРМ споредба: {'кредити' if kind == 'loan' else 'депозити'}"
        self.url = SITE + f"{kind}s"
        self._endpoint = f"{API}/{kind}"
        self._parse = parse_loan if kind == "loan" else parse_deposit
        self._exclude = exclude  # institutions whose own source is better
        self.institutions = tuple(i for i in INSTITUTIONS.values() if i not in exclude)

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult:
        try:
            payload = json.loads(fetcher.post_json(self._endpoint, {}))
            rows = payload["data"]
        except (ValueError, KeyError, TypeError) as error:
            raise SourceError(f"unexpected answer from the portal: {error}") from error
        if not payload.get("isSuccess") or not rows:
            raise SourceError("the portal returned no rows")
        result = SourceResult()
        for row in rows:
            try:
                if INSTITUTIONS.get(collapse(row["bankDescription"])) in self._exclude:
                    continue
                offer = self._parse(row)
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                result.problems.append(f"{row.get('bankDescription')}: {error}"[:300])
                continue
            if offer is None:
                result.skipped += 1
            else:
                result.offers.append(offer)
        result.offers = with_unique_ids(result.offers)
        return result
