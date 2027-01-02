"""Shared helpers. No test touches the network: every request is answered from a fixture."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

from mkfin.http import Fetcher
from mkfin.models import Offer
from mkfin.store import Store

ROOT = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)

#: part of the decoded URL -> fixture file
PAGES = {
    "api/public/loan": "portal_loan.json",
    "api/public/deposit": "portal_deposit.json",
    "Depoziti-NBRSM.xlsx": "komercijalna_deposits.xlsx",
    "Halk_Depozitni_Proizvodi.xlsx": "halk_deposits.xlsx",
    "KreditiranjeKategorija/1": "rbsm.html",
    "Овердрафт_-_револвинг": "ttk_overdraft.html",
    "Краткорочен_кредит.aspx": "ttk_short_term.html",
    "трајни_обртни_средства.aspx": "ttk_working_capital.html",
    "Долгорочен_кредит_за_инвестиции_од": "ttk_investment_rbsm.html",
    "енергетска_ефикасност": "ttk_energy_rbsm.html",
    "линија_V_од_ЕИБ": "ttk_eib_5.html",
    "линија_IV_од_ЕИБ": "ttk_eib_4.html",
    "Посебен_кредитен_фонд": "ttk_special_fund.html",
    "обртни_средства_за_МСП_преку": "ttk_working_capital_sme_rbsm.html",
    "за_МСП_преку": "ttk_sme_rbsm.html",
    "СУПЕР_БИЗНИС": "ttk_super.html",
    "Земјоделски_кредитен_фонд": "ttk_farm.html",
    "поддршка_на_извозот": "ttk_export_rbsm.html",
    "овердрафт“": "ckb_overdraft.html",
    "_обрт.aspx": "ckb_obrt.html",
    "_раст.aspx": "ckb_rast.html",
    "_микро.aspx": "ckb_mikro.html",
    "микро_земјоделски": "ckb_farm.html",
    "_експорт.aspx": "ckb_eksport.html",
    "mbank.mk/legal-entities": "m_banka.html",
    "krediti-od-evropska-investiciona-banka": "stopanska_eib.html",
    "efse-krediti-za-mikro": "halk_efse.html",
    "efse-krediti-za-odrzliva": "halk_efse_farm.html",
    "rsm/kredit-za-ee-i-oie": "halk_energy.html",
    "rsm/kreditna-linija-ddt": "halk_digital.html",
    "rsm/eib-5": "halk_eib_5.html",
    "rsm/adf-krediti": "halk_afd_green.html",
    "rsm/kfw": "halk_kfw.html",
    "kb.mk/eib-vii": "komercijalna_eib_7.html",
    "kb.mk/linija-mse-mbpr": "komercijalna_rbsm.html",
    "nlb.mk/mikro/krediti/kreditna-linija/rbsm-eib": "nlb_eib_investment.html",
    "nlb.mk/mikro/krediti/kreditna-linija/rsbm-eib": "nlb_eib_working_capital.html",
    "nlb.mk/mikro/krediti/kreditna-linija/zkdf": "nlb_farm.html",
    "pcb.mk/tarifi.nspx": "prokredit_price_lists.html",
    "pcb.mk/content/ТАРИФНИК ПРАВНИ ЛИЦА 15.09.2026": "prokredit_price_list.pdf",
    "pcb.mk/mbpr-kreditna-linija": "prokredit_eib_7.html",
    "pcb.mk/mbpr-msp": "prokredit_sme.html",
    "altabanka.com.mk/mk-MK/kratkorocni-revolving": "alta_promo.html",
    "altabanka.com.mk/mk-MK/kredit-za-trajni": "alta_msp.html",
    "GetExchangeRate": "nbrm_exchange_rate.json",
}


def _portal_rows() -> list[dict]:
    return [r for name in ("loan", "deposit") for r in fixture_json(f"portal_{name}.json")["data"]]


def fixture_json(name: str):
    return json.loads((FIXTURES / name).read_text("utf-8"))


#: The product pages the portal links to, all showing every rate the portal lists.
BANK_PAGES = {
    unquote(r.get("urlLoan") or r.get("urlDeposit") or "").split("#")[0] for r in _portal_rows()
}
RATES = " ".join(sorted({f"{r['nominalInterestRate']:.2f}%" for r in _portal_rows()}))


#: The pages of household loans: decoded URL -> fixture file
HOUSEHOLD_PAGES = fixture_json("household_pages.json")


def answer(request: httpx.Request) -> httpx.Response:
    url = unquote(str(request.url))
    if url.endswith("/robots.txt"):
        return httpx.Response(404)
    if ".px" in url:
        name = "nbrm_overnight" if "/5_" in url else "nbrm_new_business"
        part = "meta" if request.method == "GET" else "data"
        return httpx.Response(200, content=(FIXTURES / f"{name}_{part}.json").read_bytes())
    if name := HOUSEHOLD_PAGES.get(url):
        content = (FIXTURES / name).read_bytes()
        if url in BANK_PAGES:  # the portal has other loans on the same page
            content = content.replace(b"</body>", f"<p>{RATES}</p></body>".encode())
        return httpx.Response(200, content=content)
    for part, name in PAGES.items():
        if part in url:
            return httpx.Response(200, content=(FIXTURES / name).read_bytes())
    if url.split("#")[0] in BANK_PAGES:
        return httpx.Response(200, text=f"<html><body>{RATES}</body></html>")
    raise AssertionError(f"unexpected request: {url}")


@pytest.fixture
def make_fetcher() -> Callable[..., Fetcher]:
    def make(handler: Callable[[httpx.Request], httpx.Response] = answer, **options) -> Fetcher:
        options = {"delay": 0, "backoff": 0} | options
        return Fetcher(transport=httpx.MockTransport(handler), **options)

    return make


@pytest.fixture
def store(tmp_path: Path) -> Store:
    (tmp_path / "data").mkdir()
    shutil.copy(ROOT / "data" / "institutions.yaml", tmp_path / "data")
    return Store(tmp_path)


@pytest.fixture
def make_offer() -> Callable[..., Offer]:
    def make(**values) -> Offer:
        return Offer(
            **{
                "id": "nlb-loan-housing",
                "institution_id": "nlb",
                "kind": "loan",
                "segment": "housing",
                "product": "Станбен кредит",
                "currency": "MKD",
                "rate": 4.1,
                "rate_type": "fixed",
                "amount_max": 6_000_000,
                "amount_currency": "MKD",
                "term_max_months": 240,
                "source": "nbrm-portal-loans",
                "source_url": "https://www.nlb.mk/",
                "checked_at": NOW,
            }
            | values
        )

    return make
