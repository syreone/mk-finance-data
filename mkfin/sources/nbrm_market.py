"""Market rates from НБРМ: the PxWeb API of nbstat.nbrm.mk and the exchange-rate service."""

from __future__ import annotations

import json
from calendar import monthrange
from datetime import date, timedelta
from urllib.parse import quote

from mkfin.http import Fetcher, SourceError
from mkfin.models import MarketPoint, MarketSeries

FOLDER = "MS i KS/KS/Pondirani KS na bankite i stedilnicite NM - mesecni podatoci"
PXWEB = "https://nbstat.nbrm.mk/api/v1/mk/" + quote(FOLDER) + "/"
NEW_BUSINESS = PXWEB + "2_PKSOdobreniKreditiPrimeniDepozitNovodogAktivnostiMesecniMK.px"
OVERNIGHT = PXWEB + "5_PKSPrekunokniDepozitiObnovliviKredVrzOsnovKredKartickiMesecniMK.px"
RATES_SERVICE = "https://www.nbrm.mk/KLServiceNOV/GetExchangeRate"
FIRST_MONTH = "2015-01"

LOAN_SEGMENTS = {"1": "housing", "2": "consumer", "3": "other"}
SIZES = {
    "1": "up to EUR 0.25 million",
    "2": "EUR 0.25 to 1 million",
    "3": "above EUR 1 million",
}
TERMS = {"1": "up to 1 year", "2": "1 to 2 years", "3": "over 2 years"}
SIZE_IDS = {"1": "up-to-250k", "2": "250k-1m", "3": "over-1m"}
TERM_IDS = {"1": "up-to-1y", "2": "1y-2y", "3": "over-2y"}
CURRENCY_LABEL = {"MKD": "denars", "MKD_EUR": "denars with a currency clause", "EUR": "euros"}

#: code prefixes of the publication, by currency
HOUSEHOLD_LOANS = {"MKD": "WA1211{}", "MKD_EUR": "WB1216{}", "EUR": "WC12160{}"}
FIRM_LOANS = {"MKD": "WA122{}", "MKD_EUR": "WB122{}", "EUR": "WC1226{}"}
FIRM_LOANS_OFFSET = {"MKD": 0, "MKD_EUR": 5, "EUR": 0}
HOUSEHOLD_DEPOSITS = {"MKD": "WA2111{}", "MKD_EUR": "WB2161{}", "EUR": "WC2161{}"}
FIRM_DEPOSITS = {"MKD": "WA221{}", "MKD_EUR": "WB226{}", "EUR": "WC226{}"}


def series_plan() -> list[dict[str, str | None]]:
    """Every published series: its id, meaning and code in the НБРМ table."""
    plan: list[dict[str, str | None]] = []

    def add(
        table: str,
        code: str,
        sid: str,
        title: str,
        kind: str,
        holder: str,
        segment: str | None,
        currency: str | None,
    ) -> None:
        plan.append(
            dict(
                table=table,
                code=code,
                id=sid,
                title=title,
                kind=kind,
                holder=holder,
                segment=segment,
                currency=currency,
            )
        )

    add("new", "E", "loans-total", "All new loans", "loan", "all", None, None)
    add(
        "new",
        "F",
        "loans-households-total",
        "New loans, households",
        "loan",
        "households",
        None,
        None,
    )
    add("new", "G", "loans-firms-total", "New loans, firms", "loan", "firms", None, None)
    add("new", "H", "deposits-total", "All new deposits", "deposit", "all", None, None)
    add(
        "new",
        "I",
        "deposits-households-total",
        "New deposits, households",
        "deposit",
        "households",
        None,
        None,
    )
    add("new", "J", "deposits-firms-total", "New deposits, firms", "deposit", "firms", None, None)
    for currency in ("MKD", "MKD_EUR", "EUR"):
        tag, money = currency.lower().replace("_", "-"), CURRENCY_LABEL[currency]
        for n, segment in LOAN_SEGMENTS.items():
            add(
                "new",
                HOUSEHOLD_LOANS[currency].format(n),
                f"loans-households-{segment}-{tag}",
                f"New {segment} loans to households, {money}",
                "loan",
                "households",
                segment,
                currency,
            )
        for n, size in SIZES.items():
            code = FIRM_LOANS[currency].format(int(n) + FIRM_LOANS_OFFSET[currency])
            add(
                "new",
                code,
                f"loans-firms-{SIZE_IDS[n]}-{tag}",
                f"New loans to firms {size}, {money}",
                "loan",
                "firms",
                SIZE_IDS[n],
                currency,
            )
        for n, term in TERMS.items():
            add(
                "new",
                HOUSEHOLD_DEPOSITS[currency].format(n),
                f"deposits-households-{TERM_IDS[n]}-{tag}",
                f"New household term deposits {term}, {money}",
                "deposit",
                "households",
                TERM_IDS[n],
                currency,
            )
            add(
                "new",
                FIRM_DEPOSITS[currency].format(n),
                f"deposits-firms-{TERM_IDS[n]}-{tag}",
                f"New firm term deposits {term}, {money}",
                "deposit",
                "firms",
                TERM_IDS[n],
                currency,
            )
    add(
        "overnight",
        "A2111",
        "deposits-households-overnight-mkd",
        "Household overnight deposits, denars",
        "deposit",
        "households",
        "overnight",
        "MKD",
    )
    add(
        "overnight",
        "C21061",
        "deposits-households-overnight-eur",
        "Household overnight deposits, euros",
        "deposit",
        "households",
        "overnight",
        "EUR",
    )
    return plan


def _latin(code: str) -> str:
    """Codes and months mix Latin letters with their Cyrillic look-alikes."""
    return code.translate(str.maketrans("АВСМЕЈ", "ABCMEJ"))


def _code(label: str) -> str:
    return _latin(label.strip().split(" ")[0]).rstrip(".")


def fetch_table(
    fetcher: Fetcher, url: str, plan: list[dict[str, str | None]]
) -> list[MarketSeries]:
    try:
        variables = json.loads(fetcher.get(url))["variables"]
        items, months, kinds = variables[0], variables[1], variables[2]
        # "I." is both a roman numeral at the top and a memorandum item at the bottom of the
        # table. The memorandum items (E–J) are the ones we want, and the last one wins here.
        by_code = {_code(t): v for v, t in zip(items["values"], items["valueTexts"], strict=True)}
        month_of = {
            v: _latin(t).replace("M", "-")
            for v, t in zip(months["values"], months["valueTexts"], strict=True)
        }
        total = kinds["values"][kinds["valueTexts"].index("вкупно")]
    except (KeyError, IndexError, ValueError) as error:
        raise SourceError(f"the table layout has changed: {error}") from error
    missing = [p["code"] for p in plan if p["code"] not in by_code]
    if missing:
        raise SourceError(f"series are missing from the table: {missing}")
    wanted = {by_code[p["code"]]: p for p in plan}
    query = [
        {"code": items["code"], "selection": {"filter": "item", "values": list(wanted)}},
        {"code": kinds["code"], "selection": {"filter": "item", "values": [total]}},
    ]
    answer = json.loads(
        fetcher.post_json(url, {"query": query, "response": {"format": "json"}}).decode("utf-8-sig")
    )
    points: dict[str, list[MarketPoint]] = {v: [] for v in wanted}
    for row in answer["data"]:
        item, month = row["key"][0], month_of[row["key"][1]]
        try:
            value = float(row["values"][0])
        except ValueError:
            continue  # ".." means nothing was agreed that month
        if month >= FIRST_MONTH and value > 0:
            points[item].append(MarketPoint(month=month, value=round(value, 4)))
    return [
        MarketSeries(
            id=p["id"],
            title=p["title"],
            kind=p["kind"],
            holder=p["holder"],
            segment=p["segment"],
            currency=p["currency"],
            unit="percent_per_year",
            source_url=url,
            source_code=p["code"],
            points=sorted(points[v], key=lambda x: x.month),
        )
        for v, p in wanted.items()
    ]


def fetch_interest_rates(fetcher: Fetcher) -> list[MarketSeries]:
    plan = series_plan()
    return [
        *fetch_table(fetcher, NEW_BUSINESS, [p for p in plan if p["table"] == "new"]),
        *fetch_table(fetcher, OVERNIGHT, [p for p in plan if p["table"] == "overnight"]),
    ]


def _rate_on(fetcher: Fetcher, start: date, end: date) -> float | None:
    url = f"{RATES_SERVICE}?StartDate={start:%d.%m.%Y}&EndDate={end:%d.%m.%Y}&format=json"
    rows = [r for r in json.loads(fetcher.get(url)) if r["oznaka"] == "EUR"]
    if not rows:
        return None
    last = max(rows, key=lambda r: r["datum"])
    return float(last["sreden"]) / float(last["nomin"])


def fetch_eur_rate(
    fetcher: Fetcher, today: date, known: MarketSeries | None = None
) -> MarketSeries:
    """Middle rate on the last day of each month (latest day for this month).

    Months that are already stored are not asked for again.
    """
    points = {p.month: p for p in known.points} if known else {}
    current = f"{today:%Y-%m}"
    year, month = map(int, FIRST_MONTH.split("-"))
    while (key := f"{year}-{month:02d}") <= current:
        previous = f"{today.replace(day=1) - timedelta(days=1):%Y-%m}"
        # The month just closed is asked again: its stored value may be from mid-month.
        if key not in points or key == current or (key == previous and today.day <= 7):
            end = min(date(year, month, monthrange(year, month)[1]), today)
            value = _rate_on(fetcher, end - timedelta(days=2 if key == current else 0), end)
            if value is not None:
                points[key] = MarketPoint(month=key, value=round(value, 4))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    if not points:
        raise SourceError("the exchange-rate service returned no EUR rate")
    return MarketSeries(
        id="eur-mkd-middle-rate",
        title="EUR/MKD middle rate, end of month",
        kind="exchange_rate",
        currency="EUR",
        unit="mkd_per_eur",
        source_url=RATES_SERVICE,
        source_code="EUR",
        points=[points[k] for k in sorted(points)],
    )
