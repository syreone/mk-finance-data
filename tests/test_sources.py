"""Each source against a recorded copy of what it really returned."""

import re
from datetime import date

import httpx
import pytest
from conftest import FIXTURES, NOW, answer, fixture_json

from mkfin.http import SourceError
from mkfin.models import MarketPoint
from mkfin.sources import nbrm_market
from mkfin.sources.base import fingerprint, parse_amount, parse_percent, with_unique_ids
from mkfin.sources.deposit_tables import deposit_tables
from mkfin.sources.firm_pages import (
    BOTH,
    CKB_PAGES,
    INVESTMENT,
    TTK_PAGES,
    WORKING_CAPITAL,
    DevelopmentBank,
    firm_sources,
)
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


def test_every_firm_offer_is_plausible(firm_offers):
    assert len(firm_offers) == 7 + len(TTK_PAGES) + len(CKB_PAGES) + 5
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
        ("ckb-loan-firm-obrt", 4.2, 6.0, "range", 60, None),
        ("ckb-loan-firm-rast", 4.0, 7.0, "range", None, 1_000_000),
        ("m-banka-loan-firm-green-transition", 1.95, None, "exact", 120, None),
        ("m-banka-loan-firm-business-support", 1.95, None, "exact", None, 200_000),
        ("m-banka-loan-firm-investment", 1.95, None, "exact", 144, None),
        ("stopanska-loan-firm-eib-7", 3.5, None, "up_to", 144, 3_500_000),
        ("halk-loan-firm-efse", 4.75, None, "exact", 60, 250_000),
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
    phrases = sorted({o.purpose_text for o in firm_offers.values() if o.purpose_text}, key=len)

    def without(request: httpx.Request) -> httpx.Response:
        text = answer(request).text
        for phrase in reversed(phrases):
            text = text.replace(phrase, "…")
        return httpx.Response(200, text=text)

    fetcher = make_fetcher(without)
    for source in firm_sources():  # and no source fails: every rate is still read
        for offer in source.collect(fetcher, NOW).offers:
            assert (offer.purposes, offer.purpose_text) == (None, None), offer.id


def test_a_reworded_page_fails_loudly(make_fetcher):
    page = "<html><body><p>Каматна стапка по договор</p></body></html>"
    fetcher = make_fetcher(lambda r: httpx.Response(200, text=page))
    for source in firm_sources():
        with pytest.raises(SourceError):
            source.collect(fetcher, NOW)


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
