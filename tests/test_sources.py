"""Each source against a recorded copy of what it really returned."""

import re
from collections import Counter
from datetime import date
from urllib.parse import unquote

import httpx
import pytest
from conftest import FIXTURES, NOW, answer, fixture_json

from mkfin.apr import checked
from mkfin.http import SourceError
from mkfin.models import MarketPoint
from mkfin.sources import nbrm_market
from mkfin.sources.base import fingerprint, parse_amount, parse_percent, with_unique_ids
from mkfin.sources.deposit_tables import deposit_tables
from mkfin.sources.firm_pages import (
    BOTH,
    INVESTMENT,
    WORKING_CAPITAL,
    DevelopmentBank,
    firm_sources,
)
from mkfin.sources.loan_pages import LoanPages, read_page
from mkfin.sources.nbrm_portal import INSTITUTIONS, PortalSource
from mkfin.validate import problems


@pytest.fixture
def firm_offers(make_fetcher):
    fetcher = make_fetcher()
    return {o.id: o for s in firm_sources() for o in s.collect(fetcher, NOW).offers}


def test_numbers_as_the_pages_write_them():
    assert parse_percent("4,20 %") == 4.2
    assert parse_amount("1 000 000") == parse_amount("1.000.000") == 1_000_000
    with pytest.raises(ValueError):
        parse_amount("по договор")


def test_a_new_number_in_a_sentence_keeps_the_fingerprint():
    assert fingerprint("Потоа 8.55%, до 2.000 ден.") == fingerprint("Потоа 9%, до 3.000 ден.")
    assert fingerprint("Потоа 8.55%") != fingerprint("Со жирант 8.55%")


def test_repeats_are_dropped_and_shared_ids_numbered(make_offer):
    low, high = make_offer(amount_max=1000), make_offer(amount_max=2000)
    assert [(o.id, o.amount_max) for o in with_unique_ids([high, low, low])] == [
        ("nlb-loan-housing", 1000),
        ("nlb-loan-housing-2", 2000),
    ]


# --- НБРМ portal ---


def test_portal_loans(make_fetcher):
    result = PortalSource("loan").collect(make_fetcher(), NOW)
    raw = fixture_json("portal_loan.json")["data"]
    usd = sum(r["currencyDescription"] == "УСД" for r in raw)
    assert result.skipped == usd == 1
    assert result.problems == []
    assert {o.institution_id for o in result.offers} == set(INSTITUTIONS.values())
    offer = next(o for o in result.offers if o.institution_id == "stopanska")
    row = raw[0]
    assert (offer.rate, offer.apr_published) == (row["nominalInterestRate"], row["totalCostRate"])
    assert (offer.segment, offer.rate_type) == ("consumer", "combined")
    assert (offer.amount_max, offer.term_max_months) == (row["maxAmount"], row["deadlineMonths"])
    assert offer.checked_at.isoformat() == "2026-12-24T10:00:24+01:00"


def test_a_euro_clause_has_its_own_currency(make_fetcher):
    offers = PortalSource("loan").collect(make_fetcher(), NOW).offers
    clause = [o for o in offers if o.currency == "MKD_EUR"]
    assert clause
    assert all(o.amount_currency in ("MKD", "EUR") for o in clause)


def test_portal_deposits(make_fetcher):
    result = PortalSource("deposit", exclude=("komercijalna",)).collect(make_fetcher(), NOW)
    assert "komercijalna" not in {o.institution_id for o in result.offers}
    assert result.skipped >= 1
    # The portal labels this field "Минимален износ на депозит".
    assert all(o.amount_max is None and o.amount_min is not None for o in result.offers)
    assert all(o.term_min_months == o.term_max_months for o in result.offers)


def test_a_row_without_a_real_link_points_to_the_portal(make_fetcher):
    raw = fixture_json("portal_deposit.json")["data"]
    assert any(not r["urlDeposit"].startswith("http") for r in raw)
    offers = PortalSource("deposit").collect(make_fetcher(), NOW).offers
    assert any(str(o.source_url) == "https://sporedi.nbrm.mk/deposits" for o in offers)


def test_the_list_with_staff_addresses_is_never_requested(make_fetcher):
    asked = []

    def spy(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return answer(request)

    fetcher = make_fetcher(spy)
    PortalSource("loan").collect(fetcher, NOW)
    PortalSource("deposit").collect(fetcher, NOW)
    assert not any(path.endswith("/bank") for path in asked)


def test_a_bad_row_is_reported_and_the_rest_kept(make_fetcher):
    payload = fixture_json("portal_loan.json")
    payload["data"][0]["bankDescription"] = "Банка X"
    payload["data"][1]["loanTypeDescription"] = "Нов вид"
    handler = lambda r: answer(r) if "robots" in str(r.url) else httpx.Response(200, json=payload)  # noqa: E731
    result = PortalSource("loan").collect(make_fetcher(handler), NOW)
    assert len(result.problems) == 2
    assert "Банка X" in result.problems[0]
    assert len(result.offers) == len(payload["data"]) - 3


@pytest.mark.parametrize("body", [b"<html>", b"{}", b'{"isSuccess": true, "data": []}'])
def test_an_unusable_portal_answer_is_a_source_error(make_fetcher, body):
    with pytest.raises(SourceError):
        PortalSource("loan").collect(make_fetcher(lambda r: httpx.Response(200, content=body)), NOW)


# --- deposit spreadsheets ---

KOMERCIJALNA, HALK = deposit_tables()


def test_komercijalna_spreadsheet(make_fetcher):
    result = KOMERCIJALNA.collect(make_fetcher(), NOW)
    assert result.problems == []
    assert [(o.segment, o.rate, o.amount_min, o.term_max_months) for o in result.offers] == [
        ("demand", 0.01, None, None),
        ("term", 0.02, 1000, 1),
        ("term", 0.27, 1_000_001, 1),
        ("term", 0.32, 2_500_001, 1),
        ("term", 0.37, 3_100_001, 1),
        ("term", 0.42, 3_700_001, 1),
    ]


def test_halk_spreadsheet(make_fetcher):
    result = HALK.collect(make_fetcher(), NOW)
    assert result.problems == [] and result.skipped >= 1  # the dollar rows
    rates = {(o.currency, o.term_max_months, o.amount_min): o.rate for o in result.offers}
    assert rates["MKD", 1, 3000] == 0.03
    assert rates["MKD", 13, 30_000] == 3.6
    # Two rows hold a page title where the link should be.
    assert HALK.url in {str(o.source_url) for o in result.offers}


def test_a_new_number_format_is_not_guessed(make_fetcher, monkeypatch):
    monkeypatch.setattr(HALK, "_as_fraction", True)
    with pytest.raises(SourceError, match="empty"):
        HALK.collect(make_fetcher(), NOW)


def test_not_a_spreadsheet(make_fetcher):
    fetcher = make_fetcher(lambda r: httpx.Response(200, content=b"<html>"))
    with pytest.raises(SourceError, match="spreadsheet"):
        KOMERCIJALNA.collect(fetcher, NOW)


# --- firm pages ---


def page_sources() -> list[LoanPages]:
    return [s for s in firm_sources() if isinstance(s, LoanPages)]


def test_every_firm_offer_is_plausible(firm_offers):
    banks = Counter(o.institution_id for o in firm_offers.values())
    assert banks == {
        "alta": 4,
        "ckb": 7,
        "halk": 10,
        "komercijalna": 6,
        "m-banka": 3,
        "nlb": 5,
        "prokredit": 9,
        "rbsm": 7,
        "stopanska": 3,
        "ttk": 19,
    }
    for offer in firm_offers.values():
        assert problems(offer, NOW) == []


@pytest.mark.parametrize(
    ("offer_id", "rate", "rate_max", "qualifier", "term", "amount"),
    [
        ("rbsm-loan-firm-ceb", 2.5, None, "up_to", None, None),
        ("rbsm-loan-firm-investment", 1.95, None, "exact", None, None),
        ("rbsm-loan-firm-agro", 4.0, 6.5, "range", None, None),
        ("ttk-loan-firm-overdraft", 7.0, 11.0, "range", 12, None),
        ("ttk-loan-firm-short-term-mkd", 5.0, 8.5, "range", 12, None),
        ("ttk-loan-firm-short-term-eur-clause", 4.5, 8.0, "range", 12, None),
        ("ttk-loan-firm-investment-rbsm", 1.95, None, "exact", 180, 150_000_000),
        ("ttk-loan-firm-eib-5", 3.2, None, "up_to", 144, 3_500_000),
        ("ttk-loan-firm-special-fund-rbsm", 5.0, None, "exact", 120, 300_000),
        ("ttk-loan-firm-special-fund-working-capital-rbsm", 5.0, None, "exact", 36, 300_000),
        ("ckb-loan-firm-obrt", 4.2, 6.0, "range", 60, 600_000),
        ("ckb-loan-firm-rast", 4.0, 7.0, "range", None, 1_000_000),
        ("m-banka-loan-firm-green-transition", 1.95, None, "exact", 120, None),
        ("m-banka-loan-firm-business-support", 1.95, None, "exact", None, 200_000),
        ("m-banka-loan-firm-investment", 1.95, None, "exact", 144, None),
        ("stopanska-loan-firm-eib-7", 3.5, None, "up_to", 144, 3_500_000),
        ("halk-loan-firm-efse", 4.75, None, "exact", 36, 250_000),
        ("halk-loan-firm-efse-over-36m", 4.85, None, "exact", 60, 250_000),
        ("halk-loan-firm-efse-farm", 4.75, None, "exact", 36, 250_000),
        ("halk-loan-firm-efse-farm-over-36m", 4.85, None, "exact", 60, 250_000),
        ("halk-loan-firm-energy-rbsm", 1.6, None, "up_to", 144, None),
        ("halk-loan-firm-digital-energy-rbsm", 2.9, None, "up_to", 96, 300_000),
        ("halk-loan-firm-digital-working-capital-rbsm", 2.9, None, "up_to", 60, 100_000),
        ("halk-loan-firm-eib-5", 3.2, None, "up_to", 36, 666_700),
        ("halk-loan-firm-afd-green", 3.5, None, "exact", 180, 1_500_000),
        ("halk-loan-firm-kfw-short-term", 4.75, None, "exact", 12, 300_000),
        ("stopanska-loan-firm-eib-7-mid-cap", 3.5, None, "up_to", 144, 6_000_000),
        ("stopanska-loan-firm-eib-7-working-capital", 3.5, None, "up_to", 36, None),
        ("ckb-loan-firm-farm-working-capital", 6.0, 8.0, "range", 36, 20_000),
        ("ckb-loan-firm-farm-investment", 6.0, 8.0, "range", 48, 20_000),
        ("ttk-loan-firm-working-capital-sme-rbsm", 6.5, None, "up_to", 36, 300_000),
        ("ttk-loan-firm-super-biznis-short-term", 3.75, None, "exact", 12, None),
        ("ttk-loan-firm-super-biznis-working-capital", 3.75, None, "exact", 36, None),
        ("ttk-loan-firm-farm-primary-rbsm", 4.0, None, "exact", 84, 100_000),
        ("ttk-loan-firm-farm-primary-working-capital-rbsm", 4.0, None, "exact", 36, 100_000),
        ("ttk-loan-firm-farm-processing-rbsm", 4.0, None, "exact", 84, 200_000),
        ("ttk-loan-firm-farm-processing-working-capital-rbsm", 4.0, None, "exact", 36, 200_000),
        ("komercijalna-loan-firm-eib-7", 3.5, None, "exact", 144, 3_500_000),
        ("komercijalna-loan-firm-eib-7-working-capital", 3.5, None, "exact", 36, 666_700),
        ("komercijalna-loan-firm-eib-7-mid-cap", 3.5, None, "exact", 144, 6_000_000),
        ("komercijalna-loan-firm-sme-rbsm", 6.5, None, "exact", 132, 500_000),
        ("komercijalna-loan-firm-export-rbsm", 6.5, None, "exact", 24, 2_000_000),
        ("komercijalna-loan-firm-working-capital-rbsm", 6.0, None, "exact", 36, 300_000),
        ("nlb-loan-firm-eib-investment", 3.5, None, "exact", 144, 3_500_000),
        ("nlb-loan-firm-eib-investment-mid-cap", 3.5, None, "exact", 144, 6_000_000),
        ("nlb-loan-firm-eib-working-capital", 3.5, None, "exact", 36, 667_000),
        ("nlb-loan-firm-farm-primary", 4.0, None, "exact", 84, 100_000),
        ("nlb-loan-firm-farm-processing", 5.0, None, "exact", 84, 100_000),
        ("prokredit-loan-firm-business", 4.5, 9.5, "range", 180, None),
        ("prokredit-loan-firm-business-small", 10.0, None, "exact", 180, 50_000),
        ("prokredit-loan-firm-startup", 10.0, None, "exact", 180, 50_000),
        ("prokredit-loan-firm-overdraft", 7.2, 11.0, "range", 12, None),
        ("prokredit-loan-firm-credit-line", 4.5, 11.0, "range", 12, None),
        ("prokredit-loan-firm-eib-7", 3.5, None, "up_to", 144, 3_500_000),
        ("prokredit-loan-firm-eib-7-working-capital", 3.5, None, "up_to", 36, 666_700),
        ("prokredit-loan-firm-eib-7-mid-cap", 3.5, None, "up_to", 144, 6_000_000),
        ("prokredit-loan-firm-sme-rbsm", 6.5, None, "up_to", 132, 500_000),
        ("alta-loan-firm-promo-short-term", 4.0, None, "exact", 12, None),
        ("alta-loan-firm-promo-working-capital-3y", 4.3, None, "exact", 36, None),
        ("alta-loan-firm-promo-working-capital-5y", 4.5, None, "exact", 60, None),
        ("alta-loan-firm-working-capital-sme-rbsm", 6.5, None, "exact", 36, 300_000),
    ],
)
def test_firm_page_values(firm_offers, offer_id, rate, rate_max, qualifier, term, amount):
    offer = firm_offers[offer_id]
    assert (offer.rate, offer.rate_max, offer.rate_qualifier) == (rate, rate_max, qualifier)
    assert (offer.term_max_months, offer.amount_max) == (term, amount)


def test_an_ownership_share_is_not_read_as_a_rate(firm_offers):
    # "…за МСП со над 51% во приватна сопственост. Фиксна годишна каматна стапка до 3,2%…"
    offer = firm_offers["rbsm-loan-firm-own-funds"]
    assert "51%" in offer.conditions
    assert (offer.rate, offer.rate_qualifier) == (3.2, "up_to")


def test_fees_unknown_none_and_some(firm_offers):
    assert firm_offers["ckb-loan-firm-mikro"].fees is None
    for name in ("green-transition", "business-support", "investment"):
        assert firm_offers[f"m-banka-loan-firm-{name}"].fees == []
    (fee,) = firm_offers["halk-loan-firm-efse"].fees
    assert (fee.percent, fee.period, fee.up_to) == (1.5, "one_off", True)


@pytest.mark.parametrize(
    ("offer_id", "fees"),
    [
        ("halk-loan-firm-efse-farm", [(1.5, "one_off", True)]),
        ("halk-loan-firm-digital-energy-rbsm", [(1.0, "one_off", False)]),
        ("halk-loan-firm-kfw-short-term", [(0.3, "one_off", False)]),
        ("komercijalna-loan-firm-eib-7", [(0.5, "one_off", False), (0.2, "yearly", False)]),
        (
            "komercijalna-loan-firm-eib-7-working-capital",
            [(0.3, "one_off", False), (0.15, "yearly", False)],
        ),
        ("komercijalna-loan-firm-sme-rbsm", [(1.0, "one_off", False)]),
        ("prokredit-loan-firm-credit-line", [(2.0, "one_off", False)]),
        (
            "ttk-loan-firm-super-biznis-short-term",
            [(2.0, "one_off", True), (0.35, "yearly", False)],
        ),
        (
            "ttk-loan-firm-super-biznis-working-capital",
            [(2.5, "one_off", True), (0.35, "yearly", False)],
        ),
        ("alta-loan-firm-promo-short-term", [(0.25, "one_off", False)]),
        ("alta-loan-firm-promo-working-capital-3y", [(0.5, "one_off", False)]),
        ("alta-loan-firm-promo-working-capital-5y", [(0.75, "one_off", False)]),
    ],
)
def test_fees_of_firm_loans(firm_offers, offer_id, fees):
    assert [(f.percent, f.period, f.up_to) for f in firm_offers[offer_id].fees] == fees


def test_the_efse_loans_are_split_at_36_months(firm_offers):
    for name in ("efse", "efse-farm"):
        short = firm_offers[f"halk-loan-firm-{name}"]
        long = firm_offers[f"halk-loan-firm-{name}-over-36m"]
        assert (short.term_min_months, short.term_max_months) == (None, 36)
        assert (long.term_min_months, long.term_max_months) == (37, 60)
        assert short.rate_type == long.rate_type == "variable"
        assert "ЕУРИБОР + 2,60" in short.conditions and "ЕУРИБОР + 2,70" in long.conditions


def test_mid_cap_loans_have_the_investment_term(firm_offers):
    for bank, shortest, working_capital in (
        ("prokredit", 24, "обртни средства е 2–3 години"),
        ("stopanska", 48, "трајни обртни средства е до 36 месеци"),
    ):
        offer = firm_offers[f"{bank}-loan-firm-eib-7-mid-cap"]
        assert (offer.term_min_months, offer.term_max_months) == (shortest, 144)
        assert working_capital in offer.conditions


def test_the_price_list_rates_are_fixed_for_three_years(firm_offers):
    for name in ("business", "business-small", "startup"):
        offer = checked(firm_offers[f"prokredit-loan-firm-{name}"])
        assert (offer.rate_type, offer.rate_fixed_months) == ("combined", 36)
        # The later rate follows an index, so there is no number for it and no ЕКС.
        assert (offer.rate_later, offer.rate_later_status) == (None, "not_parsed")
        assert offer.apr_estimate is None


@pytest.mark.parametrize(
    ("offer_id", "limit"),
    [
        ("ttk-loan-firm-super-biznis-short-term", "Само за фирми со платен промет над 150.000.000"),
        ("ttk-loan-firm-super-biznis-working-capital", "актива над 500.000.000"),
        ("ttk-loan-firm-super-biznis-working-capital", "стапката расте за 2 п.п."),
        ("halk-loan-firm-afd-green", "најдоцна до 30.11.2038"),
        ("halk-loan-firm-kfw-short-term", "најдоцна до 30.11.2028"),
        ("komercijalna-loan-firm-export-rbsm", "За извоз"),
        ("nlb-loan-firm-farm-primary", "примарно земјоделско производство"),
        ("prokredit-loan-firm-startup", "Само за стартапи"),
        ("prokredit-loan-firm-business-small", "обрт до 10.000.000"),
        ("alta-loan-firm-promo-short-term", "Промотивна понуда, без објавен краен датум"),
        ("ckb-loan-firm-obrt", "400.000 до 36, 300.000 до 24 и 200.000 до 12 месеци"),
    ],
)
def test_who_and_until_when(firm_offers, offer_id, limit):
    assert limit in firm_offers[offer_id].conditions


def test_a_page_that_gives_no_rate_type_says_so(firm_offers):
    unstated = {
        i for i, o in firm_offers.items() if "не кажува дали стапката" in (o.conditions or "")
    }
    assert {i.split("-loan-")[0] for i in unstated} == {"halk", "komercijalna", "prokredit"}
    assert len(unstated) == 1 + 6 + 4


def test_conditions_do_not_outlive_their_page(make_fetcher):
    """A new last date, formula or limit must not stay hidden behind the old sentence."""
    fetcher = make_fetcher()
    edits = {
        "afd-green": ("30.11.2038", "30.11.2030"),
        "kfw-short-term": ("2,5 п.п", "2,9 п.п"),
        "super-biznis-short-term": ("над 150.000.000", "над 300.000.000"),
        "obrt": ("400 000", "350 000"),
        "export-rbsm": ("ЕУРИБОР + 3,75%", "ЕУРИБОР + 4,25%"),
    }
    seen = set()
    for source in page_sources():
        for spec in source.pages:
            if spec.slug in edits and spec.facts:
                text = spec.read(fetcher, spec.url)
                old, new = edits[spec.slug]
                assert old in text
                with pytest.raises(SourceError, match="condition"):
                    read_page(spec, text.replace(old, new), "halk", source.id, NOW)
                seen.add(spec.slug)
    assert seen == set(edits)


def test_ttk_is_read_from_north_macedonia_only():
    assert {s.id for s in firm_sources() if s.runs_on == "local"} == {"ttk-firm-loans"}


# --- a price list as a PDF ---

PRICE_LISTS = "https://www.pcb.mk/tarifi.nspx"


def with_price_lists(edit):
    """The recorded pages, with an edited page of price lists."""

    def handler(request: httpx.Request) -> httpx.Response:
        response = answer(request)
        if str(request.url) == PRICE_LISTS:
            return httpx.Response(200, text=edit(response.text))
        return response

    return handler


def test_the_newest_price_list_is_read(make_fetcher):
    page = (FIXTURES / "prokredit_price_lists.html").read_text("utf-8")
    assert page.index("01.01.2026") < page.index("важност од 15.09.2026")  # older ones stay online
    asked = []

    def spy(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return answer(request)

    PROKREDIT = next(s for s in firm_sources() if s.id == "prokredit-firm-loans")
    PROKREDIT.collect(make_fetcher(spy), NOW)
    assert [unquote(u).rsplit("/", 1)[1] for u in asked if u.endswith(".pdf")] == [
        "ТАРИФНИК ПРАВНИ ЛИЦА 15.09.2026K.pdf"
    ]


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        # A link that names another day than the file it opens.
        (lambda page: page.replace("од 15.09.2026 (", "од 20.09.2026 ("), "does not say"),
        (lambda page: page.replace("важност од", "датум"), "no price list in force"),
    ],
)
def test_a_price_list_that_cannot_be_trusted(make_fetcher, edit, message):
    source = next(s for s in firm_sources() if s.id == "prokredit-firm-loans")
    result = source.collect(make_fetcher(with_price_lists(edit)), NOW)
    from_list = {s.offer_id("prokredit") for s in source.pages if s.url == PRICE_LISTS}
    assert set(result.unread) == from_list
    assert all(message in why for why in result.unread.values())
    # The loans with a page of their own are still read.
    assert len(result.offers) == len(source.pages) - len(from_list) == 4


def test_a_price_list_for_later_waits_for_its_day(make_fetcher):
    def announce(page):
        return page.replace("<ul>", '<ul><li><a href="content/new.pdf">Тарифа за правни лица со '
                            'важност од 01.01.2999 (Преземи PDF)<\\/a><\\/li>', 1)  # fmt: skip

    source = next(s for s in firm_sources() if s.id == "prokredit-firm-loans")
    assert len(source.collect(make_fetcher(with_price_lists(announce)), NOW).offers) == 9


# --- what a firm loan is for ---

PURPOSES = {
    "ckb-loan-firm-eksport": WORKING_CAPITAL,
    "ckb-loan-firm-mikro": BOTH,
    "ckb-loan-firm-obrt": WORKING_CAPITAL,
    "ckb-loan-firm-overdraft": WORKING_CAPITAL,
    "ckb-loan-firm-rast": INVESTMENT,
    "halk-loan-firm-efse": BOTH,
    "m-banka-loan-firm-business-support": BOTH,
    "m-banka-loan-firm-green-transition": INVESTMENT,
    "m-banka-loan-firm-investment": INVESTMENT,
    "rbsm-loan-firm-afd": INVESTMENT,
    "rbsm-loan-firm-agro": None,
    "rbsm-loan-firm-ceb": BOTH,
    "rbsm-loan-firm-digital": INVESTMENT,
    "rbsm-loan-firm-energy": INVESTMENT,
    "rbsm-loan-firm-investment": INVESTMENT,
    "rbsm-loan-firm-own-funds": BOTH,
    "stopanska-loan-firm-eib-7": INVESTMENT,
    "ttk-loan-firm-eib-4": INVESTMENT,
    "ttk-loan-firm-eib-5": INVESTMENT,
    "ttk-loan-firm-energy-rbsm": INVESTMENT,
    "ttk-loan-firm-export-rbsm": WORKING_CAPITAL,
    "ttk-loan-firm-investment-rbsm": INVESTMENT,
    "ttk-loan-firm-overdraft": None,
    "ttk-loan-firm-short-term-eur-clause": WORKING_CAPITAL,
    "ttk-loan-firm-short-term-mkd": WORKING_CAPITAL,
    "ttk-loan-firm-sme-rbsm": INVESTMENT,
    "ttk-loan-firm-special-fund-rbsm": INVESTMENT,
    "ttk-loan-firm-special-fund-working-capital-rbsm": WORKING_CAPITAL,
    "ttk-loan-firm-working-capital-mkd": WORKING_CAPITAL,
}


PURPOSES |= {
    "alta-loan-firm-promo-short-term": WORKING_CAPITAL,
    "alta-loan-firm-promo-working-capital-3y": WORKING_CAPITAL,
    "alta-loan-firm-promo-working-capital-5y": WORKING_CAPITAL,
    "alta-loan-firm-working-capital-sme-rbsm": WORKING_CAPITAL,
    "ckb-loan-firm-farm-investment": INVESTMENT,
    "ckb-loan-firm-farm-working-capital": WORKING_CAPITAL,
    "halk-loan-firm-afd-green": INVESTMENT,
    "halk-loan-firm-digital-energy-rbsm": INVESTMENT,
    "halk-loan-firm-digital-working-capital-rbsm": WORKING_CAPITAL,
    "halk-loan-firm-efse-farm": BOTH,
    "halk-loan-firm-efse-farm-over-36m": BOTH,
    "halk-loan-firm-efse-over-36m": BOTH,
    "halk-loan-firm-eib-5": WORKING_CAPITAL,
    "halk-loan-firm-energy-rbsm": INVESTMENT,
    "halk-loan-firm-kfw-short-term": BOTH,
    "komercijalna-loan-firm-eib-7": INVESTMENT,
    "komercijalna-loan-firm-eib-7-mid-cap": None,
    "komercijalna-loan-firm-eib-7-working-capital": WORKING_CAPITAL,
    "komercijalna-loan-firm-export-rbsm": WORKING_CAPITAL,
    "komercijalna-loan-firm-sme-rbsm": INVESTMENT,
    "komercijalna-loan-firm-working-capital-rbsm": WORKING_CAPITAL,
    "nlb-loan-firm-eib-investment": INVESTMENT,
    "nlb-loan-firm-eib-investment-mid-cap": INVESTMENT,
    "nlb-loan-firm-eib-working-capital": WORKING_CAPITAL,
    "nlb-loan-firm-farm-primary": BOTH,
    "nlb-loan-firm-farm-processing": BOTH,
    "prokredit-loan-firm-business": INVESTMENT,
    "prokredit-loan-firm-business-small": INVESTMENT,
    "prokredit-loan-firm-credit-line": None,
    "prokredit-loan-firm-eib-7": INVESTMENT,
    "prokredit-loan-firm-eib-7-mid-cap": INVESTMENT,
    "prokredit-loan-firm-eib-7-working-capital": WORKING_CAPITAL,
    "prokredit-loan-firm-overdraft": None,
    "prokredit-loan-firm-sme-rbsm": INVESTMENT,
    "prokredit-loan-firm-startup": None,
    "stopanska-loan-firm-eib-7-mid-cap": INVESTMENT,
    "stopanska-loan-firm-eib-7-working-capital": WORKING_CAPITAL,
    "ttk-loan-firm-farm-primary-rbsm": INVESTMENT,
    "ttk-loan-firm-farm-primary-working-capital-rbsm": WORKING_CAPITAL,
    "ttk-loan-firm-farm-processing-rbsm": INVESTMENT,
    "ttk-loan-firm-farm-processing-working-capital-rbsm": WORKING_CAPITAL,
    "ttk-loan-firm-super-biznis-short-term": WORKING_CAPITAL,
    "ttk-loan-firm-super-biznis-working-capital": WORKING_CAPITAL,
    "ttk-loan-firm-working-capital-sme-rbsm": WORKING_CAPITAL,
}
#: Loans whose purpose is the heading above their rate or term.
HEADINGS = {
    "ckb-loan-firm-farm-investment",
    "ckb-loan-firm-farm-working-capital",
    "prokredit-loan-firm-business",
    "prokredit-loan-firm-business-small",
    "prokredit-loan-firm-eib-7",
    "prokredit-loan-firm-eib-7-mid-cap",
    "prokredit-loan-firm-eib-7-working-capital",
    "stopanska-loan-firm-eib-7-working-capital",
    "ttk-loan-firm-super-biznis-short-term",
    "ttk-loan-firm-super-biznis-working-capital",
}


def test_purposes(firm_offers):
    found = {o.id: o.purposes and tuple(o.purposes) for o in firm_offers.values()}
    assert found == PURPOSES
    assert all((o.purposes is None) == (o.purpose_text is None) for o in firm_offers.values())


def test_business_support_is_for_both(firm_offers):
    offer = firm_offers["m-banka-loan-firm-business-support"]
    assert offer.purposes == ["investment", "working_capital"]
    assert offer.purpose_text == (
        "инвестиции во нова опрема, проширување на капацитетите, подобрување на ликвидноста"
    )


@pytest.mark.parametrize(
    ("slug", "page", "cap"),
    [
        ("eib-4", "ttk_eib_4", "Обртни средства (не повеќе од 30% од вредноста на кредитот)"),
        ("eib-5", "ttk_eib_5", "Обртни средства (не повеќе од 30% од вредноста на кредитот)"),
        ("sme-rbsm", "ttk_sme_rbsm", "обртни средства во рамки на проектот - до 50 % од износот"),
        ("special-fund-rbsm", "ttk_special_fund", "(до 30% од вредноста на одобрениот кредит"),
    ],
)
def test_a_capped_share_is_not_a_purpose(firm_offers, slug, page, cap):
    assert cap in (FIXTURES / f"{page}.html").read_text("utf-8")
    assert firm_offers[f"ttk-loan-firm-{slug}"].purposes == ["investment"]


def test_no_phrase_for_working_capital_has_a_cap(firm_offers):
    for offer in firm_offers.values():
        if "working_capital" in (offer.purposes or []):
            assert not re.search(r"%|не повеќе од", offer.purpose_text), offer.id


def test_the_special_fund_is_two_offers(firm_offers):
    investment = firm_offers["ttk-loan-firm-special-fund-rbsm"]
    working = firm_offers["ttk-loan-firm-special-fund-working-capital-rbsm"]
    assert (investment.term_max_months, working.term_max_months) == (120, 36)
    assert working.purpose_text == "Набавка на обртни средтва"  # as the page spells it
    own = {"id", "product", "term_max_months", "purposes", "purpose_text"}
    assert investment.model_dump(exclude=own) == working.model_dump(exclude=own)


def test_menus_and_slogans_are_not_a_purpose(firm_offers):
    page = (FIXTURES / "ttk_overdraft.html").read_text("utf-8")
    assert "трајни обртни средства" in page and "инвестирање во профитабилни проекти" in page
    assert firm_offers["ttk-loan-firm-overdraft"].purposes is None


def test_a_purpose_is_not_kept_without_its_phrase(make_fetcher, firm_offers):
    fetcher, lost = make_fetcher(), set()
    for source in page_sources():
        for spec in source.pages:
            offer = firm_offers[f"{source.institutions[0]}-loan-firm-{spec.slug}"]
            if not offer.purposes:
                continue
            text = spec.read(fetcher, spec.url).replace(offer.purpose_text, "…")
            try:
                found = read_page(spec, text, source.institutions[0], source.id, NOW)
            except SourceError:
                lost.add(offer.id)
            else:
                assert (found.purposes, found.purpose_text) == (None, None), offer.id
    assert lost == HEADINGS


def test_a_reworded_page_fails_loudly(make_fetcher):
    page = "<html><body><p>Каматна стапка по договор</p></body></html>"
    fetcher = make_fetcher(lambda r: httpx.Response(200, text=page))
    for source in firm_sources():
        with pytest.raises(SourceError):
            source.collect(fetcher, NOW)


def test_one_reworded_loan_does_not_stop_its_bank(make_fetcher, firm_offers):
    source = next(s for s in firm_sources() if s.id == "ckb-firm-loans")

    def reworded(request):
        page = answer(request).text
        return httpx.Response(200, text=page.replace("приходите од продажба", "прометот"))

    result = source.collect(make_fetcher(reworded), NOW)
    assert result.unread == {"ckb-loan-firm-obrt": "obrt: the condition is no longer where it was"}
    others = {o.id: o for o in result.offers}
    assert len(others) == len(source.pages) - 1
    assert all(others[i] == firm_offers[i] for i in others)


def test_one_reworded_card_does_not_stop_the_others(make_fetcher):
    def reworded(request):
        return httpx.Response(200, text=answer(request).text.replace("1,95%", "по договор", 1))

    result = DevelopmentBank().collect(make_fetcher(reworded), NOW)
    assert len(result.unread) == 1 and len(result.offers) == 6


def test_a_missing_page_is_asked_for_once(make_fetcher):
    asked = []

    def handler(request):
        asked.append(unquote(str(request.url)))
        gone = "Земјоделски_кредитен_фонд" in asked[-1]
        return httpx.Response(404) if gone else answer(request)

    source = next(s for s in firm_sources() if s.id == "ttk-firm-loans")
    result = source.collect(make_fetcher(handler), NOW)
    assert len(result.unread) == 4 and len(result.offers) == 15  # four loans on that page
    assert sum("Земјоделски_кредитен_фонд" in url for url in asked) == 1


def test_a_silent_site_is_not_asked_for_every_page(make_fetcher):
    asked = []

    def down(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        asked.append(request.url.path)
        return httpx.Response(503)

    source = next(s for s in firm_sources() if s.id == "ttk-firm-loans")
    with pytest.raises(SourceError, match=r"HTTP 503.*does not answer"):
        source.collect(make_fetcher(down), NOW)
    assert len(asked) == 2 * 3  # two pages, each with its retries


def test_a_new_loan_card_is_reported(make_fetcher):
    card = (
        '<div class="bgr-about"><div class="a-kreditiranje">Нова линија</div>'
        '<div class="p-kredit"><p>Камата 2%.</p></div></div>'
    )
    fetcher = make_fetcher(lambda r: httpx.Response(200, text=card))
    result = DevelopmentBank().collect(fetcher, NOW)
    assert result.problems == ["new loan card, not mapped yet: Нова линија"]


# --- market series ---


def test_market_series(make_fetcher):
    series = {s.id: s for s in nbrm_market.fetch_interest_rates(make_fetcher())}
    assert len(series) == len(nbrm_market.series_plan())
    housing = series["loans-households-housing-mkd"]
    assert housing.source_code == "WA12111"
    assert housing.points[-1] == MarketPoint(month="2026-10", value=3.38)
    assert series["loans-households-consumer-mkd"].points[0].month == "2015-01"
    # "I." is also a roman numeral in the same table; the memorandum item must win.
    assert series["deposits-households-total"].points[-1].value == 3.1


def test_a_missing_series_is_a_source_error(make_fetcher):
    meta = fixture_json("nbrm_new_business_meta.json")
    meta["variables"][0]["valueTexts"][-1] = "X. нешто друго"
    with pytest.raises(SourceError, match="missing"):
        nbrm_market.fetch_interest_rates(make_fetcher(lambda r: httpx.Response(200, json=meta)))


def test_exchange_rate_asks_only_for_missing_months(make_fetcher):
    asked = []

    def spy(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url.query, "ascii"))
        return answer(request)

    fetcher = make_fetcher(spy)
    first = nbrm_market.fetch_eur_rate(fetcher, date(2015, 3, 20))
    assert [p.month for p in first.points] == ["2015-01", "2015-02", "2015-03"]
    assert first.points[-1].value == 61.695
    asked.clear()
    again = nbrm_market.fetch_eur_rate(make_fetcher(spy), date(2015, 3, 21), first)
    assert len(again.points) == 3
    assert [q for q in asked if q] == ["StartDate=19.03.2015&EndDate=21.03.2015&format=json"]
    # Early in a month, the month that just closed is confirmed once more.
    asked.clear()
    nbrm_market.fetch_eur_rate(make_fetcher(spy), date(2015, 4, 2), first)
    assert len([q for q in asked if q]) == 2
