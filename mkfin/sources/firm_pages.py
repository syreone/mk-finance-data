"""Firm loans, read from the pages of the banks that publish a rate for them.

The central bank's portal covers households only. Each page is described by a
``PageSpec``: where it is and how the sentences with the rate, term and amount
are worded. If a sentence no longer matches, the source fails loudly instead of
publishing a guess.

The sentence about the loan's purpose is the exception: if it is gone, the offer is read
without a purpose. That differs from the published data, so it waits for a person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from selectolax.lexbor import LexborHTMLParser

from mkfin.http import Fetcher, SourceError
from mkfin.models import Fee, Offer
from mkfin.sources.base import SourceResult, collapse, html_text, parse_amount, parse_percent

PCT = r"(\d{1,2}(?:[.,]\d{1,3})?)\s*%"
NUM = r"(\d[\d. ]*\d)"
EUR = r"\s*(?:[EЕ][УU][РR]|евра)"  # pages mix Latin and Cyrillic look-alikes


INVESTMENT, WORKING_CAPITAL = ("investment",), ("working_capital",)
BOTH = INVESTMENT + WORKING_CAPITAL


@dataclass(frozen=True)
class Purpose:
    """What a loan is for, as a person read it on the bank's page.

    A purpose counts only if the whole loan can be used for it. A capped share ("working capital
    up to 30% of the loan") does not, and the phrase then includes the cap, so that a new cap
    is noticed too.
    """

    kinds: tuple[str, ...]
    #: Regex: one group with the phrase that proves it. The menus of some sites and the text about
    #: other loans use the same words, so the pattern names the place or the whole sentence.
    phrase: str


@dataclass(frozen=True)
class PageSpec:
    slug: str
    product: str
    url: str
    rate: str  # regex: one group = one rate, two groups = a range
    currency: str
    rate_type: str = "fixed"
    up_to: bool = False
    term: str | None = None  # regex: one group (maximum) or two (minimum, maximum)
    term_unit: int = 1  # 12 if the page gives years
    amount_min: str | None = None
    amount_max: str | None = None
    amount_currency: str = "EUR"
    fee: tuple[str, str] | None = None  # name, regex with one percent group
    no_fees: str | None = None  # regex of the sentence that says there are none
    conditions: str | None = None
    purpose: Purpose | None = None  # None: the page does not say what the loan is for
    extra: dict[str, object] = field(default_factory=dict)


def find(pattern: str, text: str, what: str, slug: str) -> tuple[str, ...]:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        raise SourceError(f"{slug}: the {what} is no longer where it was")
    return tuple(g for g in match.groups() if g is not None)


def rate_fields(numbers: tuple[str, ...], up_to: bool) -> dict[str, object]:
    rates = [parse_percent(n) for n in numbers]
    if len(rates) == 2 and rates[0] != rates[1]:
        return {"rate": min(rates), "rate_max": max(rates), "rate_qualifier": "range"}
    return {"rate": rates[0], "rate_qualifier": "up_to" if up_to else "exact"}


def purpose_fields(purpose: Purpose | None, text: str) -> dict[str, object]:
    """Nothing if the phrase is not there: an old purpose is never repeated without its proof."""
    match = re.search(purpose.phrase, text, re.IGNORECASE) if purpose else None
    if not match:
        return {}
    return {"purposes": list(purpose.kinds), "purpose_text": match.group(1)}


def read_page(spec: PageSpec, text: str, institution: str, source: str, now: datetime) -> Offer:
    fields: dict[str, object] = rate_fields(find(spec.rate, text, "rate", spec.slug), spec.up_to)
    if spec.term:
        months = [int(n) * spec.term_unit for n in find(spec.term, text, "term", spec.slug)]
        fields["term_max_months"] = max(months)
        if len(months) == 2:
            fields["term_min_months"] = min(months)
    for name in ("amount_min", "amount_max"):
        if pattern := getattr(spec, name):
            fields[name] = parse_amount(find(pattern, text, name, spec.slug)[0])
            fields["amount_currency"] = spec.amount_currency
    if spec.fee:
        label, pattern = spec.fee
        percent = parse_percent(find(pattern, text, "fee", spec.slug)[0])
        fields["fees"] = [Fee(name=label, percent=percent, period="one_off", up_to=True)]
    elif spec.no_fees:
        find(spec.no_fees, text, "no-fee sentence", spec.slug)
        fields["fees"] = []
    return Offer(
        id=f"{institution}-loan-firm-{spec.slug}",
        institution_id=institution,
        kind="loan",
        segment="firm",
        product=spec.product,
        currency=spec.currency,
        rate_type=spec.rate_type,
        conditions=spec.conditions,
        source=source,
        source_url=spec.url,
        checked_at=now,
        **fields,
        **purpose_fields(spec.purpose, text),
        **spec.extra,
    )


class FirmPages:
    """All firm-loan pages of one bank."""

    kinds = ("loan",)
    runs_on = "github"

    def __init__(self, institution: str, name: str, pages: tuple[PageSpec, ...]) -> None:
        self.id = f"{institution}-firm-loans"
        self.name = f"{name}: кредити за фирми"
        self.institutions = (institution,)
        self.pages = pages
        self.url = pages[0].url

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult:
        result = SourceResult()
        for spec in self.pages:
            text = html_text(fetcher.get(spec.url))
            result.offers.append(read_page(spec, text, self.institutions[0], self.id, now))
        return result


TTK = "https://www.ttk.com.mk/Web/ПРАВНИ_ЛИЦА/Кредити/"
TTK_LINES = TTK + "Кредитни_линии_/"
TTK_SHORT_TERM = Purpose(
    WORKING_CAPITAL,
    r"Намена (За финансирање краткорочни потреби на клиентите за обртни средства и подобрување "
    r"на тековната ликвидност)",
)
TTK_EIB = Purpose(  # the section of the investment loans, whose terms are read
    INVESTMENT,
    r"МСП инвестициони кредити од ЕИБ Намена (За купување материјални средства: Недвижност "
    r"\(освен земјиште\); Опрема; Обртни средства \(не повеќе од 30% од вредноста на кредитот\))",
)
TTK_PAGES = (
    # No purpose: the page only says that the account may be overdrawn.
    PageSpec(
        "overdraft",
        "Овердрафт – револвинг кредит во денари",
        TTK + "Краткорочни_кредити/Овердрафт_-_револвинг_кредит_во_денари.aspx",
        rate=rf"Каматна стапка {PCT}\s*-\s*{PCT} годишна фиксна",
        currency="MKD",
        term=r"Рок До (\d+) \(",
    ),
    PageSpec(
        "short-term-mkd",
        "Краткорочен кредит (во денари)",
        TTK + "Краткорочни_кредити/Краткорочен_кредит.aspx",
        rate=rf"Каматна стапка {PCT}\s*-\s*{PCT} годишна фиксна каматна стапка во денари",
        currency="MKD",
        term=r"Рок До (\d+) \(",
        purpose=TTK_SHORT_TERM,
    ),
    PageSpec(
        "short-term-eur-clause",
        "Краткорочен кредит (со девизна клаузула)",
        TTK + "Краткорочни_кредити/Краткорочен_кредит.aspx",
        rate=rf"{PCT}\s*-\s*{PCT} годишна фиксна каматна стапка за кредити во денари со девизна",
        currency="MKD_EUR",
        term=r"Рок До (\d+) \(",
        purpose=TTK_SHORT_TERM,
    ),
    PageSpec(
        "working-capital-mkd",
        "Долгорочен кредит за трајни обртни средства (до 3 години)",
        TTK + "Долгорочни_кредити/Долгорочен_кредит_за_трајни_обртни_средства.aspx",
        rate=rf"до 3 \(три\) години: {PCT}\s*-\s*{PCT} годишна фиксна",
        currency="MKD",
        term=r"Рок до (\d+) месеци",
        purpose=Purpose(  # the page also describes other long-term loans; the rate is for these
            WORKING_CAPITAL,
            r"(Долгорочни кредити за трајни обртни средства) со рок на отплата до 3",
        ),
    ),
    PageSpec(
        "investment-rbsm",
        "Кредит за инвестиции и развој на приватни трговски друштва преку РБСМ",
        TTK_LINES + "Долгорочен_кредит_за_инвестиции_од_Кредитната_линија_за_финансирање_на_"
        "инвестиции_и_развој_на_приватни_трговски_друштва_преку_РБСМ.aspx",
        rate=rf"{PCT} годишна фиксна каматна стапка",
        currency="MKD",
        term=r"Рок До (\d+) години",
        term_unit=12,
        amount_max=rf"Износ До {NUM} денари",
        amount_currency="MKD",
        conditions="Минимално сопствено учество од 20% од вредноста на инвестицијата",
        purpose=Purpose(
            INVESTMENT, r"Намена (За инвестиции во основни средства за финансирање нови проекти)"
        ),
    ),
    PageSpec(
        "energy-rbsm",
        "Кредит за енергетска ефикасност и обновливи извори преку РБСМ",
        TTK_LINES + "Кредитна_линија_за_финансирање_на_проекти_за_енергетска_ефикасност_ЕЕ_и_"
        "за_обновливи_извори_на_енергија_ОИЕ_преку_РБСМ.aspx",
        rate=rf"до {PCT} годишна фиксна",
        up_to=True,
        currency="MKD",
        term=r"Рок До (\d+) години",
        term_unit=12,
        purpose=Purpose(
            INVESTMENT,
            r"Намена/Износ (Финансирање на проекти за обновливи извори на енергија)",
        ),
    ),
    PageSpec(
        "eib-5",
        "Инвестициски кредит за МСП од ЕИБ V преку РБСМ",
        TTK_LINES + "Кредитна_линија_V_од_ЕИБ_преку_РБСМ.aspx",
        rate=rf"Каматна стапка до {PCT} годишна фиксна",
        up_to=True,
        currency="EUR",
        term=r"Од (\d+) години до (\d+) години",
        term_unit=12,
        amount_min=rf"Од {NUM} евра до [\d.]+ евра \(за мали",
        amount_max=rf"Од [\d.]+ евра до {NUM} евра \(за мали",
        conditions="За мали и средни претпријатија",
        purpose=TTK_EIB,
    ),
    PageSpec(
        "eib-4",
        "Инвестициски кредит за МСП од ЕИБ IV преку РБСМ",
        TTK_LINES + "Кредитна_линија_IV_од_ЕИБ_преку_РБСМ.aspx",
        rate=rf"Каматна стапка до {PCT} годишна фиксна",
        up_to=True,
        currency="EUR",
        term=r"Од (\d+) години до (\d+) години",
        term_unit=12,
        amount_min=rf"Од {NUM} евра до [\d.]+ евра \(за мали",
        amount_max=rf"Од [\d.]+ евра до {NUM} евра \(за мали",
        conditions="За мали и средни претпријатија",
        purpose=TTK_EIB,
    ),
    PageSpec(
        "special-fund-rbsm",
        "Кредит од Посебниот кредитен фонд преку РБСМ",
        TTK_LINES + "Кредитна_линија_Посебен_кредитен_фонд_преку_РБСМ.aspx",
        rate=rf"Договорна фиксна каматна стапка {PCT}",
        currency="MKD_EUR",
        term=r"До (\d+) години[^()]{1,60}\(за финансирање основни средства\)",
        term_unit=12,
        amount_min=rf"Минимален износ на кредитот {NUM} евра",
        amount_max=rf"Максимален износ на кредитот {NUM} евра",
        conditions="Минимум 20% сопствени средства од вкупната инвестиција",
        purpose=Purpose(INVESTMENT, r"Намена (Набавка на основни средства)"),
    ),
    PageSpec(  # the same page: the term depends on the purpose
        "special-fund-working-capital-rbsm",
        "Кредит за обртни средства од Посебниот кредитен фонд преку РБСМ",
        TTK_LINES + "Кредитна_линија_Посебен_кредитен_фонд_преку_РБСМ.aspx",
        rate=rf"Договорна фиксна каматна стапка {PCT}",
        currency="MKD_EUR",
        term=r"До (\d+) години[^()]{1,60}\(за финансирање обртни средства\)",
        term_unit=12,
        amount_min=rf"Минимален износ на кредитот {NUM} евра",
        amount_max=rf"Максимален износ на кредитот {NUM} евра",
        conditions="Минимум 20% сопствени средства од вкупната инвестиција",
        purpose=Purpose(  # "средтва" is the page's own spelling
            WORKING_CAPITAL, r"(Набавка на обртни средтва)"
        ),
    ),
    PageSpec(
        "sme-rbsm",
        "Кредит за МСП преку РБСМ",
        TTK_LINES + "Кредитна_линија_за_МСП_преку_РБСМ.aspx",
        rate=rf"до {PCT} годишна фиксна",
        up_to=True,
        currency="MKD_EUR",
        term=r"Рок До (\d+) години",
        term_unit=12,
        amount_min=rf"Минимален износ на кредитот {NUM} евра",
        amount_max=rf"Максимален износ на кредитот {NUM} евра",
        conditions="Минимум 15% сопствени средства од вкупната инвестиција",
        purpose=Purpose(  # working capital: at most 50% of the loan
            INVESTMENT,
            r"(Најмалку 50% од износот на кредитот да е наменет за набавка на основни средства)",
        ),
    ),
    PageSpec(
        "export-rbsm",
        "Кредит за поддршка на извозот преку РБСМ",
        TTK_LINES + "Кредитна_линија_за_поддршка_на_извозот_преку_РБСМ.aspx",
        rate=rf"до {PCT} годишна фиксна",
        up_to=True,
        currency="MKD_EUR",
        term=r"Рок (\d+) месеци",
        amount_min=rf"Минимален износ на кредитот {NUM} евра",
        amount_max=rf"Максимален износ на кредитот {NUM} евра",
        conditions="Минимум 15% сопствено учество",
        purpose=Purpose(
            WORKING_CAPITAL,
            r"Намена (Средствата се наменети за финансирање обртни средства)",
        ),
    ),
)

CKB = "https://www.ccbank.mk/"
CKB_RATE = rf"Годишна каматна стапка од {PCT} до {PCT} променлива"
CKB_NOTE = "Каматната стапка зависи од рокот, кредитоспособноста, бонитетот и обезбедувањето"
CKB_WORKING_CAPITAL = Purpose(
    WORKING_CAPITAL,
    r"Намена на кредитот (Обртни средства потребни за тековното работење на друштвото)",
)
CKB_PAGES = (
    PageSpec(
        "overdraft",
        "Бизнис кредит „Доверба – овердрафт“",
        CKB + "бизнис_кредит_„доверба_-овердрафт“.aspx",
        rate=CKB_RATE,
        currency="MKD",
        rate_type="variable",
        term=r"Рокот на кредитот е до (\d+) месеци",
        amount_max=rf"Износ на кредитот До {NUM}{EUR}",
        conditions=CKB_NOTE,
        purpose=Purpose(WORKING_CAPITAL, r"наменет за (поддршка на моменталната ликвидност)"),
    ),
    PageSpec(
        "obrt",
        "Бизнис кредит – Обрт",
        CKB + "бизнис_кредит_-_обрт.aspx",
        rate=CKB_RATE,
        currency="MKD",
        rate_type="variable",
        term=r"Рокот на кредитот е до (\d+) месеци",
        conditions=CKB_NOTE,
        purpose=CKB_WORKING_CAPITAL,
    ),
    PageSpec(
        "rast",
        "Бизнис кредит – Раст",
        CKB + "бизнис_кредит_-_раст.aspx",
        rate=CKB_RATE,
        currency="MKD",
        rate_type="variable",
        amount_min=rf"Минимален износ на кредитот {NUM}{EUR}",
        amount_max=rf"Максимален износ на кредитот {NUM}{EUR}",
        conditions=CKB_NOTE,
        purpose=Purpose(
            INVESTMENT,
            r"Намена на кредитот (Финансирање инвестиции, набавка на опрема и "
            r"транспортни средства)",
        ),
    ),
    PageSpec(
        "mikro",
        "Бизнис кредит – Микро",
        CKB + "бизнис_кредит_-_микро.aspx",
        rate=CKB_RATE,
        currency="MKD",
        rate_type="variable",
        term=r"Рокот на кредитот е до (\d+) месеци",
        amount_max=rf"Износ на кредитот До {NUM}{EUR}",
        conditions=CKB_NOTE,
        purpose=Purpose(
            BOTH,
            r"Намена на кредитот (Обртни средства потребни за тековната работа на претпријатието "
            r"и инвестиции)",
        ),
    ),
    PageSpec(
        "eksport",
        "Бизнис кредит – Експорт",
        CKB + "бизнис_кредит_-_експорт.aspx",
        rate=CKB_RATE,
        currency="MKD",
        rate_type="variable",
        term=r"Рокот на кредитот е до (\d+) месеци",
        amount_max=rf"Износ на кредитот До {NUM}{EUR}",
        conditions=CKB_NOTE,
        purpose=CKB_WORKING_CAPITAL,
    ),
)

M_BANKA = "https://mbank.mk/legal-entities/loans"  # one page, one section per loan
M_BANKA_GREEN = r"Зелена транзиција Фиксна каматна стапка: "
M_BANKA_INVESTMENT = r"Инвестициски кредит Инвестицискиот кредит е наменет.{1,700}?"
M_BANKA_PAGES = (
    PageSpec(
        "green-transition",
        "Кредит за зелена транзиција",
        M_BANKA,
        rate=M_BANKA_GREEN + PCT,
        currency="MKD",
        term=M_BANKA_GREEN + r"[\d.,]+% Рок на отплата: до (\d+) месеци",
        no_fees=M_BANKA_GREEN + r".{1,60}Дополнителни трошоци: нема",
        conditions="За обновливи извори на енергија, енергетска ефикасност и модернизација",
        purpose=Purpose(
            INVESTMENT,
            r"зелена транзиција е (наменета за проекти поврзани со обновливи извори на енергија, "
            r"енергетска ефикасност и модернизација на деловните процеси\. Со ваквите инвестиции)",
        ),
    ),
    PageSpec(
        "investment",
        "Инвестициски кредит",
        M_BANKA,
        rate=M_BANKA_INVESTMENT + rf"{PCT} фиксна годишна каматна стапка за целиот период",
        currency="MKD",
        term=M_BANKA_INVESTMENT + r"Рок на отплата до (\d+) години",
        term_unit=12,
        no_fees=M_BANKA_INVESTMENT + r"Без редовни или дополнителни провизии и трошоци",
        conditions="Задолжително сопствено учество 20%; грејс-период до 12 месеци",
        purpose=Purpose(
            INVESTMENT,
            r"Средствата може да се користат за (набавка на опрема, изградба, модернизација и "
            r"други инвестиции)",
        ),
    ),
    PageSpec(
        "business-support",
        "Кредит за поддршка на бизнисот",
        M_BANKA,
        rate=rf"Максимален износ до [\d.]+ ЕУР {PCT} фиксна годишна каматна стапка за целиот",
        currency="MKD",
        amount_max=rf"Максимален износ до {NUM} ЕУР",
        no_fees=r"Без провизии и дополнителни трошоци",
        conditions="Минимално сопствено учество 20%; грејс-период до 12 месеци",
        purpose=Purpose(
            BOTH,
            r"Кредитот за поддршка на бизнисот е наменет за компании кои планираат (инвестиции во "
            r"нова опрема, проширување на капацитетите, подобрување на ликвидноста)",
        ),
    ),
)

STOPANSKA_PAGES = (
    PageSpec(
        "eib-7",
        "Инвестициски кредит за МСП од ЕИБ 7",
        "https://www.stb.com.mk/pravni-lica/kreditni-proizvodi/krediti-od-evropska-investiciona-banka/",
        rate=rf"Каматна стапка: До {PCT} фиксна",
        up_to=True,
        currency="MKD_EUR",
        term=r"Од (\d+) – (\d+) години",
        term_unit=12,
        amount_min=rf"Износ на кредитот {NUM} ЕУР –",
        amount_max=rf"Износ на кредитот [\d.]+ ЕУР – {NUM} ЕУР",
        conditions="За претпријатија со помалку од 250 вработени; грејс-период до 24 месеци",
        purpose=Purpose(  # the working capital loans of this line have other terms
            INVESTMENT, r"(за МСП за инвестициони кредити)"
        ),
    ),
)

HALK_PAGES = (
    PageSpec(
        "efse",
        "Кредит за микро, мали и средни претпријатија (ЕФСЕ)",
        "https://www.halkbank.mk/mk-MK/finansiranje-krupni/kreditni-linii/efse-kreditna-linija/"
        "efse-krediti-za-mikro-mali-i-sredni-pretprijatija",
        rate=rf"варијабилна околу {PCT}",
        currency="MKD_EUR",
        rate_type="variable",
        term=r"Рок: до (\d+) години",
        term_unit=12,
        amount_min=rf"Износ: од {NUM} ЕУР до",
        amount_max=rf"Износ: од [\d.]+ ЕУР до {NUM} ЕУР",
        fee=("Надомест за обработка", rf"Надомест за обработка: до {PCT}, еднократно"),
        conditions="Стапката е 6-месечен ЕУРИБОР плус маржа; повисока за рок над 36 месеци",
        purpose=Purpose(
            BOTH, r"Намена: (за финансирање на работен капитал или инвестициони потреби)"
        ),
    ),
)


class DevelopmentBank:
    """Развојна банка (РБСМ): one page lists every loan it places through banks."""

    id = "rbsm-firm-loans"
    name = "Развојна банка: кредити за фирми"
    url = "https://www.mbdp.com.mk/mk/Products/KreditiranjeKategorija/1"
    institutions = ("rbsm",)
    kinds = ("loan",)
    runs_on = "github"

    #: card title -> id slug
    CARDS = {  # noqa: RUF012
        "ЦЕБ кредитна линија": "ceb",
        "Кредити за инвестиции и развој": "investment",
        "АФД кредитна линија": "afd",
        "Кредити за дигитализација и дигитална трансформација": "digital",
        "Кредити од РБСМ": "own-funds",
        "Кредити за ЕЕ и ОИЕ - сопствени средства на РБСМ": "energy",
        "Кредити за агросектор-ЗКДФ": "agro",
    }
    #: id slug -> purpose. The card of "agro" names production, processing and export only.
    PURPOSES = {  # noqa: RUF012
        "ceb": Purpose(BOTH, r"(Кредити за инвестиции во проекти и кредити за обртни средства)"),
        "investment": Purpose(INVESTMENT, r"(финансирање на инвестиции во основни средства)"),
        "afd": Purpose(INVESTMENT, r"(зелени инвестиции)"),
        "digital": Purpose(INVESTMENT, r"(за инвестиции за поддршка на микро и МСП)"),
        "own-funds": Purpose(BOTH, r"(За трајни обртни средства и инвестиции)"),
        "energy": Purpose(INVESTMENT, r"(за инвестиции од средства на РБСМ)"),
    }

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult:
        tree = LexborHTMLParser(fetcher.get(self.url).decode("utf-8", errors="replace"))
        cards = {}
        for box in tree.css("div.bgr-about"):
            title, info = box.css_first(".a-kreditiranje"), box.css_first(".p-kredit")
            if title and info:
                cards[collapse(title.text())] = collapse(info.text(separator=" "))
        if not cards:
            raise SourceError("no loan cards on the page")
        result = SourceResult()
        for title, info in cards.items():
            if title not in self.CARDS:
                result.problems.append(f"new loan card, not mapped yet: {title}")
                continue
            result.offers.append(self._read_card(title, info, now))
        return result

    def _read_card(self, title: str, info: str, now: datetime) -> Offer:
        slug = self.CARDS[title]
        # Only the sentence about the rate: "над 51% во приватна сопственост" is not one.
        sentence = next((s for s in re.split(r"(?<=[^\d])\.\s*", info) if "камат" in s.lower()), "")
        numbers = find(rf"{PCT}(?: до {PCT})?", sentence, "rate", slug)
        up_to = len(numbers) == 1 and bool(re.search(rf"до {PCT}", sentence))
        return Offer(
            id=f"rbsm-loan-firm-{slug}",
            institution_id="rbsm",
            kind="loan",
            segment="firm",
            product=title,
            currency="MKD",
            rate_type="fixed",
            conditions=info,
            source=self.id,
            source_url=self.url,
            checked_at=now,
            **rate_fields(numbers, up_to),
            **purpose_fields(self.PURPOSES.get(slug), info),
        )


def firm_sources() -> list[FirmPages | DevelopmentBank]:
    return [
        DevelopmentBank(),
        FirmPages("ttk", "ТТК банка", TTK_PAGES),
        FirmPages("ckb", "Централна кооперативна банка", CKB_PAGES),
        FirmPages("m-banka", "М банка", M_BANKA_PAGES),
        FirmPages("stopanska", "Стопанска банка", STOPANSKA_PAGES),
        FirmPages("halk", "Халкбанк", HALK_PAGES),
    ]
