"""Household loans, read from the banks' own product pages.

НБРМ's portal is the first source for households, but banks leave many of their loans out of it.
This module describes the loans that are only on the pages; ``loan_pages`` reads them. A loan that
the portal has too is not added here, and ``mkfin.twins`` refuses one that is read twice.

Rules that the descriptions keep to:

- One loan where the numbers are the same, or only the longest term differs: ``conditions`` names
  both cases. Loans apart for the salary in the bank, the insurance and the fixed period.
- A fee with a minimum is its percent; the minimum is in the fee's name.
- ``apr`` only where the page's example has the rate of this very loan.
- What the page does not say is left out.
"""

from __future__ import annotations

from mkfin.sources.loan_pages import (
    NUM,
    PCT,
    Apr,
    FeeSpec,
    Later,
    LoanPages,
    PageSpec,
)
from mkfin.sources.pages import articles

CONSUMER, HOUSING = "consumer", "housing"
#: Who the loan is for, and what secures it. ``secured`` means property, a vehicle or a deposit.
SALARY = {"salary_in_bank": True, "secured": False}
ANYONE = {"salary_in_bank": False, "secured": False}
SALARY_SECURED = {"salary_in_bank": True, "secured": True}
ANYONE_SECURED = {"salary_in_bank": False, "secured": True}
MKD_LIMIT = {"currency": "MKD", "amount_currency": "MKD"}

# --- Комерцијална банка ---

KB = "https://www.kb.mk/"


def kb(title: str, pattern: str) -> str:
    """``pattern`` inside one article of the page, by the article's (internal) title."""
    return rf"§ {title}: [^§]*?{pattern}"


KB_APR = rf"Годишна стапка на вкупни трошоци \(СВТ\) {PCT}"
KB_EXAMPLE = r"Износ на кредитот {} денари Рок на отплата {}"
KB_LATER = rf"фиксна за првите 3 години,? {PCT} годишна, променлива"
KB_CONSUMER_NOTE = (
    "За вработени со плата во банката и пензионери кои не се пензионирани поради старост; "
    "вработени на определено време: до 500.000 ден., со жирант"
)
KB_CONSUMER_FACTS = (
    r"кои својата плата ја примаат на сметка во Комерцијална банка",
    r"За кредит за вработени на определено време – до 500\.000 денари со 1 \(еден\)",
)


def kb_consumer(slug: str, article: str, conditions: str) -> PageSpec:
    return PageSpec(
        slug,
        "Потрошувачки кредит (ненаменски)",
        KB + "potrosuvacki-2600000.nspx",
        rate=kb(article, rf"Номинална каматна стапка {PCT} годишна, фиксна за првите 3 години"),
        later=Later(36, rate=kb(article, KB_LATER)),
        term=r"Рок на отплата до (\d+) месеци",
        amount_max=kb(article, rf"За кредит до {NUM} денари за вработени на неопределено време"),
        fees=(
            FeeSpec(
                "Одобрување и администрирање",
                fixed=kb(article, rf"администрирање на кредитот {NUM} денари"),
            ),
            FeeSpec("Обработка", fixed=kb(article, rf"обработка на кредитот {NUM} денари")),
        ),
        conditions=f"{conditions}; {KB_CONSUMER_NOTE}",
        facts=(
            *(kb(article, fact) for fact in KB_CONSUMER_FACTS),
            kb(article, KB_EXAMPLE.format(r"2\.600\.000", "95 месеци")),
        ),
        apr=Apr(kb(article, KB_APR), "2.600.000 ден. на 95 месеци"),
        read=articles,
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    )


def kb_pension(slug: str, article: str, intro: str, conditions: str) -> PageSpec:
    return PageSpec(
        slug,
        "Потрошувачки кредит за пензионери",
        KB + "potroshuvacki-kredit-za-penzioneri.nspx",
        rate=kb(article, rf"Номинална каматна стапка {PCT} годишна, променлива"),
        rate_type="variable",
        term=kb(article, r"Рок на отплата од (\d+) до (\d+) месеци"),
        amount_max=rf"{NUM} денари {intro}",
        fees=(
            FeeSpec(
                "Одобрување (најмалку 500 ден.)",
                kb(article, rf"Трошоци за кредитот {PCT} од износот на кредитот, минимум 500 ден"),
            ),
            FeeSpec("Обработка", fixed=kb(article, rf"{NUM} денари за аплицирање и обработка")),
        ),
        conditions=f"{conditions}; за пензија од најмалку 12.000 ден. во банката",
        facts=(r"пензија на платежна сметка во Комерцијална банка во износ од минимум 12\.000",),
        apr=Apr(kb(article, KB_APR)),
        read=articles,
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    )


def kb_mortgage(slug: str, article: str, formula: str, proof: str, conditions: str) -> PageSpec:
    return PageSpec(
        slug,
        "Хипотекарен потрошувачки кредит",
        KB + "hipotekaren-kredit.nspx",
        rate=kb(article, rf"Номинална каматна стапка {PCT} годишна, фиксна за првите 3 години"),
        later=Later(
            36,
            rate=kb(article, KB_LATER),
            least=kb(article, rf"{proof}, но не помалку од {PCT}"),
            formula=formula,
        ),
        currency="MKD",
        term=r"§ Povazni [^:]*: [^§]*?Рок на отплата до (\d+) години",
        term_unit=12,
        fees=(
            FeeSpec(
                "Одобрување и администрирање (од 1.000 до 150.000 ден.)",
                rf"{PCT} од износот на кредитот, минимум 1\.000 денари, максимум 150\.000 денари",
            ),
            FeeSpec("Обработка", fixed=rf"{NUM} денари, надомест за аплицирање и обработка"),
        ),
        conditions=f"{conditions}; за плата во јавната администрација или во фирма прифатлива за "
        "банката, или пензија, на сметка во банката; до 75% од проценетата вредност на "
        "недвижниот имот; проценка: 2.000–6.000 ден.",
        facts=(
            r"Вработени лица во јавната администрација или во фирми прифатливи за Банката",
            kb(article, r"може да биде максимум 75% од проценета вредност"),
            r"од 2\.000 до 6\.000 денари, трошок за проценка",
            kb(article, KB_EXAMPLE.format(r"3\.000\.000", "15 години")),
        ),
        apr=Apr(kb(article, KB_APR), "3.000.000 ден. на 15 години"),
        read=articles,
        segment=CONSUMER,
        extra=SALARY_SECURED,
    )


KB_GREEN_NOTE = (
    "GEFF програма, со поврат од 15% до 20% од кредитот; за вработени, и без плата во банката, и "
    "за пензионери со пензија во банката"
)
KB_GREEN_FACTS = (
    r"до 15% од помалиот износ",
    r"до 20% од пониската вредност",
    r"приматели и неприматели на плата во Комерцијална банка",
)
KB_BILL = "Кредит обезбеден со меница и менична изјава"
KB_GREEN_MORTGAGE = "Кредит обезбеден со хипотека на недвижен имот"
KB_GREEN = {
    "url": KB + "kredit-energetska-efikasnost.nspx",
    "rate_type": "variable",
    "currency": "MKD_EUR",
    "read": articles,
    "segment": CONSUMER,
}

KOMERCIJALNA_PAGES = (
    kb_consumer("no-insurance", "Potrosuvacki denarski bez osiguruvanje", "Без осигурување"),
    kb_consumer(
        "insurance",
        "Potrosuvacki denarski so zivotno osiguruvanje",
        "Со животно осигурување или осигурување при неможност за отплата",
    ),
    PageSpec(
        "online",
        "Онлајн потрошувачки кредит (ненаменски)",
        KB + "online-kredit.nspx",
        rate=rf"Номинална каматна стапка {PCT} годишна, фиксна за првите 3 години",
        later=Later(36, rate=KB_LATER),
        term=r"Рок на отплата до (\d+) месеци",
        amount_min=rf"за вработени на неопределно време: од {NUM},00 денари",
        amount_max=rf"за вработени на неопределно време: од [\d.]+,00 денари до {NUM},00 денари",
        no_fees=r"БЕЗ ТРОШОЦИ ЗА ОДОБРУВАЊЕ И ОБРАБОТКА НА КРЕДИТ",
        conditions="Преку апликацијата мБанка и со OneID; за вработени со најмалку 6 плати на "
        "сметка во банката, и за пензионери кои не се пензионирани поради старост; вработени на "
        "определено време: до 500.000 ден.; за примања над 14.500 ден.; без жиранти и меница",
        facts=(
            r"електронскa идентификација преку OneID",
            r"мобилната апликација мБанка",
            r"најмалку 6 приливи по основ плата на платежна сметка во Банката",
            r"за вработени на определно време: од 10\.000,00 денари до 500\.000,00 денари",
            r"месечни примања во износ повисок од 14\.500 денари",
            r"БЕЗ ЖИРАНТИ И МЕНИЦА",
            KB_EXAMPLE.format(r"2\.600\.000", "95 месеци"),
        ),
        apr=Apr(KB_APR, "2.600.000 ден. на 95 месеци"),
        read=articles,
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    ),
    kb_pension(
        "pensioners-no-insurance",
        r"Потрошувачки за пензионери до 100\.000 денари без вклучено осигурување",
        "без вклучено осигурување и без жиранти",
        "Без осигурување",
    ),
    kb_pension(
        "pensioners-life",
        r"Потрошувачки кредит за пензионери до 300\.000 денари со вклучено животно осигурување",
        "со вклучено животно осигурување",
        "Со животно осигурување",
    ),
    kb_mortgage(
        "mortgage-no-insurance",
        "Hipotekaren kredit bez osiguruvanje",
        "1-месечен ЕУРИБОР + 3 п.п.",
        r"[EЕ]дномесечен ЕУРИБОР \+ 3 %",
        "Без животно осигурување",
    ),
    kb_mortgage(
        "mortgage-life",
        "hipotekaren kredit so osiguruvanje",
        "1-месечен ЕУРИБОР + 2,8 п.п.",
        r"[EЕ]дномесечен ЕУРИБОР \+ 2,8 пп",
        "Со животно осигурување",
    ),
    PageSpec(
        "green",
        "Зелен кредит за енергетска ефикасност, со меница (наменски)",
        rate=kb(KB_BILL, rf"Номинална каматна стапка {PCT} променлива"),
        term=kb(KB_BILL, r"Рок на отплата од (\d+) месеци до (\d+) месеци"),
        amount_min=kb(KB_BILL, rf"Износ на кредитот од {NUM} евра"),
        amount_max=kb(KB_BILL, rf"Износ на кредитот од \d+ евра до {NUM} евра"),
        fees=(
            FeeSpec(
                "Одобрување (најмалку 1.000 ден.)",
                kb(KB_BILL, rf"{PCT} од износот на кредитот, минимум 1\.000 денари"),
            ),
            FeeSpec("Обработка", fixed=kb(KB_BILL, rf"{NUM} денари за аплицирање и обработка")),
        ),
        conditions=f"6-месечен ЕУРИБОР + 3,892 п.п.; {KB_GREEN_NOTE}",
        facts=(
            *KB_GREEN_FACTS,
            kb(KB_BILL, r"Шестмесечен ЕУРИБОР \+ 3,892 %"),
            kb(
                "Пример за кредитот со меница и менична изјава",
                KB_EXAMPLE.format(r"1\.537\.500", "95 месеци") + r"[^§]*?Каматна стапка 3,892 %",
            ),
        ),
        apr=Apr(
            kb(
                "Пример за кредитот со меница и менична изјава",
                rf"номиналната каматна стапка\. {PCT}",
            ),
            "1.537.500 ден. на 95 месеци",
        ),
        extra=ANYONE,
        **KB_GREEN,
    ),
    PageSpec(
        "green-mortgage",
        "Зелен кредит за енергетска ефикасност, со хипотека (наменски)",
        rate=kb(KB_GREEN_MORTGAGE, rf"Номинална каматна стапка {PCT} променлива"),
        # The slogan above says 20 years: the shorter of the two is used.
        term=kb(KB_GREEN_MORTGAGE, r"Рок на отплата до (\d+) години"),
        term_unit=12,
        amount_max=kb(KB_GREEN_MORTGAGE, rf"Износ на кредитот до {NUM} евра"),
        fees=(
            FeeSpec(
                "Одобрување (најмалку 4.000 ден.)",
                kb(KB_GREEN_MORTGAGE, rf"{PCT} од износот на кредитот, минимум 4\.000 денари"),
            ),
            FeeSpec(
                "Обработка", fixed=kb(KB_GREEN_MORTGAGE, rf"{NUM} денари за аплицирање и обработка")
            ),
        ),
        conditions=f"6-месечен ЕУРИБОР + 3,392 п.п.; {KB_GREEN_NOTE}",
        facts=(
            *KB_GREEN_FACTS,
            kb(KB_GREEN_MORTGAGE, r"Шестмесечен ЕУРИБОР \+ 3,392 %"),
            kb(
                "Пример за кредитот со хипотека на недвижен имот",
                KB_EXAMPLE.format(r"3\.075\.000", "180 месеци") + r"[^§]*?Каматна стапка 3,392 %",
            ),
        ),
        apr=Apr(  # 6,83% beside the rate has no amount and no term
            kb(
                "Пример за кредитот со хипотека на недвижен имот",
                rf"номиналната каматна стапка\. {PCT}",
            ),
            "3.075.000 ден. на 180 месеци",
        ),
        extra=ANYONE_SECURED,
        **KB_GREEN,
    ),
)


def household_sources() -> list[LoanPages]:
    return [
        LoanPages.households("komercijalna", "Комерцијална банка", KOMERCIJALNA_PAGES),
    ]
