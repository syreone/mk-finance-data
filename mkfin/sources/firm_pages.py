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
from mkfin.models import Fee, Offer, RunsOn
from mkfin.sources.base import SourceResult, collapse, parse_amount, parse_percent
from mkfin.sources.pages import Reader, plain, price_list, scripted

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
class FeeSpec:
    name: str
    percent: str  # regex with one percent group
    period: str = "one_off"
    up_to: bool = False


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
    fees: tuple[FeeSpec, ...] = ()
    no_fees: str | None = None  # regex of the sentence that says there are none
    conditions: str | None = None
    #: Regexes of what ``conditions`` repeats from the page: a formula, a last date, who can apply.
    #: If one is gone, the source fails, so that old conditions never stand beside a new rate.
    facts: tuple[str, ...] = ()
    purpose: Purpose | None = None  # None: the page does not say what the loan is for
    read: Reader = plain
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
    if spec.fees:
        fields["fees"] = [
            Fee(
                name=fee.name,
                percent=parse_percent(find(fee.percent, text, "fee", spec.slug)[0]),
                period=fee.period,
                up_to=fee.up_to,
            )
            for fee in spec.fees
        ]
    elif spec.no_fees:
        find(spec.no_fees, text, "no-fee sentence", spec.slug)
        fields["fees"] = []
    for fact in spec.facts:
        find(fact, text, "condition", spec.slug)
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

    def __init__(
        self,
        institution: str,
        name: str,
        pages: tuple[PageSpec, ...],
        runs_on: RunsOn = "github",
    ) -> None:
        self.id = f"{institution}-firm-loans"
        self.name = f"{name}: кредити за фирми"
        self.institutions = (institution,)
        self.pages = pages
        self.runs_on = runs_on
        self.url = pages[0].url

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult:
        result = SourceResult()
        for spec in self.pages:
            text = spec.read(fetcher, spec.url)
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
TTK_SUPER = TTK + "СУПЕР_БИЗНИС_кредити.aspx"
TTK_SUPER_NOTE = (
    "Само за фирми со платен промет над 150.000.000 ден. во последните 12 месеци, актива над "
    "500.000.000 ден., А категорија на ризик во последните 6 месеци, добивка и ревизорски извештај "
    "за последните 3 години. Ако фирмата подоцна не исполнува два или повеќе од условите, "
    "стапката расте за 2 п.п. Истата стапка важи и со девизна клаузула и во девизи. Обработка на "
    "барањето: 1.200–3.000 ден.; одобрување: најмалку 6.000 ден.; администрирање: најмногу "
    "6.500 ден. годишно"
)
TTK_SUPER_FACTS = (
    r"не исполнува 2 \(два\) или повеќе од наведените критериуми .{0,60}"
    r"каматната стапка на одобрениот кредит за 2пп",
    r"изнесува над 150\.000\.000 денари во последните 12 месеци",
    r"Имаат актива над 500\.000\.000 денари",
    r"Класифицирани во А категорија во последните 6 месеци",
    r"Остваруваат добивка од редовното работење",
    r"ревизорски извештај за последните три финансиски години",
    r"за кредит до 1\.000\.000 ден\. 1\.200 ден\..{1,160}од 10\.000\.001 ден\. 3000 ден\.",
    r"долгорочни кредити – до 2,50% [^;]{1,60}мин\. 6\.000 ден\.; "
    r"краткорочни кредити – до 2,00% мин\. 6\.000 ден\.",
)
TTK_SUPER_YEARLY = FeeSpec(
    "Администрирање", rf"администрирање на кредит - {PCT} макс\. 6\.500 ден\. годишно", "yearly"
)
TTK_FARM = TTK_LINES + "Кредитна_линија_Земјоделски_кредитен_фонд_преку_РБСМ.aspx"
TTK_FARM_RATE = rf"Договорна фиксна каматна стапка {PCT}"
TTK_FARM_PRIMARY = rf"Максимален износ на кредитот {NUM} евра за примарно земјоделско производство"
TTK_FARM_PROCESSING = (
    rf"Максимален износ на кредитот {NUM} евра за преработка на земјоделски производи и за извоз "
    r"на примарни производи"
)
TTK_FARM_ASSETS_TERM = r"До (\d+) години со вклучен грејс-период до 12 месеци"
TTK_FARM_WORKING_TERM = r"Рок До (\d+) години за трајни обртни средства"
TTK_FARM_FACTS = (r"минимум 20% сопствени средства", r"над 51% во приватна сопственост")
TTK_FARM_OWN = (
    "минимум 20% сопствени средства од вкупната инвестиција; над 51% приватна сопственост"
)
TTK_FARM_ASSETS = Purpose(INVESTMENT, r"Намена (Основни средства) \(опрема")
TTK_FARM_WORKING = Purpose(WORKING_CAPITAL, r"; (Обртни средства \(откуп на земјоделски производи)")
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
    PageSpec(
        "working-capital-sme-rbsm",
        "Кредит за трајни обртни средства за МСП преку РБСМ",
        TTK_LINES + "Кредитна_линија_за_трајни_обртни_средства_за_МСП_преку_РБСМ.aspx",
        rate=rf"до {PCT} годишна фиксна каматна стапка за кредити во денари со девизна клаузула",
        up_to=True,
        currency="MKD_EUR",
        term=r"Рок До (\d+) години",
        term_unit=12,
        amount_min=rf"Минимален износ на кредитот {NUM} евра",
        amount_max=rf"Максимален износ на кредитот {NUM} евра",
        conditions="За микро, мали и средни претпријатија со над 51% приватна сопственост; "
        "грејс-период до 6 месеци. Во девизи: до 3-месечен ЕУРИБОР + 3,75 п.п., најмалку 3,75%",
        facts=(
            r"Микро, мали и средни претпријатија кои се над 51% во приватна сопственост",
            r"грејс-период до 6 месеци",
            r"до 3 месечен ЕУРИБОР \+ 3,75 процентни поени, мин\. 3,75%",
        ),
        purpose=Purpose(WORKING_CAPITAL, r"Намена (За набавка на трајни обртни средства)"),
    ),
    PageSpec(
        "super-biznis-short-term",
        "СУПЕР БИЗНИС – краткорочен кредит (само за големи фирми)",
        TTK_SUPER,
        rate=rf"Краткорочен кредит со еднократно ?враќање[^%]{{1,40}}{PCT} фиксна \1% фиксна",
        currency="MKD",
        term=r"обртни средства\. Рок на враќање До (\d+) месеци Услови на враќање Еднократно",
        fees=(
            FeeSpec("Одобрување", rf"краткорочни кредити – до {PCT} мин", up_to=True),
            TTK_SUPER_YEARLY,
        ),
        conditions=TTK_SUPER_NOTE,
        facts=TTK_SUPER_FACTS,
        purpose=Purpose(WORKING_CAPITAL, r"Намена (Претежно за финансирање на обртни средства)"),
    ),
    PageSpec(
        "super-biznis-working-capital",
        "СУПЕР БИЗНИС – кредит за трајни обртни средства (само за големи фирми)",
        TTK_SUPER,
        rate=rf"Долгорочен кредит за трајни обртни средства {PCT} фиксна \1% фиксна",
        currency="MKD",
        term=r"До (\d+) месеци без грејс период \(за трајни обртни средства\)",
        fees=(
            FeeSpec("Одобрување", rf"долгорочни кредити – до {PCT} \(", up_to=True),
            TTK_SUPER_YEARLY,
        ),
        conditions=TTK_SUPER_NOTE,
        facts=TTK_SUPER_FACTS,
        purpose=Purpose(
            WORKING_CAPITAL, r"(Долгорочен кредит за трајни обртни средства) [\d,]+% фиксна"
        ),
    ),
    PageSpec(  # one page: the amount depends on the activity, the term on the purpose
        "farm-primary-rbsm",
        "Земјоделски кредит за примарно производство преку РБСМ",
        TTK_FARM,
        rate=TTK_FARM_RATE,
        currency="MKD_EUR",
        term=TTK_FARM_ASSETS_TERM,
        term_unit=12,
        amount_max=TTK_FARM_PRIMARY,
        conditions=f"За примарно земјоделско производство; {TTK_FARM_OWN}; "
        "грејс-период до 12 месеци",
        facts=TTK_FARM_FACTS,
        purpose=TTK_FARM_ASSETS,
    ),
    PageSpec(
        "farm-primary-working-capital-rbsm",
        "Земјоделски кредит за обртни средства за примарно производство преку РБСМ",
        TTK_FARM,
        rate=TTK_FARM_RATE,
        currency="MKD_EUR",
        term=TTK_FARM_WORKING_TERM,
        term_unit=12,
        amount_max=TTK_FARM_PRIMARY,
        conditions=f"За примарно земјоделско производство; {TTK_FARM_OWN}",
        facts=TTK_FARM_FACTS,
        purpose=TTK_FARM_WORKING,
    ),
    PageSpec(
        "farm-processing-rbsm",
        "Земјоделски кредит за преработка и извоз преку РБСМ",
        TTK_FARM,
        rate=TTK_FARM_RATE,
        currency="MKD_EUR",
        term=TTK_FARM_ASSETS_TERM,
        term_unit=12,
        amount_max=TTK_FARM_PROCESSING,
        conditions="За преработка на земјоделски производи и извоз на примарни производи; "
        f"{TTK_FARM_OWN}; грејс-период до 12 месеци",
        facts=TTK_FARM_FACTS,
        purpose=TTK_FARM_ASSETS,
    ),
    PageSpec(
        "farm-processing-working-capital-rbsm",
        "Земјоделски кредит за обртни средства за преработка и извоз преку РБСМ",
        TTK_FARM,
        rate=TTK_FARM_RATE,
        currency="MKD_EUR",
        term=TTK_FARM_WORKING_TERM,
        term_unit=12,
        amount_max=TTK_FARM_PROCESSING,
        conditions="За преработка на земјоделски производи и извоз на примарни производи; "
        f"{TTK_FARM_OWN}",
        facts=TTK_FARM_FACTS,
        purpose=TTK_FARM_WORKING,
    ),
)

CKB = "https://www.ccbank.mk/"
CKB_RATE = rf"Годишна каматна стапка од {PCT} до {PCT} променлива"
CKB_NOTE = "Каматната стапка зависи од рокот, кредитоспособноста, бонитетот и обезбедувањето"
CKB_LIMIT = "не повеќе од денарска противвредност на "
CKB_FARM_NOTE = (
    f"За земјоделски производители со приходи до 50.000 ЕУР; грејс-период до 6 месеци. {CKB_NOTE}"
)
CKB_FARM_FACTS = (
    r"земјоделски производители со приходи генерирани од основната дејност до 50\.000 EUR",
    r"Максимален грејс-период за главнината по кредитот е до 6 месеци",
)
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
        amount_max=rf"За кредити со рок до 60 месеци (?:(?!не повеќе).)*{CKB_LIMIT}{NUM}{EUR}",
        conditions=f"Најмногу 600.000 ЕУР за рок до 60 месеци, 400.000 до 36, 300.000 до 24 и "
        f"200.000 до 12 месеци, и најмногу 60%, 30%, 25% и 20% од приходите од продажба. "
        f"{CKB_NOTE}",
        facts=tuple(
            rf"со рок до {months} месеци (?:(?!не повеќе).)*{share} ?% од приходите од продажба"
            rf"(?:(?!не повеќе).)*{CKB_LIMIT}{amount}{EUR}"
            for months, share, amount in (
                (12, "2 ?0", "200 ?000"),
                (24, "2 ?5", "3 ?00 ?000"),
                (36, "3 ?0", "400 ?000"),
                (60, "60", "600 ?000"),
            )
        ),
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
    *(
        PageSpec(  # one page: the term depends on the purpose
            slug,
            product,
            CKB + "микро_земјоделски_кредит.aspx",
            rate=rf"Годишна каматна стапка од {PCT} до {PCT} променлива",
            currency="MKD",
            rate_type="variable",
            term=rf"{kind}: Рокот на кредитот е до (\d+) месеци",
            amount_min=rf"Минимален износ на кредитот е {NUM}{EUR}",
            amount_max=rf"Максимален износ на кредитот е {NUM}{EUR}",
            conditions=CKB_FARM_NOTE,
            facts=CKB_FARM_FACTS,
            purpose=Purpose(purposes, rf"({kind}): Рокот"),
        )
        for slug, product, kind, purposes in (
            (
                "farm-working-capital",
                "Микро земјоделски кредит за обртни средства",
                "Кредит за обртни средства",
                WORKING_CAPITAL,
            ),
            (
                "farm-investment",
                "Микро земјоделски кредит за инвестиции",
                "Инвестициски кредит",
                INVESTMENT,
            ),
        )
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

STOPANSKA_EIB = (
    "https://www.stb.com.mk/pravni-lica/kreditni-proizvodi/krediti-od-evropska-investiciona-banka/"
)
STOPANSKA_PAGES = (
    PageSpec(
        "eib-7",
        "Инвестициски кредит за МСП од ЕИБ 7",
        STOPANSKA_EIB,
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
    PageSpec(  # an investment loan: working capital has a limit of its own, for firms of any size
        "eib-7-mid-cap",
        "Кредит за средно капитализирани претпријатија од ЕИБ 7",
        STOPANSKA_EIB,
        rate=rf"Каматна стапка: До {PCT} фиксна",
        up_to=True,
        currency="MKD_EUR",
        term=r"Од (\d+) – (\d+) години со вклучен грејс до 24 месеци за инвестициониот кредит",
        term_unit=12,
        amount_min=rf"{NUM} ЕУР – [\d.]+ ЕУР, за средно-капитализирани претпријатија",
        amount_max=rf"ЕУР – {NUM} ЕУР, за средно-капитализирани претпријатија",
        conditions="За претпријатија со 250 до 3.000 вработени; грејс-период до 24 месеци. Рокот "
        "за трајни обртни средства е до 36 месеци",
        facts=(
            r"најмалку 250, но не повеќе од 3\.000 вработени",
            r"ЕУР, за трајни обртни средства",
            r"До 36 месеци, со вклучен грејс до 6 месеци за финансирање на трајни обртни средства",
        ),
        purpose=Purpose(INVESTMENT, r"Намена (Инвестиционен кредит), кредити за трајни обртни"),
    ),
    PageSpec(  # no highest amount: the page has "666.7000 ЕУР"
        "eib-7-working-capital",
        "Кредит за трајни обртни средства од ЕИБ 7",
        STOPANSKA_EIB,
        rate=rf"Каматна стапка: До {PCT} фиксна",
        up_to=True,
        currency="MKD_EUR",
        term=r"До (\d+) месеци, со вклучен грејс до 6 месеци за финансирање на трајни обртни",
        amount_min=rf"{NUM} ЕУР – [\d.]+ ЕУР, за трајни обртни средства",
        conditions="Грејс-период до 6 месеци; најголемиот износ не е јасно напишан на страницата",
        facts=(r"666\.7000 ЕУР, за трајни обртни средства",),
        purpose=Purpose(WORKING_CAPITAL, r"ЕУР, (за трајни обртни средства)"),
    ),
)

#: The model needs a rate type, but a page may give one number without saying which it is.
TYPE_UNSTATED = "страницата не кажува дали стапката е фиксна или променлива"

HALK = "https://www.halkbank.mk/mk-MK/finansiranje/kreditni-linii/"
HALK_RBSM = HALK + "od-razvojna-banka-na-rsm/"


def halk_efse(
    slug: str, product: str, page: str, purpose: str, who: str = "", facts: tuple[str, ...] = ()
) -> tuple[PageSpec, PageSpec]:
    """A loan of the ЕФСЕ line: up to 36 months at one rate, longer ones at another."""
    shared = {
        "url": HALK + "efse-kreditna-linija/" + page,
        "currency": "MKD_EUR",
        "rate_type": "variable",
        "amount_min": rf"Износ: од {NUM} ЕУР до",
        "amount_max": rf"Износ: од [\d.]+ ЕУР до {NUM} ЕУР",
        "fees": (
            FeeSpec(
                "Надомест за обработка",
                rf"Надомест за обработка: (?:Од [\d,]+ ?% )?до {PCT}, еднократно",
                up_to=True,
            ),
        ),
        "facts": facts,
        "purpose": Purpose(BOTH, purpose),
    }

    def rate(margin: str, term: str) -> str:
        index = r"6 ?[mм]\.? ?(?:EURIBOR|еурибор)"
        return rf"варијабилна (?:околу|кс) {PCT} \({margin} п\.п\.? \+ {index}\) - за рок {term}"

    note = "стапката е 6-месечен ЕУРИБОР + {} п.п., а процентот е оној што го наведува банката"
    return (
        PageSpec(
            slug,
            product,
            rate=rate("2,60", "до 36 месеци"),
            term=r"за рок до (\d+) месеци",
            conditions=f"{who}За рок до 36 месеци; {note.format('2,60')}",
            **shared,
        ),
        PageSpec(
            f"{slug}-over-36m",
            f"{product}, рок над 36 месеци",
            rate=rate("2,70", "над 36 месеци"),
            term=r"Рок: до (\d+) години",
            term_unit=12,
            conditions=f"{who}За рок над 36 месеци; {note.format('2,70')}",
            extra={"term_min_months": 37},
            **shared,
        ),
    )


HALK_DIGITAL = {
    "url": HALK_RBSM + "kreditna-linija-ddt-ee-oie",
    "rate": rf"Каматна стапка: До {PCT} фиксна годишно",
    "up_to": True,
    "currency": "EUR",
    "term_unit": 12,
    "fees": (FeeSpec("Надомест за обработка", rf"Надомест за обработка: {PCT} од одобрениот"),),
}
HALK_PAGES = (
    *halk_efse(
        "efse",
        "Кредит за микро, мали и средни претпријатија (ЕФСЕ)",
        "efse-krediti-za-mikro-mali-i-sredni-pretprijatija",
        r"Намена: (за финансирање на работен капитал или инвестициони потреби)",
    ),
    *halk_efse(
        "efse-farm",
        "Кредит за одржлива земјоделска активност (ЕФСЕ)",
        "efse-krediti-za-odrzliva-zemjodelska-aktivnost",
        r"Намена: (за финансирање на работен капитал или инвестиционите потреби)",
        "За одржливо земјоделство: најмалку 60% од кредитот за мерки од листата на банката. ",
        (r"минимум 60% од износот на кредитот за одржлива земјоделска активност",),
    ),
    PageSpec(
        "energy-rbsm",
        "Кредит за енергетска ефикасност и обновливи извори преку РБСМ",
        HALK_RBSM + "kredit-za-ee-i-oie",
        rate=rf"Каматна стапка: До {PCT} фиксна годишно",
        up_to=True,
        currency="MKD",
        term=r"\(ОИЕ\): до (\d+) години",
        term_unit=12,
        fees=(
            FeeSpec(
                "Надомест за обработка",
                rf"Надомест за обработка: До {PCT} од одобрениот",
                up_to=True,
            ),
        ),
        conditions="За микро, мали и средни друштва. Енергетска ефикасност: до 8 години, проект до "
        "30.750.000 ден.; обновливи извори: до 12 години, проект до 49.200.000 ден.",
        facts=(
            r"Корисници: микро, мали и средни трговски друштва",
            r"Максимална вредност на проектот е 30\.750\.000 денари Обновливи",
            r"Максимална вредност на проектот е 49\.200\.000 денари Рок",
            r"\(ЕЕ\) : до 8 години",
        ),
        purpose=Purpose(INVESTMENT, r"Намена: (Финансирање на проекти за енергетската ефикасност)"),
    ),
    PageSpec(  # one page: the amount and the term depend on the purpose
        "digital-energy-rbsm",
        "Кредит за дигитализација, енергетска ефикасност и обновливи извори преку РБСМ",
        term=r"За основни средства: (?:до )+(\d+) години",
        amount_min=rf"за основни средства - минимум: {NUM} ЕУР",
        amount_max=rf"за основни средства - минимум: [\d.]+ ЕУР, максимум {NUM} ЕУР",
        conditions="За микро, мали и средни друштва; за дигитализација, енергетска ефикасност или "
        "обновливи извори; грејс-период до 12 месеци",
        facts=(
            r"Корисници: микро, мали и средни трговски друштва",
            r"8 години со вклучен грејс период до 12 месеци",
        ),
        purpose=Purpose(INVESTMENT, r"1\) (Набавка на основни средства)"),
        **HALK_DIGITAL,
    ),
    PageSpec(
        "digital-working-capital-rbsm",
        "Кредит за обртни средства за дигитализација преку РБСМ",
        term=r"За обртни средства: (?:до )+(\d+) години",
        amount_min=rf"за обртни средства- минимум: {NUM} ЕУР",
        amount_max=rf"за обртни средства- минимум: [\d.]+ ЕУР, максимум {NUM} ЕУР",
        conditions="За микро, мали и средни друштва; за веб-страници, софтверски претплати, "
        "дигитален маркетинг и услуги во облак; грејс-период до 6 месеци",
        facts=(
            r"Корисници: микро, мали и средни трговски друштва",
            r"Изработка и одржување на веб страници",
            r"5 години со вклучен грејс период до 6 месеци",
        ),
        purpose=Purpose(WORKING_CAPITAL, r"2\) (Набавка на обртни средства)"),
        **HALK_DIGITAL,
    ),
    PageSpec(
        "eib-5",
        "Кредит за обртни средства од ЕИБ 5 преку РБСМ",
        HALK_RBSM + "eib-5",
        rate=rf"Каматна стапка: до {PCT}",
        up_to=True,
        currency="EUR",
        term=r"Рок на отплата: до (\d+) години",
        term_unit=12,
        amount_min=rf"Износ на кредитот: {NUM} EUR",
        amount_max=rf"Износ на кредитот: [\d.]+ EUR\s*-\s*{NUM} ЕУР",
        conditions="За претпријатија со помалку од 3.000 вработени; грејс-период до 6 месеци; "
        + TYPE_UNSTATED,
        facts=(r"помалку од 3\.000 вработени", r"и 6 месеци грејс период"),
        purpose=Purpose(WORKING_CAPITAL, r"Намена: (обртни средства)"),
    ),
    PageSpec(
        "afd-green",
        "Кредит за зелени инвестиции (АФД) преку РБСМ",
        HALK_RBSM + "adf-krediti-za-zeleni-investicii",
        rate=rf"Каматна стапка: {PCT} фиксна",
        currency="EUR",
        term=r"Рок на отплата: минимум (\d+) години, а максимум до (\d+) години",
        term_unit=12,
        amount_min=rf"Износ на кредитот: {NUM} EUR",
        amount_max=rf"Износ на кредитот: [\d.]+ EUR\s*-\s*{NUM} ЕУР",
        conditions="Само за зелени инвестиции; отплата најдоцна до 30.11.2038, па рокот сега е "
        "пократок од 15 години; грејс-период до 3 години",
        facts=(r"грејс период до 3 години, но не покасно од 30\.11\.2038",),
        purpose=Purpose(INVESTMENT, r"За ,,(Зелени инвестиции)”"),
    ),
    PageSpec(  # "short-term" is up to 12 months, as in the page's fees; longer ones have a formula
        "kfw-short-term",
        "Краткорочен кредит за микро, мали и средни претпријатија (KFW) преку РБСМ",
        HALK_RBSM + "kfw",
        rate=rf"за краткорочни кредити - {PCT} фиксна годишно",
        currency="EUR",
        term=r"% за кредити до (\d+) месеци рок на отплата",
        amount_max=rf"Износ на кредитот: до {NUM} ЕУР",
        fees=(FeeSpec("Надомест за обработка", rf"{PCT} за кредити до 12 месеци рок"),),
        conditions="За рок до 12 месеци; отплата најдоцна до 30.11.2028. Подолги кредити: "
        "3-месечен ЕУРИБОР + 2,5 п.п., најмалку 4,75%, со надомест 0,50%",
        facts=(
            r"Рок на отплата: до 30\.11\.2028",
            r"0[.,]50% за кредити над 12 месеци",
            r"за долгорочни кредити - 2,5 п\.п \+ 3м ЕУРИБОР годишно, но не пониско од 4,75%",
        ),
        purpose=Purpose(BOTH, r"Намена: (Основни и обртни средства)"),
    ),
)


def section(start: str) -> str:
    """Anything after the heading ``start``, up to the next loan on the same page."""
    return rf"{start} Намена на кредитот (?:(?!Намена на кредитот).)*?"


KB = "https://www.kb.mk/"
KB_EIB = section("Инвестициони кредити за мали и средни претпријатија и зелена транзиција")
KB_EIB_WORKING = section(
    "Кредити за трајни обртни средства за мали и средни претпријатија и зелена транзиција"
)
KB_EIB_MID = section("Кредити за проекти на mid-cap компании и за зелена транзиција")
KB_SME = section(r"Кредити за развој на микро, мали и средни претпријатија \(МСП\)")
KB_EXPORT = section(r"Кредити за поддршка на извозот \(ПИА\)")
KB_WORKING = section(r"Кредити за трајни обртни средства \(ТОС\)")
KB_FORMULA = (
    "Во евра: 3-месечен ЕУРИБОР + 3,75%, променлива. За денарските кредити " + TYPE_UNSTATED
)


def kb_eib(heading: str) -> dict[str, object]:
    return {
        "url": KB + "eib-vii-msp-kapitalizirani-pretprijatija-i-zelena-tranzicija.nspx",
        "rate": heading + rf"Каматна стапка {PCT} годишно",
        "currency": "EUR",
        "term_unit": 12,
        "fees": (
            FeeSpec("Провизија", heading + rf"Провизии {PCT} од одобрениот"),
            FeeSpec("Годишна провизија", heading + rf"{PCT} годишно антиципативно", "yearly"),
        ),
        "read": scripted,
    }


def kb_rbsm(heading: str, *facts: str) -> dict[str, object]:
    return {
        "url": KB + "linija-mse-mbpr-izvoz.nspx",
        "rate": heading + rf"Каматна стапка {PCT} годишно за кредити одобрени во денари",
        "currency": "MKD_EUR",
        "term": heading + r"Рок на отплата до (\d+) години",
        "term_unit": 12,
        "amount_min": heading + rf"Износ на кредит од {NUM} евра",
        "amount_max": heading + rf"Износ на кредит од [\d.]+ евра до {NUM} евра",
        "fees": (FeeSpec("Провизија", heading + rf"Провизии {PCT} од износот"),),
        "facts": (
            r"со сопствено учество од најмалку 15%",
            heading
            + r"тримесечен ЕУРИБОР \+ 3,75% годишно, променлива за кредити одобрени во евра",
            *(heading + fact for fact in facts),
        ),
        "read": scripted,
    }


KOMERCIJALNA_PAGES = (
    PageSpec(
        "eib-7",
        "Инвестициски кредит за МСП и зелена транзиција од ЕИБ VII",
        term=KB_EIB + r"Рок на отплата од (\d+) до (\d+) години",
        amount_max=KB_EIB + rf"Износ на кредитот до {NUM} евра",
        conditions="За претпријатија со најмногу 250 вработени; грејс-период до 2 години; "
        + TYPE_UNSTATED,
        facts=(r"не надминуваат 250 вработени", KB_EIB + r"Грејс период до 2 години"),
        purpose=Purpose(INVESTMENT, r"Намена на кредитот (Инвестиции во материјални средства)"),
        **kb_eib(KB_EIB),
    ),
    PageSpec(
        "eib-7-working-capital",
        "Кредит за трајни обртни средства за МСП и зелена транзиција од ЕИБ VII",
        term=KB_EIB_WORKING + r"Рок на отплата до (\d+) години",
        amount_max=KB_EIB_WORKING + rf"Износ на кредитот до {NUM} евра",
        conditions="За претпријатија со најмногу 250 вработени; грејс-период до 6 месеци; "
        + TYPE_UNSTATED,
        facts=(r"не надминуваат 250 вработени", KB_EIB_WORKING + r"Грејс период до 6 месеци"),
        purpose=Purpose(
            WORKING_CAPITAL,
            r"(Финансирање на обртни средства за потребите на бизнис активностите)",
        ),
        **kb_eib(KB_EIB_WORKING),
    ),
    PageSpec(  # no purpose: the page only says "projects"
        "eib-7-mid-cap",
        "Кредит за средно капитализирани претпријатија од ЕИБ VII",
        term=KB_EIB_MID + r"Рок на отплата до (\d+) години",
        amount_min=KB_EIB_MID + rf"Износ на кредитот од {NUM} евра",
        amount_max=KB_EIB_MID + rf"Износ на кредитот од [\d.]+ евра до {NUM} евра",
        conditions="За проекти на претпријатија со 250 до 3.000 вработени; грејс-период до "
        "24 месеци; " + TYPE_UNSTATED,
        facts=(r"со 250 до 3\.000 вработени", KB_EIB_MID + r"Грејс период до 24 месеци"),
        **kb_eib(KB_EIB_MID),
    ),
    PageSpec(
        "sme-rbsm",
        "Кредит за развој на микро, мали и средни претпријатија преку РБСМ",
        conditions="Минимум 15% сопствено учество; грејс-период до 1 година. " + KB_FORMULA,
        purpose=Purpose(  # working capital: at most 50% of the loan
            INVESTMENT,
            r"(набавка на основни средства, недвижности и земјиште за изградба на деловен објект, "
            r"опрема, \(минимум 50% од вредноста на кредитот\))",
        ),
        **kb_rbsm(KB_SME, r"Грејс период до 1 година"),
    ),
    PageSpec(
        "export-rbsm",
        "Кредит за поддршка на извозот преку РБСМ",
        conditions="За извоз; минимум 15% сопствено учество; грејс-период до 6 месеци. "
        + KB_FORMULA,
        purpose=Purpose(
            WORKING_CAPITAL,
            r"(Набавка на обртни средства за подготовка на производство наменето за извоз)",
        ),
        **kb_rbsm(KB_EXPORT, r"Грејс период до 6 месеци"),
    ),
    PageSpec(
        "working-capital-rbsm",
        "Кредит за трајни обртни средства преку РБСМ",
        conditions="Минимум 15% сопствено учество. " + KB_FORMULA,
        purpose=Purpose(
            WORKING_CAPITAL, r"\(ТОС\) Намена на кредитот (Набавка на обртни средства)"
        ),
        **kb_rbsm(KB_WORKING),
    ),
)

NLB = "https://www.nlb.mk/mikro/krediti/kreditna-linija/"
NLB_EIB = {
    "url": NLB + "rbsm-eib-investiciski-krediti",
    "rate": rf"Фиксна каматна стапка {PCT}",
    "currency": "EUR",
    "term": r"Рок на отплата Од (\d+) до (\d+) години",
    "term_unit": 12,
    "facts": (r"Грејс период До 24 месеци",),
    "purpose": Purpose(INVESTMENT, r"РБСМ-ЕИБ-(Инвестициски кредити за МСП и Mid-cap)"),
}
NLB_FARM = {
    "url": NLB + "zkdf-kreditna-linija",
    "currency": "EUR",
    "term": r"Рок на отплата До (\d+) години",
    "term_unit": 12,
    "amount_max": rf"До {NUM} еур за претпријатија со земјоделска дејност",
    "facts": (r"Грејс период До 24 месеци",),
    "purpose": Purpose(BOTH, r"потреба од (набавка на основни и обртни средства)"),
}
NLB_PAGES = (
    PageSpec(
        "eib-investment",
        "Инвестициски кредит за МСП од ЕИБ преку РБСМ",
        amount_max=rf"До {NUM} ЕУР за МСП проекти",
        conditions="За микро, мали и средни претпријатија; грејс-период до 24 месеци",
        **NLB_EIB,
    ),
    PageSpec(
        "eib-investment-mid-cap",
        "Инвестициски кредит за средно капитализирани претпријатија од ЕИБ преку РБСМ",
        amount_max=rf"до {NUM} ЕУР за Mid- ?cap проекти",
        conditions="Само за средно капитализирани (mid-cap) претпријатија; грејс-период до "
        "24 месеци",
        **NLB_EIB,
    ),
    PageSpec(
        "eib-working-capital",
        "Кредит за трајни обртни средства од ЕИБ преку РБСМ",
        NLB + "rsbm-eib-trajni-obrtni-sredstva",
        rate=rf"Фиксна каматна стапка {PCT}",
        currency="EUR",
        term=r"Рок на отплата До (\d+) години",
        term_unit=12,
        amount_max=rf"Износ на кредит До {NUM}{EUR}",
        conditions="За микро, мали, средни и средно капитализирани претпријатија; грејс-период до "
        "6 месеци",
        facts=(r"Грејс период До 6 месеци",),
        purpose=Purpose(WORKING_CAPITAL, r"РБСМ-ЕИБ-(Трајни обртни средства)"),
    ),
    PageSpec(
        "farm-primary",
        "Земјоделски кредит за примарно производство (ЗКДФ)",
        rate=rf"Фиксна каматна стапка {PCT} за микро и примарно земјоделско производство",
        conditions="За микро и примарно земјоделско производство; грејс-период до 24 месеци",
        **NLB_FARM,
    ),
    PageSpec(
        "farm-processing",
        "Земјоделски кредит за преработка и трговија (ЗКДФ)",
        rate=rf"{PCT} за преработка и трговија со земјоделски производи",
        conditions="За преработка и трговија со земјоделски производи; грејс-период до 24 месеци",
        **NLB_FARM,
    ),
)

PCB = "https://www.pcb.mk/"
PCB_EIB = {
    "url": PCB + "mbpr-kreditna-linija-za-izvoz.nspx",  # the address is of an older loan
    "rate": rf"Годишна каматна стапка До {PCT}",
    "up_to": True,
    "currency": "EUR",
    "term_unit": 12,
    "read": scripted,
}
PCB_FEE_NOTE = "надомест најмалку 15.000 ден. или 250 ЕУР"
PCB_PRICES = {
    "url": PCB + "tarifi.nspx",  # the address of the PDF changes with every price list
    "currency": "MKD",
    "term_unit": 12,
    "read": price_list(
        r"Тарифа за правни лица со важност од (\d\d\.\d\d\.\d{4}) .*", "Валидна од {}"
    ),
}


def pcb_business(
    slug: str, product: str, heading: str, who: str, purpose: Purpose | None, *, capped: bool
) -> PageSpec:
    """A loan of the price list whose rate is fixed for 36 months and then follows an index."""
    row = heading + r" Валута МКД/ЕУР (?:(?!Надоместок при исплата).)*?"
    later = (
        r"\s*-+\s*фиксна до 36 м, потоа варијабилна поврзана со благајнички записи за Каматна "
        r"стапка кредити со МКД валута или со 6 месечен ЕУРИБОР за кредити со ЕУР валута"
    )
    return PageSpec(
        slug,
        product,
        rate=row + rf"год(?:ини)? {PCT}(?:-{PCT})?{later}",
        rate_type="combined",
        term=row + r"Максимален рок (\d+) год",
        amount_max=row + rf"Износ до {NUM} еур" if capped else None,
        fees=(FeeSpec("Надомест при исплата", row + rf"Надоместок при исплата {PCT} или мин"),),
        conditions=f"{who}фиксна до 36 месеци; после 36 месеци варијабилна, врзана за "
        "благајнички записи (кредит во денари) или за 6-месечен ЕУРИБОР (кредит во евра). "
        f"Истата почетна стапка важи и во евра; {PCB_FEE_NOTE}",
        facts=(row + r"Надоместок при исплата [\d.]+% или мин\.? 15\.000 ?мкд/250 ?еур",),
        purpose=purpose,
        **PCB_PRICES,
    )


PROKREDIT_PAGES = (
    pcb_business(
        "business",
        "Бизнис кредит (годишен обрт над 10.000.000 ден.)",
        "БИЗНИС КРЕДИТИ ЗА ИНВЕСТИЦИИ И КРАТКОРОЧНИ ПОТРЕБИ ЗА КЛИЕНТИ СО ГОДИШЕН ОБРТ НАД МКД "
        "10,000,000",
        "За фирми со годишен обрт над 10.000.000 ден.; ",
        Purpose(INVESTMENT, r"БИЗНИС КРЕДИТИ ЗА (ИНВЕСТИЦИИ И КРАТКОРОЧНИ ПОТРЕБИ)"),
        capped=False,
    ),
    pcb_business(
        "business-small",
        "Бизнис кредит за инвестиции (годишен обрт до 10.000.000 ден.)",
        "БИЗНИС КРЕДИТИ ЗА ИНВЕСТИЦИИ ЗА КЛИЕНТИ СО ГОДИШЕН ОБРТ ДО МКД 10,000,000",
        "За фирми со годишен обрт до 10.000.000 ден.; ",
        Purpose(INVESTMENT, r"БИЗНИС КРЕДИТИ ЗА (ИНВЕСТИЦИИ) ЗА КЛИЕНТИ"),
        capped=True,
    ),
    pcb_business(
        "startup",
        "Кредит за стартапи",
        r"КРЕДИТНИ ПРОИЗВОДИ ЗА ПРАВНИ ЛИЦА \(СТАРТАПИ\)",
        "Само за стартапи; ",
        None,
        capped=True,
    ),
    PageSpec(  # the price list has the two short-term products side by side
        "overdraft",
        "Дозволено пречекорување",
        rate=rf"Дозволено пречекорување Кредитна линија .{{1,90}}?Каматна стапка {PCT}\s*-\s*{PCT}"
        r"-фиксна",
        term=r"Дозволено пречекорување Кредитна линија .{1,40}?Максимален рок (\d+) год",
        fees=(
            FeeSpec(
                "Надомест при исплата",
                rf"к\.с\. Надоместок при исплата {PCT} или мин\. 15\.000 мкд/250 еур \d",
            ),
        ),
        conditions=f"Само во денари; {PCB_FEE_NOTE}",
        facts=(r"Дозволено пречекорување Кредитна линија Валута МКД МКД/ЕУР",),
        **PCB_PRICES,
    ),
    PageSpec(
        "credit-line",
        "Кредитна линија",
        rate=rf"Дозволено пречекорување Кредитна линија .{{1,120}}?к\.с\. {PCT}\s*-\s*{PCT}-фиксна",
        term=r"Дозволено пречекорување Кредитна линија .{1,40}?Максимален рок \d+ год (\d+) год",
        fees=(
            FeeSpec(
                "Надомест при исплата",
                r"к\.с\. Надоместок при исплата [\d.]+% или мин\. 15\.000 мкд/250 еур "
                rf"{PCT} или мин\. 15\.000 мкд/250 еур",
            ),
        ),
        conditions=f"Истата стапка важи и во евра; {PCB_FEE_NOTE}; 0,50% за неискористениот дел",
        facts=(
            r"Дозволено пречекорување Кредитна линија Валута МКД МКД/ЕУР",
            r"Надоместок за неискористен дел Без надоместок 0\.50%",
        ),
        **PCB_PRICES,
    ),
    PageSpec(
        "eib-7",
        "Инвестициски кредит за МСП и зелена транзиција од ЕИБ 7 преку РБСМ",
        term=r"1\. Инвестициски кредит: (\d+) -(\d+) години",
        amount_min=rf"1\. МСП проекти-инвестиционен кредит[^:]*: - {NUM} ЕУР",
        amount_max=rf"1\. МСП проекти-инвестиционен кредит[^:]*: - [\d.]+ ЕУР-{NUM} ЕУР",
        conditions="За мали и средни претпријатија; грејс-период до 1 година; " + TYPE_UNSTATED,
        facts=(r"Грејс период 1\. Инвестициски кредит: до 1 година",),
        purpose=Purpose(INVESTMENT, r"1\. МСП проекти-(инвестиционен кредит)"),
        **PCB_EIB,
    ),
    PageSpec(
        "eib-7-working-capital",
        "Кредит за трајни обртни средства од ЕИБ 7 преку РБСМ",
        term=r"2\. ТОС-обртни средства: (\d+) -(\d+) години",
        amount_min=rf"2\. ТОС-обртни средства[^:]*: - {NUM} ЕУР",
        amount_max=rf"2\. ТОС-обртни средства[^:]*: - [\d.]+ ЕУР-{NUM} ЕУР",
        conditions="За мали, средни и средно капитализирани претпријатија; грејс-период до "
        "6 месеци; " + TYPE_UNSTATED,
        facts=(r"2\. ТОС-обртни средства: до 6 месеци",),
        purpose=Purpose(WORKING_CAPITAL, r"2\. ТОС-(обртни средства)"),
        **PCB_EIB,
    ),
    PageSpec(  # an investment loan: working capital has a limit of its own, for firms of any size
        "eib-7-mid-cap",
        "Кредит за средно капитализирани претпријатија од ЕИБ 7 преку РБСМ",
        term=r"Рок на отплата 1\. Инвестициски кредит: (\d+) -(\d+) години",
        amount_min=rf"3\. MID-CAP проекти[^:]*: - {NUM}-",
        amount_max=rf"3\. MID-CAP проекти[^:]*: - [\d.]+-{NUM} ЕУР",
        conditions="Само за средно капитализирани (mid-cap) претпријатија; грејс-период до "
        "1 година. Рокот за обртни средства е 2–3 години; " + TYPE_UNSTATED,
        facts=(
            r"2\. ТОС-обртни средства: 2 -3 години",
            r"Грејс период 1\. Инвестициски кредит: до 1 година",
        ),
        purpose=Purpose(INVESTMENT, r"Рок на отплата 1\. (Инвестициски кредит): "),
        **PCB_EIB,
    ),
    PageSpec(
        "sme-rbsm",
        "Кредит за развој на мали и средни претпријатија преку РБСМ",
        PCB + "mbpr-msp.nspx",
        rate=rf"Годишна каматна стапка до {PCT}",
        up_to=True,
        currency="MKD_EUR",
        term=r"Рок на отплата до (\d+) месеци",
        amount_min=rf"Износ од {NUM} до [\d.]+ ЕУР",
        amount_max=rf"Износ од [\d.]+ до {NUM} ЕУР",
        conditions="Минимум 15% сопствено учество; грејс-период до 12 месеци; " + TYPE_UNSTATED,
        facts=(r"сопствено учество, најмалку 15%", r"Грејс период до 12 месеци"),
        purpose=Purpose(  # working capital: at most 50% of the loan
            INVESTMENT,
            r"Намена (набавка на основни средства \(максимум 50% од овој кредит може да се "
            r"искористи за обртни средства\))",
        ),
        read=scripted,
    ),
)

ALTA = "https://www.altabanka.com.mk/mk-MK/"
ALTA_RATES = r"Вид на каматна стапка- ФИКСНА \(за цел период\): "
ALTA_FEES = r"Провизија за одобрување \(еднократна\): "
ALTA_PCT = r"[\d.]+%"
ALTA_MAX = r", ?макс износ од 150\.000 мкд"


def alta_promo(
    column: int, slug: str, product: str, term: str, term_unit: int, purpose: str
) -> PageSpec:
    """A column of the table „Промотивни услови“. The bank gives no last day for it."""
    return PageSpec(
        slug,
        product,
        ALTA + "kratkorocni-revolving-krediti-krk.nspx",
        rate=ALTA_RATES + rf"{ALTA_PCT} " * column + PCT,
        currency="MKD",
        term=r"Краен рок на достасување: " + term,
        term_unit=term_unit,
        fees=(
            FeeSpec(
                "Провизија за одобрување",
                ALTA_FEES + rf"{ALTA_PCT}{ALTA_MAX} " * column + PCT + ALTA_MAX,
            ),
        ),
        conditions="Промотивна понуда, без објавен краен датум; провизија најмногу 150.000 ден.; "
        "во денари, во денари со девизна клаузула или во девизи",
        facts=(
            r"Карактеристики Промотивни услови Предложени услови:",
            r"денари \(МКД\), девизи, денарски кредити со девизна клаузула",
        ),
        purpose=Purpose(WORKING_CAPITAL, purpose),
    )


ALTA_PAGES = (
    alta_promo(
        0,
        "promo-short-term",
        "Краткорочен кредит, овердрафт и револвинг (промотивна понуда)",
        r"(\d+) месеци \d+ години \d+ години",
        1,
        r"Намена: (Финансирање на обртни средства)",
    ),
    alta_promo(
        1,
        "promo-working-capital-3y",
        "Кредит за трајни обртни средства до 3 години (промотивна понуда)",
        r"\d+ месеци (\d+) години \d+ години",
        12,
        r"(Трајни обртни средства до 3 години)",
    ),
    alta_promo(
        2,
        "promo-working-capital-5y",
        "Кредит за трајни обртни средства до 5 години (промотивна понуда)",
        r"\d+ месеци \d+ години (\d+) години",
        12,
        r"(Трајни обртни средства до 5 години)",
    ),
    PageSpec(
        "working-capital-sme-rbsm",
        "Кредит за трајни обртни средства за МСП преку РБСМ",
        ALTA + "kredit-za-trajni-obrtni-sredstva-od-mbpr-msp.nspx",
        rate=rf"Каматна стапка: {PCT} годишна, фиксна",
        currency="MKD_EUR",
        term=r"Рок на враќање: до (\d+) години",
        term_unit=12,
        amount_min=rf"минимум {NUM} ЕУР максимум",
        amount_max=rf"минимум [\d.]+ ЕУР максимум {NUM} ЕУР",
        fees=(FeeSpec("Провизија", rf"Провизија: до {PCT} од одобрениот", up_to=True),),
        conditions="За мали и средни фирми со над 51% приватна сопственост; грејс-период до "
        "6 месеци; 2.000 ден. трошок за одобрено барање",
        facts=(
            r"над 51% приватна сопственост",
            r"грејс период до 6 месеци",
            r"2\.000 денари манипулативен трошок",
        ),
        purpose=Purpose(
            WORKING_CAPITAL,
            r"(Финансирање на трајни обртни средства за мали и средни претпријатија)",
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
        # ttk.com.mk answers a computer in North Macedonia, but not GitHub's servers.
        FirmPages("ttk", "ТТК банка", TTK_PAGES, runs_on="local"),
        FirmPages("ckb", "Централна кооперативна банка", CKB_PAGES),
        FirmPages("m-banka", "М банка", M_BANKA_PAGES),
        FirmPages("stopanska", "Стопанска банка", STOPANSKA_PAGES),
        FirmPages("halk", "Халкбанк", HALK_PAGES),
        FirmPages("komercijalna", "Комерцијална банка", KOMERCIJALNA_PAGES),
        FirmPages("nlb", "НЛБ банка", NLB_PAGES),
        FirmPages("prokredit", "ПроКредит банка", PROKREDIT_PAGES),
        FirmPages("alta", "АЛТА банка", ALTA_PAGES),
    ]
