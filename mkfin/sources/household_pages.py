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

import re
from urllib.parse import quote

from mkfin.sources.loan_pages import (
    NUM,
    PCT,
    Apr,
    FeeSpec,
    Later,
    LoanPages,
    PageSpec,
)
from mkfin.sources.pages import Reader, articles, linked_table, plain, scripted

CONSUMER, HOUSING = "consumer", "housing"
#: Who the loan is for, and what secures it. ``secured`` means property, a vehicle or a deposit.
SALARY = {"salary_in_bank": True, "secured": False}
ANYONE = {"salary_in_bank": False, "secured": False}
SALARY_SECURED = {"salary_in_bank": True, "secured": True}
ANYONE_SECURED = {"salary_in_bank": False, "secured": True}
#: A rate that stands in the way, without its value.
PCT_ANY = r"\d{1,2}(?:[.,]\d{1,3})?\s*%"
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


# --- НЛБ Банка ---

NLB = "https://www.nlb.mk/fizicki-lica/krediti/"
NLB_CONSUMER = NLB + "potrosuvacki-krediti/"
NLB_CAR = "Автомобилски кредит (наменски)"
NLB_LIFE = "Со животно осигурување („Сигурност плус“)"
NLB_ACCIDENT = "Со осигурување од незгода (1.000 ден. годишно)"
NLB_ACCIDENT_FACT = r"Годишен трошок за полиса од незгода: 1\.000 МКД"
#: The two terms of most of the loans: how long, and what the page calls them.
NLB_TERMS = {
    95: r"до (95) месеци",
    120: r"од (9[56]) до (120) месеци",
}


def nlb_example(section: str, months: int, amount: str = r"2\.500\.000") -> tuple[str, str]:
    """The СВТ and the rate in the example of one loan, for one term."""
    example = (
        rf"{section}:? (?:(?!кредит \d|цели: \d|осигурување \d|незгода \d).)*?"
        rf"{{}} СВТ за износ на кредит од {amount} МКД, каматна стапка {{}}"
        rf"(?:(?!СВТ).)*?рок на отплата {months} месеци"
    )
    any_rate = r"[\d,.]+\s*%"
    return example.format(PCT, any_rate), example.format(any_rate, PCT)


def nlb_consumer(
    slug: str,
    product: str,
    page: str,
    rate: str,
    months: int,
    conditions: str,
    *,
    facts: tuple[str, ...],
    apr: str | None = None,
    limit: str = "2.500.000",
    example: str = "2.500.000",
    later: Later | None = None,
    term: str | None = None,
) -> PageSpec:
    """One of НЛБ's consumer loans with the same two fees; ``apr`` is the title of its example."""
    value = nlb_example(apr, months, example.replace(".", r"\.")) if apr else None
    return PageSpec(
        slug,
        product,
        page,
        rate=rate,
        later=later,
        term=term or NLB_TERMS[months],
        amount_max=rf"До ({limit.replace('.', chr(92) + '.')}) МКД",
        fees=(
            FeeSpec("Манипулативен трошок", fixed=rf"Манипулативен трошок {NUM} МКД"),
            FeeSpec("Апликација", fixed=rf"Трошок за апликација: {NUM} (?:МКД|мкд)"),
        ),
        conditions=conditions,
        facts=facts,
        apr=Apr(value[0], f"{example} ден. на {months} месеци", rate=value[1]) if value else None,
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    )


def nlb_fixed(loan: str, months: int) -> str:
    """The rate beside „за рок до 95 месеци“ or „за рок од 96 до 120 месеци“ of one loan.

    The name must stand right before the rate: the page also has it in its menu.
    """
    if months == 95:
        return rf"{loan} Фиксна каматна стапка од {PCT} за рок до 95 месеци"
    return (
        rf"{loan} (?:Промотивна )?Фиксна каматна стапка од [\d,]+ ?% за рок до 95 месеци "
        rf"Фиксна каматна стапка од {PCT} за рок од 9[56] до 120 месеци"
    )


NLB_VIOLET = NLB_CONSUMER + "nlb-violetovi-krediti"
NLB_VIOLET_WHO = "за вработени со плата во банката"
NLB_VIOLET_FACTS = (r"Виолетов Плус кредит Услов/ Обезбедување: Приматели на плата во НЛБ Банка",)
NLB_SILVER = NLB_CONSUMER + "srebreni-krediti"
NLB_SILVER_WHO = "за пензионери со пензија во банката, до навршени 75 години"
NLB_SILVER_FACTS = (
    r"За приматели на пензија во НЛБ Банка",
    r"Максимална возраст при аплицирање/достасување на кредитот: До навршување на 75 години",
)
NLB_REFINANCE = NLB_CONSUMER + "potrosuvacki-kredit-za-refinansiranje"
NLB_REFINANCE_NAME = "Потрошувачки кредит за рефинансирање и други цели (ненаменски)"
NLB_REFINANCE_WHO = (
    "за вработени со плата во банката; без манипулативен трошок за рефинансирање на кредит од "
    "друга банка"
)
NLB_REFINANCE_FACTS = (
    r"Приматели на плата во НЛБ Банка",
    r"Манипулативен трошок 2\.000 МКД еднократно, без трошок за рефинансирање во други банки",
)
NLB_GREEN = NLB + "zeleni-krediti/zeleni-potrosuvacki-kredit"
NLB_GREEN_WHO = (
    "за еколошки решенија за домот; за клиенти со плата или пензија во банката, или со Лично "
    "банкарство"
)
NLB_GREEN_FACTS = (
    r"Инвестирајте во одржливи еколошки решенија за Вашиот дом",
    r"Клиенти кои својата плата/пензија ја примаат на сметка во Банката и/или корисници на Лично",
)


def nlb_refinance(slug: str, months: int, loan: str, apr: str | None, conditions: str) -> PageSpec:
    term = "до 95" if months == 95 else "од 96 до 120"
    margin = "4,5" if months == 95 else "5"
    section = rf"{loan} за рефинансирање и останати потрошувачки цели"
    after = (
        rf"{section}: (?:(?!Потрошувачки кредит).)*?варијабилна за остатокот од периодот на "
        rf"отплата: {PCT} \({margin} пп \+ НРКС\), рок на отплата {months} месеци"
    )
    return nlb_consumer(
        slug,
        NLB_REFINANCE_NAME,
        NLB_REFINANCE,
        rf"{section} (?:(?!Задолжителна).)*?Фиксна каматна стапка од {PCT} за првите две години "
        rf"за рок на отплата {term} месеци",
        months,
        f"{conditions}; {NLB_REFINANCE_WHO}",
        facts=NLB_REFINANCE_FACTS + ((NLB_ACCIDENT_FACT,) if "незгода" in conditions else ()),
        apr=apr,
        later=Later(24, rate=after, formula=f"НРКС + {margin} п.п."),
    )


def nlb_car(slug: str, rate: str, who: str, fee: str, conditions: str, **more) -> PageSpec:
    return PageSpec(
        slug,
        NLB_CAR,
        NLB + "avtomobilski-krediti",
        rate=rf"Варијабилна каматна стапка {PCT} \({rate}\) за {who}",
        rate_type="variable",
        term=r"Рок на отплата До (\d+) месеци",
        amount_max=rf"со залог на возилото кое се купува до {NUM} МКД",
        fees=(
            FeeSpec("Манипулативен трошок", fixed=rf"Манипулативен трошок: {NUM} МКД еднократна"),
            FeeSpec("Апликација", fixed=fee),
        ),
        conditions=f"{conditions}; за нови патнички возила; со залог "
        "на возилото, а без залог до 1.500.000 ден.; без сопствено учество; полиса од незгода: "
        "1.600 ден. годишно",
        segment=CONSUMER,
        **MKD_LIMIT,
        **more,
    )


NLB_CAR_FACTS = (
    r"Намена Нови патнички возила",
    r"Максимален износ без залог на возилото кое се купува До 1\.500\.000 МКД",
    r"Без сопствено учество",
    r"Трошок за полиса од незгода \(годишен трошок\): 1\.600 МКД",
)

NLB_PAGES = (
    *(
        nlb_consumer(
            f"violet-{kind}-{months}",
            f"Потрошувачки кредит „{title}“ (ненаменски)",
            NLB_VIOLET,
            # The rates in the list above are written with stray spaces („6, 19%“).
            nlb_example(f"{title} кредит", months)[1],
            months,
            f"{insurance}; {NLB_VIOLET_WHO}",
            facts=(*NLB_VIOLET_FACTS, *facts),
            apr=f"{title} кредит",
        )
        for kind, title, insurance, facts in (
            (
                "life",
                "Виолетов Плус",
                f"{NLB_LIFE} или осигурување од неможност за плаќање",
                (
                    r"стапка од 6, ?19% за рок до 95 месеци",
                    r"стапка од 7,3% за рок од 96 до 120 месеци",
                    r"или CPI осигурување од неможност за плаќање",
                ),
            ),
            (
                "accident",
                "Виолетов",
                NLB_ACCIDENT,
                (
                    r"стапка од 6,39 ?% за рок до 95 месеци",
                    r"стапка од 7,5% за рок од 96 до 120 месеци",
                    NLB_ACCIDENT_FACT,
                ),
            ),
        )
        for months in (95, 120)
    ),
    *(
        nlb_consumer(
            f"pensioners-{kind}-{months}",
            "Потрошувачки кредит за пензионери",
            NLB_SILVER,
            rate,
            months,
            f"{insurance}; {NLB_SILVER_WHO}",
            facts=(*NLB_SILVER_FACTS, *facts),
            apr=apr,
        )
        for kind, months, insurance, rate, apr, facts in (
            (
                "life",
                95,
                f"{NLB_LIFE}; промотивна каматна стапка, без краен датум на страницата",
                rf"Сребрен Плус кредит Промотивна фиксна каматна стапка од {PCT} за рок до 95",
                None,  # the example for 5,99% repeats the СВТ and the instalment of 6,19%
                (),
            ),
            (
                "life",
                120,
                NLB_LIFE,
                nlb_fixed("Сребрен Плус кредит", 120),
                "Сребрен Плус кредит",
                (),
            ),
            (
                "accident",
                95,
                NLB_ACCIDENT,
                nlb_fixed("Сребрен кредит", 95),
                "Сребрен кредит",
                (NLB_ACCIDENT_FACT,),
            ),
            (
                "accident",
                120,
                NLB_ACCIDENT,
                nlb_fixed("Сребрен кредит", 120),
                "Сребрен кредит",
                (NLB_ACCIDENT_FACT,),
            ),
        )
    ),
    PageSpec(
        "mklik",
        "Онлајн потрошувачки кредит „мКлик“ (ненаменски)",
        NLB_CONSUMER + "nlb-mklik-kredit",
        rate=rf"Фиксна каматна стапка {PCT} за целиот период на отплата",
        term=r"Рок на отплата До (\d+) месеци",
        amount_max=rf"Максимален износ на кредитот До {NUM} МКД",
        fees=(FeeSpec("Манипулативен трошок", fixed=rf"манипулативен трошок {NUM} МКД"),),
        conditions="Преку апликацијата НЛБ мКлик; за клиенти со плата или пензија во банката "
        "најмалку 6 месеци; без обезбедување и без полиса од незгода; без трошок за апликација",
        facts=(
            r"Онлајн кредит преку мобилната апликација мКлик",
            r"Примател на плата/пензија во НЛБ Банка најмалку 6 месеци",
            r"Без обезбедување за кредитот",
            r"Без трошоци за апликација и предвремена отплата и без полиса од незгода",
        ),
        # No СВТ: the page gives 5,80%, which is below the rate.
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    ),
    PageSpec(
        "training",
        "Потрошувачки кредит за стручно усовршување (наменски)",
        NLB_CONSUMER + "instant-kredit",
        rate=rf"Internship програми“ (?:(?!Трошоци).)*?{PCT} фиксна каматна стапка за целиот",
        term=r"Internship програми“ (?:(?!Трошоци).)*?Рок на отплата ?[-–]? ?(\d+) месеци",
        amount_max=rf"До {NUM} МКД Инстант кредит „Internship програми“",
        fees=(
            FeeSpec(
                "Манипулативен трошок",
                rf"Internship програми“ .*?манипулативен трошок од {PCT} од износот",
            ),
            FeeSpec(
                "Апликација",
                fixed=rf"Internship програми“ .*?Трошоци за кредитот {NUM} МКД за апликација",
            ),
        ),
        conditions="За програми за дообразување и стручно усовршување (Internship); без камата "
        "во грејс-периодот од 12 месеци; со животно осигурување",
        facts=(
            r"Internship програми“ Намена Финансирање на програми за дообразување и стручно",
            r"Internship програми“ .*?Со бескаматен грејс период од 12 месеци",
            r"Internship програми“ .*?Полиса за животно осигурување",
        ),
        segment=CONSUMER,
        **MKD_LIMIT,
    ),
    nlb_refinance(
        "refinance-life-95",
        95,
        "Потрошувачки ПЛУС кредит",
        "Потрошувачки ПЛУС кредит за рефинансирање и останати потрошувачки цели",
        NLB_LIFE,
    ),
    nlb_refinance(
        "refinance-life-120",
        120,
        "Потрошувачки ПЛУС кредит",
        "Потрошувачки ПЛУС кредит за рефинансирање и останати потрошувачки цели",
        NLB_LIFE,
    ),
    # No СВТ for 95 months: the page gives 5,75%, as much as the first rate alone.
    nlb_refinance("refinance-accident-95", 95, "Потрошувачки кредит", None, NLB_ACCIDENT),
    nlb_refinance(
        "refinance-accident-120",
        120,
        "Потрошувачки кредит",
        "Потрошувачки кредит за рефинансирање и останати потрошувачки цели",
        NLB_ACCIDENT,
    ),
    *(
        nlb_consumer(
            f"green-{kind}-{months}",
            "Зелен потрошувачки кредит (наменски)",
            NLB_GREEN,
            rate,
            months,
            f"{insurance}; {NLB_GREEN_WHO}",
            facts=(*NLB_GREEN_FACTS, *facts),
            apr=f"Зелен потрошувачки кредит со {title}",
            limit="2.000.000",
            example="1.500.000",
        )
        for kind, months, insurance, title, rate, facts in (
            (
                "life",
                95,
                NLB_LIFE,
                "животно осигурување",
                # The list above writes „4 7 %“, without the comma.
                nlb_example("Зелен потрошувачки кредит со животно осигурување", 95, r"1\.500\.000")[
                    1
                ],
                (r"Фиксна каматна стапка од 4[ ,.]?7 ?% за рок до 95 месеци",),
            ),
            (
                "accident",
                95,
                NLB_ACCIDENT,
                "осигурување од незгода",
                nlb_fixed("Зелен потрошувачки кредит со осигурување од незгода", 95),
                (NLB_ACCIDENT_FACT,),
            ),
            (
                "accident",
                120,
                NLB_ACCIDENT,
                "осигурување од незгода",
                nlb_fixed("Зелен потрошувачки кредит со осигурување од незгода", 120),
                (NLB_ACCIDENT_FACT,),
            ),
        )
    ),
    nlb_car(
        "car",
        r"НРКС \+ 4 п\.п",
        "приматели на плата/пензија/корисници на Лично банкарство",
        rf"{NUM} МКД \(за приматели на плата\)",
        "НРКС + 4 п.п.; за клиенти со плата или пензија во банката, или со Лично банкарство; "
        "исто и за електрични и хибридни возила",
        facts=(
            *NLB_CAR_FACTS,
            # The green car loan has a page of its own: one loan as long as the rate is the same.
            r"каматна стапка ([\d,]+)% \(НРКС \+ 4 п\.п\).*Електрични и хибридни патнички возила"
            r".*каматна стапка \1% \(НРКС \+ 4 п\.п\)",
        ),
        also=((NLB + "zeleni-krediti/zelen-avtomobilski-kredit", plain),),
        apr=Apr(
            rf"автомобилски кредит со полиса од незгода : {PCT} СВТ за износ на кредит од "
            r"3\.000\.000 МКД, варијабилна каматна стапка [\d,.]+%, рок на отплата 95 месеци",
            "3.000.000 ден. на 95 месеци",
            rate=rf"СВТ за износ на кредит од 3\.000\.000 МКД, варијабилна каматна стапка {PCT}",
        ),
        extra=SALARY_SECURED,
    ),
    nlb_car(
        "car-other-clients",
        r"НРКС \+ 5 п\.п",
        "вработени и пензионери",
        rf"{NUM} МКД \(за неприматели на плата\)",
        "НРКС + 5 п.п.; за вработени и пензионери без плата или пензија во банката",
        facts=NLB_CAR_FACTS,
        extra=ANYONE_SECURED,
    ),
)


# --- Халкбанк ---

HALK = "https://halkbank.mk/mk-MK/krediti/"
HALK_WHO = "за вработени со плата во банката или кои ќе ја префрлат платата"
HALK_WHO_FACT = (
    r"(?:примател на плата во Халкбанк АД Скопје или ќе ја префрлаш платата"
    r"|приматели на плата во Халкбанк АД Скопје или лица кои ќе ја префрлат платата)"
)
HALK_FEES = (
    FeeSpec(
        "Проверка во Кредитно биро", fixed=rf"Трошоци за кредитот {NUM}(?:,00)? мкд (?:- )?проверка"
    ),
    FeeSpec("Апликација", fixed=rf"барања\) {NUM}(?:,00)? мкд (?:- )?апликација за кредит"),
)
HALK_LEGAL = "референтна стапка за законската камата + 3,5 п.п."
HALK_EURIBOR = "6-месечен ЕУРИБОР + 3 п.п."
HALK_TERM = r"Максимален рок:? до (\d+) месеци"


def halk_housing(
    slug: str,
    page: str,
    years: int,
    conditions: str,
    *,
    product: str = "Станбен кредит",
    processing: bool = False,
    accident: str | None = None,
    example: bool = False,
    facts: tuple[str, ...] = (),
) -> PageSpec:
    """The same later rate on all four pages; ``years`` picks one of the two fixed periods."""
    fees = HALK_FEES
    if processing:
        fee = rf"Провизија за обработка на кредитот: {NUM} мкд еднократно"
        fees = (FeeSpec("Обработка", fixed=fee), *HALK_FEES)
    if accident:
        facts = (*facts, accident)
    return PageSpec(
        slug,
        product,
        f"{HALK}stanbeni-krediti/{page}",
        # The first one: a line further down has a lower rate for listed employers.
        rate=rf"Каматна стапка:? (?:(?!За остат|За останат).)*?{PCT} фиксна каматна стапка за "
        rf"првите {years} години",
        later=Later(
            12 * years,
            rate=rf"За оста(?:токот|натиот) (?:од периодот|период) [^()]*\({PCT}\), не пониско",
            least=rf"\), не пониско од {PCT} Доколку",
            formula=HALK_EURIBOR,
        ),
        currency="MKD_EUR",
        term=HALK_TERM,
        amount_max=rf"Износ:? до {NUM} ЕУР",
        fees=fees,
        conditions=f"{conditions}; {HALK_WHO}",
        facts=(
            HALK_WHO_FACT,
            r"3 процентни поени \+ променлива стапка на 6 месечен Еурибор",
            *facts,
        ),
        apr=Apr(
            rf"{PCT} СВТ за износ на кредит од 75\.000 еур, каматна стапка [\d,]+% фиксна за "
            rf"првите {years} години",
            "75.000 евра на 300 месеци",
            rate=rf"СВТ за износ на кредит од 75\.000 еур, каматна стапка {PCT} фиксна за првите "
            rf"{years} години ?, [\d,]+% варијабилна за остаток од период, рок на отплата 300",
        )
        if example
        else None,
        segment=HOUSING,
        extra=SALARY_SECURED,
    )


HALK_ACCIDENT_3000 = r"Скопје, 3\.000 мкд годишно за период еднаков на рокот на отплата"
HALK_FIRST_HOME = "Станбен кредит за прв дом"
HALK_FIRST_HOME_FACTS = (
    r"Станбен кредит за прво купување/изградба стан/куќа",
    r"Учество: минимум 10% учество",
)

HALK_PAGES = (
    PageSpec(
        "accident",
        "Потрошувачки кредит (ненаменски)",
        HALK + "potrosuvacki-krediti/so-polisa-od-nezgoda",
        rate=rf"Каматна стапка {PCT} фиксна каматна стапка за првите 2 години",
        later=Later(
            24,
            rate=rf"за остаток од период [^()]*\({PCT} номинална",
            least=rf"номинална каматна стапка\), не пониско од {PCT}",
            formula=HALK_LEGAL,
        ),
        term=HALK_TERM,
        amount_max=rf"Износ до {NUM} МКД",
        fees=HALK_FEES,
        conditions=f"Со полиса од незгода (2.000 ден. годишно); {HALK_WHO}",
        facts=(
            HALK_WHO_FACT,
            r"за остаток од период 3,5 пп \+ референтна стапка",
            r"Задолжителна полиса од незгода од [^.]*?2000 мкд годишно",
        ),
        apr=Apr(
            rf"{PCT} СВТ за износ на кредит од 300\.000 МКД, [\d,]+% фиксна",
            "300.000 ден. на 120 месеци",
            rate=rf"СВТ за износ на кредит од 300\.000 МКД, {PCT} фиксна каматна стапка за првите "
            r"две години, за останатиот период [^*]*?рок на отплата 120 месеци",
        ),
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    ),
    PageSpec(
        "eco",
        "Еко кредит (наменски)",
        HALK + "potrosuvacki-krediti/eko-kredit",
        rate=rf"Каматна стапка: {PCT} фиксна за првите 2 години",
        later=Later(
            24,
            rate=rf"за остатокот од периодот [^()]*\({PCT} номинална",
            least=rf"номинална годишна\), не пониско од {PCT}",
            formula=HALK_LEGAL,
        ),
        term=HALK_TERM,
        amount_max=rf"Износ: до {NUM},00 МКД",
        fees=(
            FeeSpec("Обработка", rf"Провизија за обработка на кредитот: {PCT} од износот"),
            *HALK_FEES,
        ),
        conditions=f"Со полиса од незгода (2.000 ден.); {HALK_WHO}",
        facts=(
            HALK_WHO_FACT,
            r"за остатокот од периодот 3,5 процентни поени \+ референтна стапка",
            r"2\.000,00 МКД полиса од незгода",
        ),
        apr=Apr(
            rf"{PCT} СВТ за износ на кредит од 300\.000 МКД, каматна стапка фиксна",
            "300.000 ден. на 95 месеци",
            rate=rf"СВТ за износ на кредит од 300\.000 МКД, каматна стапка фиксна од {PCT} за "
            r"првите 2 години, [^*]*?рок на отплата 95 месеци",
        ),
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    ),
    PageSpec(
        "car",
        "Автомобилски кредит (наменски)",
        HALK + "potrosuvacki-krediti/avtomobilski-krediti",
        rate=rf"отплата за останати автомобили од {PCT}",
        currency="MKD_EUR",
        # The page also says 120 months; the example and the card of the loan say 95.
        term=r"до 75\.000 ЕУР до (\d+) месеци",
        amount_max=rf"Износ: до {NUM} ЕУР",
        fees=(
            FeeSpec(
                "Проверка во Кредитно биро",
                fixed=rf"Проверка во Македонско Кредитно Биро {NUM} мкд",
            ),
            FeeSpec("Апликација", fixed=rf"Апликација {NUM} мкд"),
        ),
        conditions="За автомобили што не се електрични или хибридни; за вработени со плата во "
        "банката; сопствено учество од 20% ако возилото чини над 12.000 евра; со залог на "
        "возилото и каско осигурување; без жиранти",
        facts=(
            r"20% за вредност на возилото над 12\.000 ЕУР",
            r"Залог на возилото, каско осигурување",
            r"За приматели на плата во Халкбанк",
            r"автомобилски кредити без жиранти",
        ),
        apr=Apr(
            rf"{PCT} СВТ за износ на кредитот од 15\.000 ЕУР",
            "15.000 евра на 95 месеци",
            rate=rf"СВТ за износ на кредитот од 15\.000 ЕУР, каматна стапка {PCT} фиксна каматна "
            r"стапка за цел период на отплата, рок на отплата 95 месеци",
        ),
        segment=CONSUMER,
        extra=SALARY_SECURED,
    ),
    *(
        halk_housing(
            f"comfort-{years}",
            "comfort-kredit",
            years,
            "Со полиса од незгода (3.000 ден. годишно)",
            processing=True,
            accident=HALK_ACCIDENT_3000,
            example=years == 10,
        )
        for years in (5, 10)
    ),
    *(
        halk_housing(
            f"life-{years}",
            "so-zivotno-osiguruvanje",
            years,
            "Со животно осигурување",
            facts=(r"Трошок за полиса за животно осигурување",),
            example=years == 10,
        )
        for years in (5, 10)
    ),
    halk_housing(
        "first-home-accident",
        "stanben-kredit-za-prvo-kupuvanje-izgradba-stan-kukja-so-polisa-od-nezgoda",
        10,
        "За прво купување или изградба на стан или куќа; со полиса од незгода; сопствено учество "
        "од 10%",
        product=HALK_FIRST_HOME,
        processing=True,
        accident=r"Задолжителна полиса од незгода",
        facts=HALK_FIRST_HOME_FACTS,
    ),
    halk_housing(
        "first-home-life",
        "stanbeniot-kredit-za-prvo-kupuvanje-izgradba-stan-kukja",
        10,
        "За прво купување или изградба на стан или куќа; со животно осигурување; сопствено "
        "учество од 10%",
        product=HALK_FIRST_HOME,
        facts=(*HALK_FIRST_HOME_FACTS, r"Провизија за обработка на кредитот 0% од износот"),
    ),
)


# --- Централна кооперативна банка ---
#
# Only the regular rates: the promotional ones on the same pages are for one month at a time.
# The administrative fee grows with the client's debt, from nothing to the amount in
# ``conditions``, so it is not among the fees.

CKB = "https://www.ccbank.mk/"
CKB_MARGIN = r"\(референтна каматна стапка од [\d,]+% \+ {}% фиксен дел ?\)"
CKB_EURIBOR = r"\(шестмесечен ЕУРИБОР од [\d,]+% \+ {}% фиксен дел\)"
#: The fee that grows with the client's debt; its last step differs from loan to loan.
CKB_STEPS = {
    "900.000 ден.": ("7.200 ден.", r"7\.200 МКД 900\.000 МКД"),
    "1.000.000 ден.": ("9.600 ден.", r"9\.600 МКД 1\.200\.000 МКД"),
    "2.500.000 ден.": ("20.000 ден.", r"20\.000 МКД 2\.500\.000 МКД"),
    "5.550.000 ден.": ("44.800 ден.", r"44\.800 МКД 5\.600\.000 МКД"),
    "над 8.500.000 ден.": ("85.000 ден.", r"85\.000 МКД над 8\.500\.000 МКД"),
}


def ckb(
    slug: str,
    product: str,
    page: str,
    *,
    step: str,
    conditions: str,
    facts: tuple[str, ...],
    fees: tuple[FeeSpec, ...] | None = None,
    **more,
) -> PageSpec:
    amount, fact = CKB_STEPS[step]
    document = FeeSpec("Документација", fixed=rf"{NUM} мкд (?:- )?надомест за документација")
    limit = step if step.startswith("над") else f"за {step}"
    return PageSpec(
        slug,
        product,
        CKB + quote(page),
        fees=(document, *(fees or ())),
        conditions=f"{conditions}; административен надомест според изложеноста: 0 до 400.000 ден., "
        f"{amount} {limit}",
        facts=(r"0,00 МКД 400\.000 МКД", fact, *facts),
        **more,
    )


CKB_PACKAGE = {
    "product": "Потрошувачки кредит „Доверба“ (ненаменски)",
    "page": 'кредитен_пакет_"доверба".aspx',
    "step": "2.500.000 ден.",
    "term": r"Максимален рок до (\d+) месеци",
    "amount_max": rf"Износ на кредитот - Максимален износ до {NUM} МКД",
    "segment": CONSUMER,
    **MKD_LIMIT,
}
CKB_PACKAGE_WHO = (
    "за државни службеници, вработени во образованието, полицијата, армијата и судството, и во "
    "фирми одобрени од банката"
)
CKB_PACKAGE_FACTS = (
    r"наменет за вработени во бонитетни фирми одобрени од страна на Банката, државни службеници "
    r"согласно со Законот за државни службеници, вработените во образованието, полицијата "
    r"\(вклучително и финансиската полиција\), армијата, судството",
)
CKB_STANDARD = {
    "product": "Потрошувачки кредит (ненаменски)",
    "page": "стандарден_потрошувачки_кредит.aspx",
    "step": "1.000.000 ден.",
    "term": r"Рок на кредитот - До (\d+) месеци",
    "amount_max": rf"Максимален износ на кредит до {NUM} МКД, но не повеќе од 40 нето",
    "segment": CONSUMER,
    **MKD_LIMIT,
}
CKB_STANDARD_WHO = "за вработени во приватни фирми"
CKB_STANDARD_FACTS = (r"Овој кредит е наменет за лица вработени во приватни фирми",)
CKB_TWO_PRODUCTS = "со најмалку 2 дополнителни кредитни производи од банката"
CKB_PROPERTY_FEES = (
    FeeSpec("Правно мислење", fixed=rf"{NUM} МКД надомест за изработка на правно мислење"),
)
CKB_HOUSING = {
    "product": "Станбен кредит",
    "page": "станбен_кредит_со_валутна_клаузула_во_еур_.aspx",
    "step": "над 8.500.000 ден.",
    "fees": CKB_PROPERTY_FEES,
    "currency": "MKD_EUR",
    "term": r"Рок на кредитот - До (\d+) месеци",
    "amount_max": rf"Износ на кредитот - До {NUM} ЕУР",
    "segment": HOUSING,
}
CKB_HOUSING_SALARY = (
    "За вработени со плата во банката и со дозволено пречекорување или кредитна картичка; за "
    "станови впишани во имотен лист"
)
CKB_HOUSING_SALARY_FACTS = (
    r"платата ја примаат на сметка во Банката и на кои во рок од 30 дена ќе им бидат одобрени "
    r"дозволено пречекорување или кредитна картичка",
    r"За кредитобаратели кои купуваат станови впишани во имотен лист: [\d,]+% фиксна",
)
CKB_MORTGAGE = {
    "product": "Хипотекарен потрошувачки кредит",
    "page": "хипотекарен_кредит_со_валутна_клаузула_во_еур_.aspx",
    "step": "над 8.500.000 ден.",
    "fees": CKB_PROPERTY_FEES,
    "currency": "MKD_EUR",
    "amount_currency": "MKD",
    "term": r"Рок на кредитот - До (\d+) месеци",
    "amount_min": rf"Износ на кредитот - Минимум {NUM} МКД",
    "amount_max": rf"Максимум {NUM} МКД",
    "segment": CONSUMER,
}
CKB_MORTGAGE_SALARY = (
    "За вработени со плата во банката и со дозволено пречекорување или кредитен лимит"
)
CKB_MORTGAGE_SALARY_FACTS = (
    r"платата ја примаат на сметка во Банката за кредити одобрени со валутна клаузула и одобрено "
    r"дозволено пречекорување или кредитен лимит",
)
CKB_VALUATION = "плус трошоци за проценка"
CKB_CAR = {
    "product": "Автомобилски кредит (наменски)",
    "page": "автомобилски_кредит_.aspx",
    "step": "5.550.000 ден.",
    "term": r"Рок на искористување - До (\d+) месеци",
    "amount_max": rf"Максимален износ на кредитот - До {NUM} МКД",
    "segment": CONSUMER,
    **MKD_LIMIT,
}
CKB_CAR_WHO = (
    "за нови возила до 3,5 тони; сопствено учество од 10% до 35%, според цената на возилото; со "
    "залог на возилото и каско осигурување"
)
CKB_CAR_FACTS = (
    r"за купување нови лесни патнички возила до 3,5 тони",
    r"најмногу до 90% од вредноста на автомобилот со цена до 15 000 ЕУР",
    r"најмногу до 65% од вредноста на автомобилот со цена над 65 000 ЕУР",
    r"Договор за невладетелски залог на автомобилот",
    r"Каско-осигурување на возилото",
)

CKB_PAGES = (
    ckb(
        "package",
        # The page writes the digits of its rates apart: „5 ,60 %“.
        rate=r"дозволено пречекорување: (\d ?, ?\d ?\d) ?% фиксна каматна стапка на годишно "
        r"ниво за првите две години",
        later=Later(
            24,
            rate=r"за првите две годин\w+ (\d ?, ?\d ?\d) ?% ?, и не пониска",
            least=rf"и не пониска од {PCT} променлива каматна стапка",
            formula="референтна стапка + 3,36 п.п.",
        ),
        conditions="За вработени со плата во банката, или кои ќе ја префрлат во рок од 3 месеци, "
        f"и со дозволено пречекорување; {CKB_PACKAGE_WHO}; пониска стапка: со жирант, при "
        "рефинансирање, за рок до 95 месеци или со ризико полиса",
        facts=(
            *CKB_PACKAGE_FACTS,
            r"ја примаат или ќе се одлучат да ја префрлат во рок од 3 месеци",
            CKB_MARGIN.format("3,36"),
            r"минус 0,20 п\.п \.за апликации со обезбеден жирант/авалист/кобарател; при "
            r"рефинансирање [^*]*?доколку рокот на кредитот е до 95 месеци минус 0,40 п\.п ?\. за "
            r"апликанти [^*]*?ризикополиса",
        ),
        # No СВТ: 6,25% is for 5,20%, with the discounts.
        extra=SALARY,
        **CKB_PACKAGE,
    ),
    ckb(
        "package-other-clients",
        rate=r"платата не ја примаат на сметка во Банката (\d ?, ?\d ?\d) ?% \(референтна[^)]*\) "
        r"променлива каматна стапка на годишно ниво за цел период",
        rate_type="variable",
        conditions=f"Референтна стапка + 4,86 п.п.; за вработени без плата во банката: "
        f"{CKB_PACKAGE_WHO.removeprefix('за ')}",
        facts=(*CKB_PACKAGE_FACTS, CKB_MARGIN.format("4,86")),
        extra=ANYONE,
        **CKB_PACKAGE,
    ),
    ckb(
        "standard",
        rate=r"(\d\.\d\d)% фиксна каматна стапка за првата година за сите други кредитобаратели",
        later=Later(
            12,
            rate=rf"сите други кредитобаратели\. По истекот на првата година, [^%]*?изнесува {PCT}",
            formula="референтна стапка + 4,61 п.п.",
        ),
        conditions="За вработени со плата во банката, или кои ќе ја префрлат во рок од 90 дена; "
        f"{CKB_STANDARD_WHO}",
        facts=(
            *CKB_STANDARD_FACTS,
            r"веќе ја примаат платата на сметка во Банката или ќе изјават дека во рок од 90 дена",
            CKB_MARGIN.format("4,61"),
        ),
        # No СВТ: 7,16% is for 5,90%, the rate for employees of chosen companies.
        extra=SALARY,
        **CKB_STANDARD,
    ),
    ckb(
        "standard-other-clients",
        rate=rf"{PCT} променлива каматана? стапка {CKB_MARGIN.format('4,86')}",
        rate_type="variable",
        conditions=f"Референтна стапка + 4,86 п.п.; без плата во банката; {CKB_STANDARD_WHO}",
        facts=(
            *CKB_STANDARD_FACTS,
            r"За кредитобаратели кои платата не ја примаат на сметка во Банката",
        ),
        extra=ANYONE,
        **CKB_STANDARD,
    ),
    ckb(
        "pensioners",
        "Потрошувачки кредит за пензионери",
        "кредитен_пакет_за_пензионери.aspx",
        step="900.000 ден.",
        rate=rf"преку банката : {PCT} променлива каматна стапка",
        rate_type="variable",
        term=r"Максимален рок до (\d+) месеци",
        amount_min=rf"Mинималниот износ на кредитот за пензионери е {NUM} мкд",
        amount_max=r"до (\d[\d.,]*\d) МКД за други пензионери",
        conditions="Референтна стапка + 2,86 п.п.; за пензија во банката, или која ќе се префрли "
        "во рок од 90 дена; до 1.200.000 ден. за пензионери со бенефициран работен стаж; кредитот "
        "се враќа пред навршени 72 години",
        facts=(
            CKB_MARGIN.format("2,86"),
            r"приматели на пензии преку Банката, односно за пензионери кои потпишале изјава дека "
            r"во рок од 90 дена",
            r"1 200 000 МКД за пензионери кои имале бенифициран работен стаж",
            r"пред навршување на 72 година",
        ),
        apr=Apr(
            rf"{PCT} за кредит во износ од 100 000 МКД, со рок на враќање 36 месеци",
            "100.000 ден. на 36 месеци",
            rate=rf"за кредит во износ од 100 000 МКД, со рок на враќање 36 месеци со камата {PCT}",
        ),
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    ),
    ckb(
        "fixed",
        rate=rf"впишани во имотен лист: {PCT} фиксна каматна стапка за првите пет години",
        later=Later(
            60,
            rate=rf"за првите пет години и {PCT} {CKB_EURIBOR.format('2,404')}",
            formula="6-месечен ЕУРИБОР + 2,404 п.п.",
        ),
        conditions=f"{CKB_HOUSING_SALARY}; {CKB_VALUATION}; пониска стапка: при рефинансирање, за "
        "примања над 40.000 ден. или за кредит до 60% од вредноста на станот",
        facts=(
            *CKB_HOUSING_SALARY_FACTS,
            r"отстапка на фиксната каматна стапка при рефинансирање на станбени кредити или при "
            r"лични нето месечни примања над 40,000 мкд",
            r"ЛТВ изнесува најмногу 60%",
        ),
        # No СВТ: 4,30% is for 3,50%, with the discounts.
        extra=SALARY_SECURED,
        **CKB_HOUSING,
    ),
    ckb(
        "variable",
        rate=rf"за периодот потоа или {PCT} {CKB_EURIBOR.format('2,204')}",
        rate_type="variable",
        conditions=f"6-месечен ЕУРИБОР + 2,204 п.п.; {CKB_HOUSING_SALARY}; {CKB_VALUATION}",
        facts=CKB_HOUSING_SALARY_FACTS,
        extra=SALARY_SECURED,
        **CKB_HOUSING,
    ),
    ckb(
        "other-clients",
        rate=rf"{PCT} {CKB_EURIBOR.format('2,904')} променлива годишна каматна стапка за целиот",
        rate_type="variable",
        conditions=f"6-месечен ЕУРИБОР + 2,904 п.п.; без плата во банката и {CKB_TWO_PRODUCTS}; "
        f"{CKB_VALUATION}",
        facts=(
            r"не примаат плата на сметка во Банката и користат задолжително минимум 2 дополнителни "
            r"кредитни производи",
        ),
        extra=ANYONE_SECURED,
        **CKB_HOUSING,
    ),
    ckb(
        "mortgage-fixed",
        rate=rf"{PCT} фиксна каматна стапка на годишно ниво за првите 4 години",
        later=Later(
            48,
            rate=rf"за првите 4 години и {PCT} {CKB_EURIBOR.format('3,004')}",
            formula="6-месечен ЕУРИБОР + 3,004 п.п.",
        ),
        conditions=f"{CKB_MORTGAGE_SALARY}; {CKB_VALUATION}; пониска стапка: при рефинансирање или "
        "за примања над 40.000 ден.",
        facts=(
            *CKB_MORTGAGE_SALARY_FACTS,
            r"кај фиксната каматна стапка при: рефинансирања [^;]*?повисоки од 40,000 мкд",
        ),
        # No СВТ: 5,22% is for 4,70%, with the discounts.
        extra=SALARY_SECURED,
        **CKB_MORTGAGE,
    ),
    ckb(
        "mortgage-variable",
        rate=rf"за периодот потоа или {PCT} {CKB_EURIBOR.format('2,504')}",
        rate_type="variable",
        conditions=f"6-месечен ЕУРИБОР + 2,504 п.п.; {CKB_MORTGAGE_SALARY}; {CKB_VALUATION}",
        facts=CKB_MORTGAGE_SALARY_FACTS,
        extra=SALARY_SECURED,
        **CKB_MORTGAGE,
    ),
    ckb(
        "mortgage-other-clients",
        rate=rf"{PCT} {CKB_EURIBOR.format('3,404')} променлива",
        rate_type="variable",
        conditions=f"6-месечен ЕУРИБОР + 3,404 п.п.; без плата во банката и {CKB_TWO_PRODUCTS}; "
        f"{CKB_VALUATION}",
        facts=(
            r"не примаат плата на сметка во Банката и на кои им се одобрени минимум 2 дополнителни "
            r"производи",
        ),
        extra=ANYONE_SECURED,
        **CKB_MORTGAGE,
    ),
    ckb(
        "car",
        rate=rf"{PCT} фиксна каматна стапка за првите две години",
        later=Later(
            24,
            rate=rf"за првите две години {PCT} променлива каматна стапка",
            formula="референтна стапка + 2,36 п.п.",
        ),
        conditions=f"За вработени со плата во банката; {CKB_CAR_WHO}",
        facts=(
            *CKB_CAR_FACTS,
            CKB_MARGIN.format("2,36"),
            r"За кредитобаратели коишто платата ја примаат на сметка во Банката",
        ),
        apr=Apr(
            rf"{PCT} - за кредит во износ од 1 230 000 МКД",
            "1.230.000 ден. на 72 месеци",
            rate=r"за кредит во износ од 1 230 000 МКД \(20 000 ЕУР\), за приматели на плата во "
            rf"Банката, со рок на враќање 72 месеци и камата од {PCT} за првите две години",
        ),
        extra=SALARY_SECURED,
        **CKB_CAR,
    ),
    ckb(
        "car-other-clients",
        rate=rf"{PCT} променлива каматна стапка {CKB_MARGIN.format('3,36')}",
        rate_type="variable",
        conditions="Референтна стапка + 3,36 п.п.; за вработени без плата во банката; "
        f"{CKB_CAR_WHO}",
        facts=(
            *CKB_CAR_FACTS,
            r"За кредитобаратели коишто платата не ја примаат на сметка во Банката",
        ),
        extra=ANYONE_SECURED,
        **CKB_CAR,
    ),
)


# --- ПроКредит банка ---

PCB = "https://www.pcb.mk/"
PCB_EURIBOR = "6-месечен ЕУРИБОР + {} п.п."


def pcb_fees(share: str, least: str, application: str) -> tuple[FeeSpec, ...]:
    """``least`` is the smallest disbursement fee: it goes into the name, not into the sum."""
    dots = least.replace(".", r"\.?")
    return (
        FeeSpec(f"Исплата (најмалку {least} ден.)", share.format(PCT=PCT, least=dots)),
        FeeSpec("Апликација", fixed=application.format(NUM=NUM)),
    )


PCB_DISBURSEMENT = r"Провизија за исплата {PCT} или мин\. {least} ден"
PCB_APPLICATION = r"Апликација за кредит {NUM} ден"


def pcb_green(slug: str, who: str, position: str, extra: dict[str, object], *facts: str):
    """``position`` skips to the second of the two columns, for other clients."""
    first = r"Номинална камата " + position
    return PageSpec(
        slug,
        "Зелен кредит за енергетска ефикасност (наменски)",
        PCB + "geff-programa-za-eko-kredit.nspx",
        rate=rf"{first}{PCT} фиксна за период од три години",
        later=Later(
            36,
            least=rf"{first}{PCT_ANY} фиксна за период од три години потоа 5 пп \+ мес\. камата на "
            rf"благајнички записи, мин {PCT}",
            formula="камата на благајнички записи + 5 п.п.",
        ),
        term=r"Максимален Рок (\d+) години",
        term_unit=12,
        amount_max=rf"Максимален износ на кредит {NUM} МКД",
        fees=pcb_fees(PCB_DISBURSEMENT, "6.000", PCB_APPLICATION),
        conditions=f"{who}; за еколошки инвестиции прифатени од програмата GEFF, со грант до 20%",
        facts=(
            r"Условите важат за нови еко инвестиции \(прифатливи од ГЕФФ програмата\)",
            r"можност за Грант до 20%",
            *facts,
        ),
        # No СВТ for a salary in the bank: 7,65% is too low for 6,9% and then at least 8%.
        apr=Apr(rf"СВТ {PCT_ANY} {PCT} Провизии") if position else None,
        read=scripted,
        segment=CONSUMER,
        extra=extra,
        **MKD_LIMIT,
    )


PCB_CONSUMER = PCB + "potroshuvacki-kredit.nspx"
#: The page shows only the lowest rate, as „од 5,5%“. The loans themselves are the packages of the
#: PDF that it links to. Package 4, the 5,5%, comes from НБРМ's portal (data/corrections.yaml).
PCB_PACKAGES = linked_table(r"линк\.")
PCB_COLUMNS = (
    r"Валута \| Износ \| Максимален рок \(месеци\) \| "
    r"Фиксна каматна стапка за примател на плата \| "
    r"Фиксна каматна стапка за непримател на плата \| "
    r"Период на фиксна каматна стапка \(години\) \| "
    r"Обезбедување \| Провизија за исплата \| Дополнителен услов \| Намена \| "
)


def pcb_package(number: int, product: str, who: str, amount: str, salary: str, *facts: str):
    """``amount`` and ``salary`` are regexes of the cells „Износ“ and „Обезбедување“."""

    def cell(column: int, pattern: str) -> str:
        return rf"ПАКЕТ {number} \| {PCB_COLUMNS}" + r"[^|]*\| " * column + pattern

    return PageSpec(
        f"package-{number}",
        product,
        PCB_CONSUMER,
        rate=cell(3, rf"{PCT} \|"),
        term=cell(2, r"(\d+) \|"),
        amount_min=cell(1, rf"Мин {NUM} до") if amount.startswith("Мин") else None,
        amount_max=cell(1, amount),
        fees=(
            *pcb_fees(
                cell(7, r"{PCT} или минимум {least} ден"),
                "4.500",
                PCB_APPLICATION,  # only on the page
            ),
        ),
        conditions=f"Пакет {number}: {who}; со дозволено пречекорување од најмалку една плата; над "
        "1.000.000 ден. со солемнизиран договор или нотарски акт на меница, и/или со полиса за "
        "животно осигурување; без надомест за исплата ако 80% од кредитот е за рефинансирање или "
        "со полиса за животно осигурување",
        facts=(
            cell(0, r"МКД \|"),
            cell(
                2, r"(\d+) \| [^|]*\| / \| \1 месеци \|"
            ),  # only with a salary, and fixed to the end
            cell(
                6,
                r"- Солемнизиран договор/Нотарски акт на меница над 1\.000\.000 мкд и плата "
                rf"{salary} ?мкд - и /или полиса за животно осигурување \|",
            ),
            cell(
                7,
                r"[^|]*0% доколку 80% од кредитот е со намена рефинансирање обврски во друга банка "
                r"или обезбеден со полиса за животно осигурување \|",
            ),
            cell(8, r"Задолжително одобрување на дозволено пречекорување на износ од минимум една"),
            cell(9, r"Ненаменски \|"),
            *facts,
        ),
        last_day=r"ПОТРОШУВАЧКИ КРЕДИТИ / ПАКЕТИ со важност до ([\d.]+\d)",
        # No СВТ: 6,03% is for 5,5%.
        read=scripted,
        also=((PCB_CONSUMER, PCB_PACKAGES),),
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    )


PCB_FROM_300001 = rf"Мин 300\.001 до {NUM} МКД \|"

PROKREDIT_PAGES = (
    PageSpec(
        "10-years",
        "Станбен кредит",
        PCB + "stanben-kredit.nspx",
        rate=rf"{PCT} фиксна каматна стапка за првите 10 години",
        later=Later(
            120,
            least=rf"Потоа варијабилна 3,7% \+ 6 месечен еурибор, минимум {PCT}",
            formula=PCB_EURIBOR.format("3,7"),
        ),
        currency="MKD_EUR",
        term=r"не смее да надмине (\d+) години",
        term_unit=12,
        amount_max=rf"Максимален износ на кредит - {NUM} eur",
        fees=(
            *pcb_fees(
                r"Провизија за исплата {PCT} или мин\. {least} ден",
                "6.000",
                r"Апликација за кредит и обработка {NUM} ден",
            ),
            FeeSpec("Проценка", fixed=rf"Проценка {NUM} ден"),
            FeeSpec(
                "Репроценка",
                fixed=rf"Репроценка на станбен простор - годишно {NUM} ден",
                period="yearly",
            ),
        ),
        conditions="До 360 месеци за прв дом за сопствено живеење, за другите до 300 месеци; "
        "сопствено учество од 15%",
        facts=(
            r"Максимален Рок ?- ?300 месеци",
            r"станбениот кредит наменет за прво купување/изградба на семејна куќа/стан којашто е "
            r"наменета за сопствено живеење",
            r"Учество минимум 15%",
        ),
        apr=Apr(
            r"Номинална стапка - [\d,]+%? фиксна за првите 10 години - потоа 3,7% \+ 6 месечен "
            rf"еурибор, минимум {PCT_ANY} СВТ {PCT}",
            rate=r"Номинална стапка - ([\d,]+)%? фиксна за првите 10 години",
        ),
        read=scripted,
        segment=HOUSING,
        extra={"secured": True},
    ),
    PageSpec(
        "insured",
        "Потрошувачки кредит (ненаменски)",
        PCB_CONSUMER,
        rate=rf"до максимум 120 месеци, но со камата од {PCT}",
        term=r"За кредити обезбедени со полиса, рокот на кредитот може да биде до максимум (\d+)",
        # No highest amount: the 3.000.000 of the page is not said to be for this loan, and no
        # package goes above 1.500.000.
        fees=pcb_fees(PCB_DISBURSEMENT, "4.500", PCB_APPLICATION),
        conditions="Само со полиса за животно осигурување и со дозволено пречекорување од најмалку "
        "една плата; за вработени со плата во банката или кои ќе ја префрлат; без надомест за "
        "исплата ако 80% од кредитот е за рефинансирање или со полиса од Прва живот",
        facts=(
            r"Задолжително одобрување на дозволено пречекорување на износ од минимум една плата",
            r"Условите важат за тековни и нови приматели на плата во ПроКредит Банка",
            r"или 0% доколку 80% од кредитот е со намена рефинансирање обврски во друга банка или "
            r"обезбеден со полиса за животно осигурување од ПРВА ЖИВОТ",
        ),
        # No СВТ: 6,03% is for 5,5%.
        read=scripted,
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    ),
    pcb_package(
        1,
        "Потрошувачки кредит за плата од најмалку 50.000 ден. (ненаменски)",
        "за плата од најмалку 50.000 ден. во банката",
        PCB_FROM_300001,
        r"=> ?50\.000",
    ),
    pcb_package(
        2,
        "Потрошувачки кредит за плата од 30.001 до 50.000 ден. (ненаменски)",
        "за плата од 30.001 до 50.000 ден. во банката",
        PCB_FROM_300001,
        r"во ранг од 30\.001 мкд до 50\.000",
    ),
    pcb_package(
        3,
        "Потрошувачки кредит за плата до 30.000 ден. или за износ до 300.000 ден. (ненаменски)",
        "за плата до 30.000 ден. во банката, а за износ до 300.000 ден. со која било плата во "
        "банката (банката вели „под 300.000“, а другите пакети почнуваат од 300.001, па износот од "
        "точно 300.000 ден. го вбројуваме тука)",
        rf"До {NUM} мкд\* \|",
        r"=< ?30\.000",
        r"за износи на кредит под 300\.000 денари без оглед на рангот на платата на "
        r"кредитобарателот важат условите од Пакет 3",
        r"ПАКЕТ 1 [^*]*?\| Мин 300\.001 до .*? ПАКЕТ 2 [^*]*?\| Мин 300\.001 до ",
    ),
    pcb_green(
        "green",
        "За вработени со плата над 30.000 ден. во банката",
        "",
        SALARY,
        r"за приматели на плата над 30\.000 денари",
    ),
    pcb_green(
        "green-other-clients",
        "За вработени без плата во банката",
        rf"{PCT_ANY} [^%]*?мин {PCT_ANY} ",
        ANYONE,
        r"Приматели на плата Неприматели на плата Номинална камата",
    ),
    PageSpec(
        "car",
        "Автомобилски кредит (наменски)",
        PCB + "avtomobilski-kredit.nspx",
        rate=rf"Понуда за останати автомобили {PCT} фиксна каматна стапка за целиот период",
        term=r"Понуда за останати автомобили .{0,200}?Рок на отплата – (\d+) месеци",
        amount_max=r"Понуда за останати автомобили .{0,260}?Максимален износ на кредит - "
        rf"{NUM} ден",
        fees=pcb_fees(PCB_DISBURSEMENT, "4.500", PCB_APPLICATION),
        conditions="За нови возила што не се електрични или plug-in хибридни; со залог на "
        "возилото; без сопствено учество",
        facts=(
            r"со залог автомобилот кој се купува 0% сопствено учество",
            r"Еко понуда за електричен автомобил и plug in хибрид",
            r"Условите важат за нови инвестиции во автомобил",
        ),
        apr=Apr(
            rf"{PCT_ANY} фиксна каматна стапка за целиот период - залог автомобилот кој се купува "
            rf"{PCT}",
            rate=rf"{PCT} фиксна каматна стапка за целиот период - залог автомобилот",
        ),
        read=scripted,
        segment=CONSUMER,
        extra={"secured": True},
        **MKD_LIMIT,
    ),
    PageSpec(
        "mortgage",
        "Хипотекарен потрошувачки кредит",
        PCB + "kreditna-karticka-fizicki-lica.nspx",
        rate=rf"Фиксна каматна стапка од {PCT} за првите 5 години",
        later=Later(
            60,
            least=rf"4[.,]5% маргина \+ 6 месечен Еурибор, но не пониско од {PCT}",
            formula=PCB_EURIBOR.format("4,5"),
        ),
        currency="MKD_EUR",
        term=r"Максимален Рок - (\d+) месеци",
        amount_max=rf"Максимален износ - до {NUM} евра",
        fees=pcb_fees(
            r"За исплата {PCT} или минимум {least} денари",
            "6.000",
            r"Апликација за кредит {NUM} денари",
        ),
        conditions="Хипотека што покрива најмалку 70%; и за рефинансирање на кредити од други "
        "банки",
        facts=(
            r"Хипотека на недвижност која покрива минимум 70%",
            r"како и за рефинансирање на постоечки кредити во други банки",
        ),
        read=scripted,
        segment=CONSUMER,
        extra={"secured": True},
    ),
)


# --- Стопанска банка ---
#
# The bank gives no СВТ on these pages.

STB = "https://www.stb.com.mk/naselenie/krediti/"
STB_CONSUMER = STB + "potroshuvacki-kredit/"
STB_LIFE, STB_ACCIDENT, STB_NONE = (
    "со животно осигурување",
    "со осигурување од незгода",
    "без осигурување",
)
STB_SALARY, STB_OTHERS = (
    "за клиенти со плата или пензија во банката",
    "за клиенти без плата и без пензија во банката",
)
STB_APPLICATION = FeeSpec("Апликација", fixed=rf"Апликативен трошок (?:од )?{NUM} МКД")
STB_TITLE_DEED = FeeSpec(
    "Имотен лист",
    fixed=rf"(?:{NUM} МКД трошок за генерирање на Имотен Лист"
    r"|Трошок за генерирање Имотен лист (\d+) МКД)",
)
STB_FEES = (
    STB_APPLICATION,
    FeeSpec("Обработка", fixed=rf"Трошок за обработка на апликацијата {NUM} ?мкд еднократно"),
)
STB_TABLE_FEES = (
    STB_APPLICATION,
    FeeSpec("Обработка", fixed=rf"{NUM} МКД трошок за обработка на барањето"),
)
STB_VALUATION = FeeSpec(
    "Проценка",
    fixed=rf"(?:трош(?:ок|оци) за проценка:? {NUM} МКД|проценка на имотот кој се остава под "
    rf"хипотека: {NUM} МКД)",
)
STB_MORTGAGE_LIMIT = {
    "term": r"(?:Рок на отплата:?|Отплата) до (\d+) години",
    "term_unit": 12,
    "amount_currency": "MKD",
    "segment": CONSUMER,
}


def first_upper(text: str) -> str:
    return text[0].upper() + text[1:]


def stb_unsecured(
    slug: str, rate: str, later: str, term: str, amount: str, insurance: str, note: str, **more
) -> PageSpec:
    """The loans up to 1.500.000 ден. for clients without a salary in the bank."""
    return PageSpec(
        f"unsecured-{slug}",
        "Потрошувачки кредит (ненаменски)",
        STB_CONSUMER + "do-1-500-000-denari-25-000-evra/",
        rate=rate,
        later=Later(24, rate=later),
        term=term,
        amount_max=amount,
        fees=STB_FEES,
        conditions=f"{first_upper(insurance)}; {STB_OTHERS}; {note}",
        segment=CONSUMER,
        extra=ANYONE,
        **MKD_LIMIT,
        **more,
    )


def stb_table(
    slug: str,
    product: str,
    page: str,
    insurance: str,
    salary: bool | None,
    note: str,
    *,
    secured: bool = False,
    both: bool = False,
    **more,
) -> PageSpec:
    """A loan from the tables with a column for other clients and one for a salary in the bank.

    ``both``: the rate is the same with and without life insurance, so it is one loan.
    """
    row = r"Фиксна каматна стапка за 5 г\. во [MМ][KК]Д / ЕУР - {} "
    later = r"Променлива каматна стапка во [MМ][KК]Д / ЕУР "
    skip = rf"{PCT_ANY} " if salary else ""
    facts = [r"Годишни каматни стапки Останати клиенти со плата/пензија во СБ Фиксна"]
    if both:
        facts.append(row.format(STB_NONE) + r"([\d.]+)% .*?" + row.format(STB_LIFE) + r"\1%")
    who = STB_SALARY if salary else STB_OTHERS
    words = "Со животно осигурување или без него" if both else first_upper(insurance)
    return PageSpec(
        f"{slug}-{'salary' if salary else 'other-clients'}",
        product,
        STB_CONSUMER + page,
        rate=row.format(insurance) + skip + PCT,
        later=Later(60, rate=later + skip + PCT),
        fees=(
            (STB_APPLICATION, STB_TITLE_DEED, STB_TABLE_FEES[1], STB_VALUATION)
            if secured
            else STB_TABLE_FEES
        ),
        conditions=f"{words}; {who}; {note}",
        facts=(*facts, *more.pop("facts", ())),
        extra={"salary_in_bank": salary, "secured": secured},
        **more,
    )


STB_GREEN = "Зелен потрошувачки кредит (наменски)"
STB_GREEN_NOTE = "за енергетска ефикасност на домот и за хибридни возила"
STB_GREEN_FACTS = (r"Намена на кредитот Изолација", r"Хибридни возила")
STB_YOUTH = "Потрошувачки кредит за млади (18–35 години) (наменски)"
STB_YOUTH_FACTS = (
    r"од наполнети 18 години возраст до и со наполнети 35 години возраст",
    r"Намена на кредитот Високо образование во земјата",
)
STB_INSURANCES = (("none", STB_NONE), ("accident", STB_ACCIDENT), ("life", STB_LIFE))
STB_TABLE_MORTGAGE = {
    **STB_MORTGAGE_LIMIT,
    "secured": True,
    "currency": "MKD",
    "term": r"Рок на отплата до (\d+) години",
    "amount_max": rf"Износ до {NUM} МКД",
}


def stb_mortgage(slug: str, rate: str, later: str, insurance: str, salary: bool) -> PageSpec:
    return PageSpec(
        f"mortgage-{slug}",
        "Хипотекарен потрошувачки кредит",
        STB_CONSUMER + "potroshuvacki-obezbeden-kredit/",
        rate=rate,
        later=Later(36, rate=later),
        currency="MKD_EUR",
        amount_max=rf"Износ на кредит: до {NUM} МКД за кредити обезбедени со хипотека",
        fees=(STB_APPLICATION, STB_TITLE_DEED, STB_FEES[1], STB_VALUATION),
        conditions=f"{first_upper(insurance)}; {STB_SALARY if salary else STB_OTHERS}; без "
        "обработка и проценка при рефинансирање на кредит од друга банка",
        facts=(
            r"0 МКД трошок за обработка на апликацијата при рефинансирање кредит од друга банка 0 "
            r"МКД трошок за проценка при рефинансирање",
        ),
        extra=SALARY_SECURED if salary else ANYONE_SECURED,
        **STB_MORTGAGE_LIMIT,
    )


def stb_with_housing(slug: str, years: int, insurance: str, salary: bool) -> PageSpec:
    """Three loans with the same numbers: the limit alone depends on the purpose."""
    section = "За кредити со животно" if insurance == STB_LIFE else "За кредити БЕЗ животно"
    who = "со" if salary else "без"
    return PageSpec(
        f"with-housing-{slug}",
        "Хипотекарен потрошувачки кредит",
        STB_CONSUMER + "obezbeden-potroshuvacki-kredit-za-klienti-so-stanben-kredit-vo-sb/",
        rate=rf"{section} осигурување ЕУР: (?:(?!За кредити|Променливи).)*?{PCT} фиксна за {years} "
        rf"години,? за клиенти {who} плата/пензија",
        later=Later(
            12 * years,
            rate=rf"{PCT} променлива за останатиот период за клиенти {who} плата/пензија во СБ",
        ),
        currency="MKD_EUR",
        amount_max=rf"Износ до {NUM} МКД \(во денарска противвредност\) за пакет со станбен",
        fees=(
            FeeSpec("Апликација", fixed=rf"Во спротивно трошокот изнесува {NUM} МКД"),
            STB_TITLE_DEED,
            STB_FEES[1],
            FeeSpec("Проценка", fixed=rf"за проценка: {NUM} МКД еднократно"),
        ),
        conditions=f"За клиенти со станбен кредит во банката; {insurance}; "
        f"{'со' if salary else 'без'} плата или пензија во банката; за градежно земјиште до "
        "12.300.000 ден., за деловен простор до 9.250.000 ден.; без трошок за апликација заедно со "
        "станбен кредит",
        facts=(
            r"Износ до 12\.300\.000 МКД \(во денарска противвредност\) за купување градежно",
            r"Износ до 9\.250\.000 МКД \(во денарска противвредност\) за купување на деловен",
            r"Апликативен трошок од 0 МКД за сите клиенти само доколку истовремено се аплицира",
        ),
        extra=SALARY_SECURED if salary else ANYONE_SECURED,
        **STB_MORTGAGE_LIMIT,
    )


def stb_housing(
    slug: str,
    years: int,
    insurance: str,
    salary: bool,
    *,
    page: str = "glavni-karakteristiki/",
    words: str | None = None,
    facts: tuple[str, ...] = (),
    also: tuple[tuple[str, Reader], ...] = (),
) -> PageSpec:
    section = "За кредити со животно" if insurance == STB_LIFE else "За кредити БЕЗ животно"
    who = "за клиенти со плата/пензија во СБ" if salary else "за останати клиенти"
    after = "со плата/пензија во СБ" if salary else "останати клиенти"
    skip = "" if salary else rf"{PCT_ANY} со плата/пензија во СБ "
    return PageSpec(
        slug,
        "Станбен кредит",
        STB + "stanbeni-krediti/" + page,
        rate=rf"{section} осигурување:? (?:(?!За кредити|Променлива).)*?{PCT} фиксна за "
        rf"(?:првите )?{years} ?год ?, {who}",
        later=Later(
            12 * years,
            rate=rf"Променлива каматна стапка за останатиот период {skip}{PCT} {after}",
        ),
        currency="MKD_EUR",
        term=r"Отплата до (\d+) години за купување прв стан/куќа",
        term_unit=12,
        amount_max=rf"Износ до {NUM} МКД за сите намени",
        amount_currency="MKD",
        fees=(
            FeeSpec("Апликација", fixed=rf"Апликативни трошоци: {NUM} МКД за сите клиенти"),
            STB_TITLE_DEED,
            FeeSpec("Обработка", fixed=rf"за обработка на апликацијата: {NUM} ?мкд"),
        ),
        conditions=f"{words or first_upper(insurance)}; {STB_SALARY if salary else STB_OTHERS}; до "
        "360 месеци за прв стан или куќа за живеење, за другите до 300 месеци; сопствено учество "
        "од најмалку 10%; плус трошоци за проценка",
        facts=(
            r"за купување прв стан/куќа наменет за живеење и 25 години за останати",
            r"сопствено учество од најмалку 10%",
            r"Трошоци за проценка за имотот понуден како обезбедување",
            *facts,
        ),
        segment=HOUSING,
        extra=SALARY_SECURED if salary else ANYONE_SECURED,
        also=also,
    )


STB_CONSTRUCTION = "karakteristiki-za-stanovi-vo-izgradba/"
STB_LATER_OTHERS = PCT + r" МКД ?- Други клиенти \(до 1\.500\.000 МКД\)"

STOPANSKA_PAGES = (
    *(
        PageSpec(
            f"fixed-{slug}",
            "Потрошувачки кредит (ненаменски)",
            STB_CONSUMER + "do-1800000-denari-30000-evra/",
            rate=rf"{PCT} {insurance}",
            term=r"за целиот период на отплата на кредитот, максимум (\d+) месеци",
            amount_max=rf"Износ на кредит: до {NUM} денари",
            fees=STB_FEES,
            conditions=f"{first_upper(insurance)}; {STB_SALARY}",
            facts=(
                r"Оваа понуда не се применува на клиенти кои се без плата/пензија во СБ",
                r"Гарантирана каматна стапка за целиот период",
            ),
            segment=CONSUMER,
            extra=SALARY,
            **MKD_LIMIT,
        )
        for slug, insurance in (("life", STB_LIFE), ("accident", STB_ACCIDENT))
    ),
    stb_unsecured(
        "life",
        rf"{PCT} фиксна каматна стапка за првите 2 години од отплата на кредити со животно",
        STB_LATER_OTHERS,
        r"(\d+) месеци за кредит до 1\.500\.000 МКД",
        rf"максимум до {NUM} МКД",
        STB_LIFE,
        "само над 300.000 ден.",
        facts=(r"осигурување за кредити во износ од 300,001 – 1\.500,000 МКД",),
    ),
    stb_unsecured(
        "accident",
        rf"{PCT} фиксна каматна стапка за првите 2 години , од отплата на кредити со осигурување "
        r"од незгода",
        STB_LATER_OTHERS,
        r"(\d+) месеци за кредит до 1\.500\.000 МКД",
        rf"максимум до {NUM} МКД",
        STB_ACCIDENT,
        "над 300.000 ден.",
    ),
    stb_unsecured(
        "accident-small",
        rf"{PCT} фиксна каматна стапка за првите 2 години , од отплата на кредити со осигурување "
        r"од незгода",
        PCT + r" МКД ?- Други клиенти \(до 300\.000 МКД\)",
        r"(\d+) месеци за кредит до 300\.000 МКД",
        rf"84 месеци за кредит до {NUM} МКД",
        STB_ACCIDENT,
        "до 91.500 ден. на најмногу 60 месеци",
        facts=(r"60 месеци за кредит до 91\.500 МКД",),
    ),
    stb_mortgage(
        "life-other-clients",
        r"со вклучено животно осигурување Обезбедени .*?За останати клиенти Фиксна каматна "
        r"стапка од (\d ?, ?\d\d)% за 3 години",
        rf"За останати клиенти Фиксна каматна стапка од [\d ,]+% за 3 години Променлива каматна "
        rf"стапка од {PCT} во наредните години Обезбедени со депозит: 1",
        STB_LIFE,
        False,
    ),
    stb_mortgage(
        "no-life-salary",
        rf"БЕЗ вклучено животно осигурување Обезбедени со хипотека за клиенти со плата/пензија во "
        rf"СБ Фиксна каматна стапка од {PCT} за 3 години",
        rf"БЕЗ вклучено животно осигурување Обезбедени со хипотека за клиенти со плата/пензија во "
        rf"СБ Фиксна каматна стапка од {PCT_ANY} за 3 години Променлива каматна стапка од {PCT}",
        "без животно осигурување",
        True,
    ),
    stb_mortgage(
        "no-life-other-clients",
        rf"БЕЗ вклучено .*?За останати клиенти ЕУР Фиксна каматна стапка од {PCT} за 3 години",
        rf"За останати клиенти ЕУР Фиксна каматна стапка од {PCT_ANY} за 3 години Променлива "
        rf"каматна стапка од {PCT} во наредните години",
        "без животно осигурување",
        False,
    ),
    stb_with_housing("no-life-salary", 5, "без животно осигурување", True),
    stb_with_housing("life-other-clients", 3, STB_LIFE, False),
    stb_with_housing("no-life-other-clients", 3, "без животно осигурување", False),
    *(
        stb_table(
            f"{kind}-mortgage" + ("" if both else f"-{slug}"),
            product,
            page,
            insurance,
            salary,
            note,
            both=both,
            facts=facts,
            **STB_TABLE_MORTGAGE,
        )
        for kind, product, page, note, facts in (
            (
                "green",
                "Зелен хипотекарен потрошувачки кредит (наменски)",
                "zelen-kredit-so-obezbeduvanje/",
                STB_GREEN_NOTE,
                STB_GREEN_FACTS,
            ),
            (
                "youth",
                "Хипотекарен потрошувачки кредит за млади (18–35 години) (наменски)",
                "kredit-za-mladi-so-obezbeduvanje/",
                "за високо образование и стручно усовршување",
                (*STB_YOUTH_FACTS, r"Стручно усовршување"),
            ),
        )
        for slug, insurance, salary, both in (
            ("none", STB_NONE, False, True),
            ("none", STB_NONE, True, False),
            ("life", STB_LIFE, True, False),
        )
    ),
    *(
        stb_table(
            f"green-{slug}",
            STB_GREEN,
            "neobezbeden-zelen-kredit/",
            insurance,
            salary,
            f"{STB_GREEN_NOTE}; до 300.000 ден. на најмногу 84 месеци, до 91.500 ден. на 60",
            facts=(
                *STB_GREEN_FACTS,
                r"60 месеци за кредит до 91\.500 МКД/1\.500 ЕУР, 84 месеци за кредит до 300\.000",
            ),
            term=r"(\d+) месеци за кредит до 1\.500\.000 МКД",
            amount_min=rf"Денарски кредит од {NUM} до 300\.000 мкд",
            amount_max=rf"Денарски кредит од 300\.001 до {NUM} мкд",
            segment=CONSUMER,
            **MKD_LIMIT,
        )
        for slug, insurance in STB_INSURANCES
        for salary in (False, True)
    ),
    *(
        stb_table(
            f"youth-{slug}",
            STB_YOUTH,
            "kredit-za-mladi-bez-obezbeduvanje/",
            insurance,
            salary,
            "за образование, апсолвентска екскурзија, Work & travel и возачка дозвола; кредит во "
            "денари без девизна клаузула: до 300.000 ден. на најмногу 84 месеци",
            facts=(
                *STB_YOUTH_FACTS,
                r"Апсолвентска екскурзија .*?Work & travel програми Полагање возачка дозвола",
                r"Од 91\.501-300\.000 МКД до 84 месеци",
            ),
            currency="MKD_EUR",
            term=r"за денарски кредит со девизна клаузула од 6 до (\d+) месеци",
            amount_min=rf"Денарски кредит од {NUM} до 300\.000 МКД",
            amount_max=rf"односно од 300\.001 до {NUM} МКД",
            amount_currency="MKD",
            segment=CONSUMER,
        )
        for slug, insurance in STB_INSURANCES
        for salary in (False, True)
    ),
    stb_housing("life-10", 10, STB_LIFE, True),
    stb_housing("no-life-5", 5, "без животно осигурување", True),
    stb_housing("no-life-10", 10, "без животно осигурување", True),
    *(
        stb_housing(
            f"{slug}-other-clients",
            3,
            insurance,
            False,
            words=f"{first_upper(insurance)}; и за станови во изградба",
            # The page of the flats under construction has the same rates for these clients.
            also=((STB + "stanbeni-krediti/" + STB_CONSTRUCTION, plain),),
            facts=(
                rf"{section} осигурување: (?:(?!За кредити|Променлива).)*?([\d,]+)% фиксна за 3 год"
                rf".*{section} осигурување (?:(?!За кредити|Променлива).)*?\1% фиксна за 3 год",
                r"([\d,]+)% останати клиенти .*Лист за предбележување .*\1% останати клиенти",
            ),
        )
        for slug, insurance, section in (
            ("life", STB_LIFE, "За кредити со животно"),
            ("no-life", "без животно осигурување", "За кредити БЕЗ животно"),
        )
    ),
    stb_housing(
        "construction-10",
        10,
        STB_LIFE,
        True,
        page=STB_CONSTRUCTION,
        words="Со животно осигурување или без него; за стан во изградба, од градежна компанија "
        "прифатлива за банката",
        facts=(
            r"Купување на нов стан од правно лице, од градежни компании прифатливи за Банката",
            r"со животно осигурување .*?([\d,]+)% фиксна за првите 10 ?год.*?БЕЗ животно "
            r"осигурување .*?\1% фиксна за првите 10 ?год",
        ),
    ),
)


# --- АЛТА банка ---
#
# The bank gives no СВТ for these loans.

ALTA = (
    "https://altabanka.com.mk/platen-promet-vo-zemjata-fizicki-lica.nspx/kreditiranje-na-naselenie/"
)
ALTA_PACKAGES = ALTA + "potroshuvacki-krediti-paketi/"
ALTA_COVER = (("risk", 0, "Со полиса за ризико животно осигурување"), ("none", 1, "Без полиса"))
ALTA_APPLICATION = FeeSpec("Апликација", fixed=rf"Трошок за аплицирање за кредит - {NUM},00 МКД")


def alta_table(kind: str, row: int, column: int) -> str:
    """One cell of „95 М 120 М КРЕДИТ СО РИЗИКО 5.60% 5.80% БЕЗ РИЗИКО 6.00% 6.20%“."""
    cells = [PCT_ANY] * 4
    cells[2 * row + column] = PCT
    return (
        rf"95 М 120 М {kind} СО РИЗИКО {cells[0]} {cells[1]} БЕЗ РИЗИКО "
        rf"{cells[2]} {cells[3]}"
    )


def alta_employees(
    slug: str, product: str, page: str, package: str, who: str, **more
) -> tuple[PageSpec, ...]:
    """Four loans: with and without a risk policy, for up to 95 and up to 120 months."""
    return tuple(
        PageSpec(
            f"{slug}-{cover}-{months}",
            product,
            ALTA_PACKAGES + page,
            rate=alta_table("КРЕДИТ", row, column),
            term=rf"РОК НА ВРАЌАЊЕ:?(?: -)? до 95 месеци (?:до|на) ({months}) месеци"
            if months == 120
            else rf"РОК НА ВРАЌАЊЕ:?(?: -)? до ({months}) месеци",
            fees=(
                FeeSpec("Апликација", fixed=rf"Трошок за аплицирање [^\d]*{NUM},00 МКД"),
                FeeSpec("Провизија", fixed=rf"{NUM},00 МКД - за ненаменски кредити"),
            ),
            conditions=f"{words}; {who}; без провизија за рефинансирање; со пакет од картички и "
            "дозволено пречекорување стапката е {package}",
            quoted={"package": alta_table("ПАКЕТ", row, column)},
            also=((ALTA_PACKAGES + package, plain),),
            segment=CONSUMER,
            **MKD_LIMIT,
            **more,
        )
        for cover, row, words in ALTA_COVER
        for column, months in enumerate((95, 120))
    )


def alta_other_clients(cover: str, words: str, rate: str, margin: str) -> PageSpec:
    return PageSpec(
        f"other-clients-{cover}",
        "Потрошувачки кредит за клиенти со отпремнина или приход од земјоделство",
        ALTA_PACKAGES + "Paket-za-ostanati-klienti/kredit-za-ostanati-klienti.nspx",
        rate=rf"{rate} (\d\.\d\d)%? НРКС",
        later=Later(
            36,
            least=rf"{rate} [\d.]+%? НРКС\+ {margin} п\.п\., но не пониска од {PCT}",
            formula=f"НРКС + {margin} п.п.",
        ),
        term=r"до (\d+) месеци за сите останати",
        amount_max=rf"до {NUM},00 МКД Трошок",
        fees=(
            ALTA_APPLICATION,
            FeeSpec("Провизија", rf"Провизија за одобрен кредит {PCT}"),
        ),
        conditions=f"{words}; за земјоделци и млекопроизводители до 60 месеци; без провизија за "
        "рефинансирање; во пакет со картичка и СМС-известување првата стапка е {package}, а "
        "најниската следна {package_least}",
        facts=(
            r"Приматели на технолошки вишок, приматели на приходи од земјоделска дејност/млеко-",
            r"до 60 месеци за земјоделци и млеко-производители",
            r"фиксна каматна стапка Период на променлва каматна стапка до 3-та година",
        ),
        quoted={
            "package": r"по 3-та година (\d\.\d\d)% НРКС\+ 6 п\.п\., но не пониска од 8%",
            "package_least": r"по 3-та година \d\.\d\d% НРКС\+ 6 п\.п\., но не пониска од (\d)%",
        },
        also=((ALTA_PACKAGES + "Paket-za-ostanati-klienti.nspx", plain),),
        segment=CONSUMER,
        extra=ANYONE,
        **MKD_LIMIT,
    )


def alta_housing(slug: str, years: int, cover: str, words: str) -> PageSpec:
    section = rf"Станбен - ФИКС {years} - {cover} ризико животно осигурување "
    rates = section + r"(?:(?!Станбен).)*?Каматни стапки "
    fees = (ALTA_APPLICATION,)
    if cover == "Без":
        percent_fee = rf"{PCT}, минимум 6\.000,00 МКД од износот на кредитот без ризико"
        fees = (*fees, FeeSpec("Провизија (најмалку 6.000 ден.)", percent_fee))
    return PageSpec(
        f"{slug}-{years}",
        "Станбен кредит",
        ALTA + "stanben-kredit/stanben-so-fiksna-za-deset-godini.nspx",
        rate=rates + PCT,
        later=Later(
            12 * years,
            least=rf"{rates}{PCT_ANY} 6М Еурибор \+ ?1,639 п\.п\., но не помала стапка од {PCT}",
            formula="6-месечен ЕУРИБОР + 1,639 п.п.",
        ),
        currency="MKD_EUR",
        term=r"РОК НА ВРАЌАЊЕ: - до (\d+) месеци",
        fees=fees,
        conditions=f"{words}; сопствено учество од 25%, а за прв дом од 10%",
        facts=(
            r"25% сопствено учество доколку предмет на обезбедување е имот .*?односно 10% за прво "
            r"купување/градба",
            r"Провизија за одобрен кредит : 0% од износот на кредитот со ризико животно",
        ),
        segment=HOUSING,
        extra={"secured": True},
    )


def alta_mortgage(slug: str, cover: str, words: str, margin: str | None) -> PageSpec:
    """``margin``: of the rate after five years; None for the loan that is fixed to its end."""
    if margin:
        row = (
            rf"вкупен рок до 240 месеци Период (?:(?!Каматни).)*?{cover} ризико животно "
            rf"осигурување "
        )
        later = Later(
            60,
            least=rf"{row}{PCT_ANY} 6М Еурибор \+ {margin} п\.п\. но не помала од {PCT}",
            formula=f"6-месечен ЕУРИБОР + {margin.removesuffix(',0')} п.п.",
        )
    else:
        row = (
            rf"до 95 месеци Фиксна каматна стапка за целиот период на отплата {cover} ризико "
            rf"животно осигурување "
        )
        later = None
    fees = (ALTA_APPLICATION,)
    if cover == "Без":
        share = rf"{PCT}, минимум 6\.000,00 МКД и максимум 15\.000,00 МКД"
        fees = (*fees, FeeSpec("Провизија (од 6.000 до 15.000 ден.)", share))
    return PageSpec(
        f"mortgage-{slug}",
        "Хипотекарен потрошувачки кредит",
        ALTA + "krediti-obezbedeni-so-hipoteka/nenamenski-krediti-obezbedeni-so-hipoteka/"
        "nenamenski-kredit-so-fiksna-kamata-za-5-godini.nspx",
        rate=row + PCT,
        later=later,
        currency="MKD_EUR",
        term=r"вкупен рок до (\d+) месеци НАДОМЕСТОЦИ" if margin else r"- до (\d+) месеци - вкупен",
        amount_max=r"не повеќе од (\d{3},\d{3})\.00 еур - за ненаменски кредити",
        fees=fees,
        conditions=f"{words}; ненаменски, за рефинансирање или за имот и реновирање; највисокиот "
        "износ е за ненаменски кредит; до 50% од вредноста на имотот",
        facts=(
            r"Провизија за одобрен кредит: 0% од износот на кредитот со ризико животно осигурување",
            r"реновирање на постоечки имот",
            r"ЛТВ показател не поголем од 50%",
        ),
        segment=CONSUMER,
        extra={"secured": True},
    )


ALTA_PAGES = (
    *alta_employees(
        "administration",
        "Потрошувачки кредит за вработени во јавна администрација",
        "paket-za-javna-administracija/paket-za-administracija-za-bitola.nspx",
        "paket-za-javna-administracija/paket-za-administracija.nspx",
        "и за вработени во акционерски друштва и во ПЗУ Аџибадем Систина; со плата во банката или "
        "префрлена во рок од 45 дена",
        amount_max=rf"МАКСИМАЛЕН ИЗНОС: до {NUM},00 МКД вкупна кредитна изложеност",
        facts=(
            r"Вработени во јавна администрација\*, вработени во Акционерски друштва и ПЗУ Аџибадем",
            r"Задолжително префрлување на личниот доход преку Банката",
            r"преку Банката во рок од 45 дена",
        ),
        extra=SALARY,
    ),
    *alta_employees(
        "private-firms",
        "Потрошувачки кредит за вработени во приватни фирми",
        "paket-za-vraboteni-vo-privatni-firmi/kredit-za-vraboteni-vo-privatni-firmi.nspx",
        "paket-za-vraboteni-vo-privatni-firmi.nspx",
        "за вработени повеќе од 12 месеци во фирма што постои најмалку 3 години, не е во загуба "
        "две години по ред, нема блокирана сметка повеќе од 60 дена и не доцни со плати (доволни "
        "се 3 од 5 услови)",
        amount_max=rf"Максимален износ на вкупна изложеност: - до {NUM},00 МКД",
        facts=(
            r"Друштвото да постои најмалку 3 години",
            r"Да нема последователна загуба од работењето за последните 2 години",
            r"во траење повеќе од 60 денови",
            r"Друштвото да нема задоцнување во исплата на плати",
            r"минимум 3 од 5 те пред-услови за одобрување со задолжителен услов бр\.5",
        ),
        extra={"secured": False},
    ),
    PageSpec(
        "pensioners",
        "Потрошувачки кредит за пензионери",
        ALTA_PACKAGES + "kredit-za-penzioneri.nspx",
        rate=rf"до 95 месеци Пакет {PCT_ANY} Кредит {PCT}",
        term=r"РОК НА ВРАЌАЊЕ до (\d+) месеци",
        amount_max=rf"Максимален износ на кредит - до {NUM},00 МКД",
        fees=(
            ALTA_APPLICATION,
            FeeSpec("Провизија", fixed=rf"други банки кредит {NUM},00 МКД"),
        ),
        conditions="Без провизија за рефинансирање; со пакет од картички и дозволено пречекорување "
        "стапката е {package}",
        quoted={"package": rf"до 95 месеци Пакет {PCT} Кредит"},
        facts=(r"КАМАТНА СТАПКА : фиксна за целиот период на отплата",),
        segment=CONSUMER,
        extra={"secured": False},
        **MKD_LIMIT,
    ),
    PageSpec(
        "pensioners-insured",
        "Потрошувачки кредит за пензионери",
        ALTA_PACKAGES + "paket-za-penzioneri.nspx",
        rate=rf"до 120 месеци Пакет {PCT}",
        term=r"РОК НА ВРАЌАЊЕ до (\d+) месеци",
        amount_max=rf"МАКСИМАЛЕН ИЗНОС: до {NUM},00 МКД кредит",
        fees=(
            FeeSpec("Апликација", fixed=r"Трошок за аплицирање на кредит - (1,000),00 МКД"),
            FeeSpec("Провизија", fixed=rf"Провизија за одобрен кредит: {NUM},00 МКД"),
        ),
        conditions="Само во пакет со картички и дозволено пречекорување; со животно осигурување на "
        "трошок на банката; до навршени 80 години; за пензија во банката или префрлена во рок од "
        "45 дена; без провизија за рефинансирање",
        facts=(
            r"единствено доколку се искористат сите наведени производи од пакетот",
            r"целосно покриено од банката за целиот период на отплата",
            r"максимум 80 години на денот на достасување",
            r"или да се префрли преку Банката во рок од 45 дена",
            r"0% - за рефинансирање",
        ),
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
    ),
    alta_other_clients("none", "Без полиса", "Без ризико полиса", "7"),
    alta_other_clients("risk", "Со ризико полиса", "Со ризико полиса", "6"),
    *(
        alta_housing(slug, years, cover, words)
        for slug, cover, words in (
            ("life", "Со", "Со ризико животно осигурување"),
            ("no-life", "Без", "Без ризико животно осигурување"),
        )
        for years in (5, 10)
    ),
    *(
        alta_mortgage(slug, cover, words, margin)
        for slug, cover, words, margin in (
            ("life-fixed", "Со", "Со ризико животно осигурување", None),
            ("no-life-fixed", "Без", "Без ризико животно осигурување", None),
            ("life-240", "Со", "Со ризико животно осигурување", "3,0"),
            ("no-life-240", "Без", "Без ризико животно осигурување", "3,932"),
        )
    ),
)


# --- ТТК банка ---

TTK = "https://www.ttk.com.mk/Web/"
TTK_PATH = "ФИЗИЧКИ_ЛИЦА/Кредити/Кредити_без_ризико_животно_осигурување/"
TTK_EMPLOYEES = (
    "за вработени во државни институции, акционерски друштва и фирми прифатливи за банката"
)
TTK_EMPLOYEES_FACT = (
    r"државни институции, акционерски друштва, приватни фирми прифатливи за Банката"
)
TTK_PENALTY = "Референтна стапка за казнената камата + 8 п.п."
TTK_PENALTY_FACT = (
    r"Референтна (?:каматна )?стапка за пресметување на стапката на казнена камата \+ 8 процентни"
)
TTK_LIMITS = {
    "amount_min": rf"Од {NUM} денари до [\d.]+ денари",
    "amount_max": rf"Од [\d.]+ денари до {NUM} денари",
    "term": r"Рок на отплата Од (\d+) месеци до (\d+) месеци",
}


def ttk_apr(amount: str, months: int) -> Apr:
    """The example of the page: one amount, one term and one rate."""
    example = (
        rf"Износ {re.escape(amount)},00 денари\. "
        rf"Рок на отплата {months} месеци\. .*?"
    )
    return Apr(
        rf"{example}Годишна стапка на вкупни трошоци \(СВТ\) {PCT}",
        f"{amount} ден. на {months} месеци",
        rate=rf"{example}Каматна стапка {PCT}",
    )


def ttk_eco(
    slug: str, product: str, backing: str, margin: str, fees: tuple[FeeSpec, ...], **more
) -> PageSpec:
    section = rf"Кредит обезбеден со {backing}: "
    first = rf"{section}{{}} годишна фиксна каматна стапка во првите две години "
    return PageSpec(
        slug,
        product,
        TTK + quote(TTK_PATH + "ЕКО_кредит.aspx"),
        rate=first.format(PCT),
        later=Later(
            24,
            rate=rf"{first.format(PCT_ANY)}{PCT} \(НРКС \+ {margin}0 процентни поени\)",
            formula=f"НРКС + {margin} п.п.",
        ),
        term=rf"Рок на отплата .{{0,60}}?{section}До (\d+) месеци",
        amount_min=rf"{section}Од {NUM} денари до",
        amount_max=rf"{section}Од [\d.]+ денари до {NUM} денари",
        fees=fees,
        conditions="За енергетска ефикасност на домот, апарати за домаќинство и електрични или "
        f"хибридни возила; со плата или пензија во банката; {TTK_EMPLOYEES}, и за пензионери; со "
        f"ризико животно осигурување нема надомест за одобрување",
        facts=(
            r"Купување на еколошки превозни средства",
            r"кои се приматели на плата преку ТТК Банка",
            r"Пензионери кои се приматели на пензија \(од ПИОМ\) преку ТТК Банка",
            TTK_EMPLOYEES_FACT,
            r"Без надоместок за одобрување за кредит со ризико животно осигурување \(обезбеден со "
            r"меница или хипотека\)",
        ),
        segment=CONSUMER,
        **MKD_LIMIT,
        **more,
    )


TTK_HOUSEHOLD_PAGES = (
    ttk_eco(
        "eco",
        "Еко кредит, со меница (наменски)",
        "меница",
        "4,8",
        (
            FeeSpec("Обработка", fixed=rf"Обработка на барање за кредит - {NUM} денари"),
            FeeSpec(
                "Одобрување (најмалку 2.000 ден.)",
                rf"Надоместок од {PCT} мин\. 2\.000 ден\. за кредит обезбеден со меница",
            ),
        ),
        apr=ttk_apr("200.000", 60),
        extra=SALARY,
    ),
    ttk_eco(
        "eco-mortgage",
        "Еко кредит, со хипотека (наменски)",
        "хипотека",
        "3,9",
        (
            FeeSpec(
                "Обработка",
                fixed=rf"за кредит обезбеден со меница, {NUM} денари, еднократно за кредит "
                r"обезбеден со хипотека",
            ),
            FeeSpec(
                "Одобрување (најмалку 3.000 ден.)",
                rf"Надоместок {PCT} мин\. 3\.000 ден\. за кредит обезбеден со хипотека",
            ),
        ),
        extra=SALARY_SECURED,
    ),
    PageSpec(
        "instant",
        "Инстант потрошувачки кредит (ненаменски)",
        TTK + quote(TTK_PATH + "ИНСТАНТ_кредит_со_електронско_одобрување.aspx"),
        rate=rf"{PCT} годишна фиксна каматна стапка .{{0,30}}?за целиот период на отплата",
        fees=(FeeSpec("Одобрување", fixed=rf"Одобрување на кредитот - {NUM} денари"),),
        conditions="Преку интернет-банката TTK E-bank или M-bank; за вработени со плата во банката "
        f"последните 12 месеци; {TTK_EMPLOYEES}; без жиранти и меница",
        facts=(
            r"ДОСТАПЕН ЗА КОРИСНИЦИТЕ НА ИНТЕРНЕТ БАНКАРСТВО",
            r"приливи по основ на плата во последните 12 месеци",
            TTK_EMPLOYEES_FACT,
            r"Без жиранти\. Без меница",
        ),
        apr=ttk_apr("60.000", 12),
        segment=CONSUMER,
        extra=SALARY,
        **MKD_LIMIT,
        **TTK_LIMITS,
    ),
    PageSpec(
        "invoice",
        "Потрошувачки кредит по фактура (наменски)",
        TTK + quote(TTK_PATH + "Кредит_по_фактура.aspx"),
        rate=rf"Каматна стапка {PCT} годишна променлива каматна стапка",
        rate_type="variable",
        fees=(
            FeeSpec("Одобрување", fixed=rf"Надоместок за одобрување на кредитот - {NUM} денари"),
        ),
        conditions=f"{TTK_PENALTY}; за производи и услуги по фактура; со плата или пензија во "
        "банката или без неа; за вработени во институции и фирми прифатливи за банката; без "
        "жиранти",
        facts=(
            TTK_PENALTY_FACT,
            r"кои примаат/не примаат плата/пензија \(од ПИОМ\) преку ТТК Банка",
            r"претпријатија и институции прифатливи за Банката",
            r"Без жиранти\.",
        ),
        apr=ttk_apr("30.000", 24),
        segment=CONSUMER,
        extra=ANYONE,
        **MKD_LIMIT,
        **TTK_LIMITS,
    ),
    PageSpec(
        "other-clients",
        "Потрошувачки кредит (ненаменски)",
        TTK
        + quote(
            TTK_PATH + "Ненаменски_потрошувачки_кредит_за_неприматели_на_плата/пензија_преку_ТТК_"
            "Банка_АД_Скопје.aspx"
        ),
        rate=rf"Каматна стапка {PCT} годишна променлива каматна стапка",
        rate_type="variable",
        fees=(
            FeeSpec("Обработка", fixed=rf"Обработка на барање за кредит - {NUM} денари"),
            FeeSpec(
                "Одобрување (најмалку 2.000 ден.)",
                rf"Одобрување на кредитот - {PCT} мин\. 2\.000 денари",
            ),
        ),
        conditions=f"{TTK_PENALTY}; без плата и без пензија во банката; {TTK_EMPLOYEES}, и за "
        "пензионери; без жиранти до 300.000 ден.",
        facts=(
            TTK_PENALTY_FACT,
            r"кои не се приматели на плата преку ТТК Банка",
            r"Пензионери кои не се приматели на пензија",
            TTK_EMPLOYEES_FACT,
            r"БЕЗ ЖИРАНТИ за кредити до 300\.000 денари",
        ),
        apr=ttk_apr("150.000", 60),
        segment=CONSUMER,
        extra=ANYONE,
        **MKD_LIMIT,
        **TTK_LIMITS,
    ),
    PageSpec(
        "other-clients",
        "Станбен кредит",
        TTK + quote(TTK_PATH + "СУПЕР_станбен_кредит_5.aspx"),
        rate=rf"{PCT} годишна фиксна каматна стапка за првите три години",
        later=Later(
            36,
            rate=rf"\(II категорија\) {PCT} \(6 месечен ЕУРИБОР",
            least=rf"\+ 6,90 процентни поени,? но не пониска од {PCT}",
            formula="6-месечен ЕУРИБОР + 6,9 п.п.",
        ),
        currency="MKD_EUR",
        term=r"Рок на отплата Од (\d+) месеци до 300 месеци \(до (\d+) месеци",
        amount_min=rf"Од {NUM} евра до [\d.]+ евра во денарска",
        amount_max=rf"Од [\d.]+ евра до {NUM} евра во денарска",
        # The approval fee is a promotion with an end: it stands in ``conditions`` only.
        conditions="Без плата и без пензија во банката; до 360 месеци за прв дом за сопствено "
        "живеење, за другите до 300 месеци; сопствено учество од 10%; надомест за одобрување од "
        "0,5% (најмалку 6.000, најмногу 10.000 ден.) до 31.01.2027; без надомест за обработка и "
        "администрирање",
        facts=(
            r"Неприматели на плата/пензија \(од ПИОМ\) преку ТТК Банка АД Скопје \(II категорија\)",
            r"до 360 месеци за станбен кредит за прво купување/изградба",
            r"Сопствено учество од 10%",
            r"0,50% мин\. 6\.000 денари макс\. 10\.000 денари надоме\w* за одобрување кредит во "
            r"промотивен период до 31\.1\.2027",
            r"БЕЗ НАДОМЕСТОК за обработка на барање за кредит\. БЕЗ НАДОМЕСТОК за администрирање",
        ),
        # No СВТ: 4,48% is for clients with a salary in the bank.
        segment=HOUSING,
        extra=ANYONE_SECURED,
    ),
)

# --- Силк Роуд Банка ---

SRB = "https://www.srb.mk/"


def srb_mortgage(
    slug: str, margin: str, who: str, words: str, extra: dict[str, object]
) -> PageSpec:
    return PageSpec(
        slug,
        "Хипотекарен потрошувачки кредит",
        SRB + "KreditiPotrosuvacki?Cat=KreditiPotrosuvacki_HipPotKred",
        rate=rf"МКД {PCT} \(СВТ [\d,]+%\) ?\*\* - променлива каматна стапка за целиот период на "
        rf"отплата \(НРКС\+{margin.replace(',', '[.,]')}%",
        rate_type="variable",
        term=r"Рок Од (\d+) ?- ?(\d+) месеци",
        amount_min=rf"Минимум ЕУР 5\.000 / МКД {NUM}",
        amount_max=rf"Максимум ЕУР 400\.000 / МКД {NUM}",
        fees=SRB_MORTGAGE_FEES,
        conditions=f"НРКС + {margin} п.п., не пониска од {{least}}; {words}; плус трошоци за "
        "проценка; до 75% од вредноста на имотот",
        quoted={"least": rf"\(НРКС\+{margin.replace(',', '[.,]')}%, минимум {PCT}\)"},
        facts=(
            rf"НРКС\+{margin.replace(',', '[.,]')}%, минимум [\d.]+%\) за {who}",
            r"Надоместоци за проценка на имот",
            r"ЛТВ максимум до 75%",
        ),
        apr=Apr(
            rf"МКД {PCT_ANY} \(СВТ {PCT}\) ?\*\* - променлива каматна стапка за целиот период на "
            rf"отплата \(НРКС\+{margin.replace(',', '[.,]')}%"
        ),
        segment=CONSUMER,
        extra=extra,
        **MKD_LIMIT,
    )


SRB_MORTGAGE_FEES = (
    FeeSpec("Администрирање", fixed=rf"{NUM} МКД за администрирање на кредит"),
    FeeSpec("Апликација", fixed=rf"{NUM} МКД за разгледување и обработка"),
)


def srb_green(slug: str, margin: str, who: str, words: str, extra: dict[str, object]) -> PageSpec:
    column = rf"за {who} на плата\. "
    return PageSpec(
        slug,
        "Зелен еко кредит (наменски)",
        SRB + "KreditiPotrosuvacki?Cat=KreditiPotrosuvacki_ZelenEko",
        rate=rf"{column}{PCT} ?- \({margin}% \+ НРКС",
        rate_type="variable",
        term=r"Рок (\d+) - (\d+) месеци",
        amount_min=rf"Износ на кредит МКД {NUM} -",
        amount_max=rf"Износ на кредит МКД [\d.]+ - {NUM}",
        fees=(FeeSpec("Апликација", fixed=r"до 31\.12\.2026 (\d+) МКД за апликација"),),
        conditions=f"НРКС + {margin} п.п., не пониска од {{least}}; {words}; за енергетска "
        "ефикасност и обновливи извори; страницата не кажува дали има надомест за исплата по "
        "31.12.2026",
        quoted={"least": rf"\({margin}% \+ НРКС, минимум {PCT}\)"},
        facts=(r"проекти за користење на обновливи извори на енергија",),
        apr=Apr(rf"{margin}% \+ НРКС, минимум {PCT_ANY}\) \(СВТ {PCT}\)"),
        segment=CONSUMER,
        extra=extra,
        **MKD_LIMIT,
    )


SRB_HOUSING = {
    "product": "Станбен кредит",
    "currency": "MKD_EUR",
    "amount_currency": "MKD",
    "amount_min": r"Минимален износ ЕУР 5\.000/МКД (\d{3}[.,]\d{3})",
    "amount_max": rf"Максимален ЕУР 400\.000/МКД {NUM}",
    "segment": HOUSING,
}
SRB_ADMINISTRATION = FeeSpec(
    "Администрирање", fixed=rf"{NUM},00 денари (?:- )?за администрирање на кредит"
)

SILK_ROAD_PAGES = (
    srb_mortgage(
        "mortgage",
        "4,38",
        "клиенти кои примаат плата преку Силк Роуд Банка",
        "за вработени со плата во банката",
        SALARY_SECURED,
    ),
    srb_mortgage(
        "mortgage-other-clients",
        "4,93",
        "останати клиенти",
        "за клиенти без плата во банката",
        ANYONE_SECURED,
    ),
    srb_green("green", "4,79", "приматели", "за вработени со плата во банката", SALARY),
    srb_green(
        "green-other-clients", "5,29", "неприматели", "за клиенти без плата во банката", ANYONE
    ),
    PageSpec(
        slug="new-clients",
        url=SRB + "KreditiStanben",
        rate=rf"нема платежна сметка во Силк Роуд Банка АД Скопје ЕУР {PCT} - фиксна каматна "
        r"стапка за првите 10 години",
        later=Later(
            120,
            rate=rf"ЕУР {PCT} - варијабилна за останатиот период \(6 мес\.ЕУРИБОР\* \+ 4[.,]338%",
            least=rf"\(6 мес\.ЕУРИБОР\* \+ 4[.,]338%, минимум {PCT}\)",
            formula="6-месечен ЕУРИБОР + 4,338 п.п.",
        ),
        term=r"Од (\d+) до 300\* месеци/од 5 до 25 години \*По исклучок, максимум (\d+) месеци",
        fees=(
            SRB_ADMINISTRATION,
            FeeSpec("Апликација", fixed=rf"{NUM},00 денари - апликативен надоместок"),
        ),
        conditions="За нови клиенти без платежна сметка во банката; до 360 месеци за прв дом за "
        "сопствено живеење, за другите до 300 месеци; сопствено учество од 10%; плус трошоци за "
        "проценка",
        facts=(
            r"За нов клиент што нема платежна сметка",
            r"за прво купување/изградба на семејна куќа/стан",
            r"Сопствено учество Почнувајќи од 10%",
            r"Трошоци за процена",
        ),
        extra=ANYONE_SECURED,
        **SRB_HOUSING,
    ),
    PageSpec(
        slug="no-life",
        url=SRB + "KreditiStanben?Cat=KreditiStanben_Part2",
        rate=rf"За приматели на плата во Банката ЕУР {PCT} - фиксна каматна стапка за првите 10 "
        r"години без полиса",
        later=Later(
            120,
            least=rf"6 месечен ЕУРИБОР\* \+ 3[.,]404%, минимум {PCT} - варијабилна",
            formula="6-месечен ЕУРИБОР + 3,404 п.п.",
        ),
        term=r"Рок Од (\d+) до (\d+) месеци/од 5 до 30 години",
        fees=(
            SRB_ADMINISTRATION,
            FeeSpec("Апликација", fixed=rf"{NUM},00 денари за разгледување и обработка"),
        ),
        conditions="Без животно осигурување; за вработени со плата во банката; сопствено учество "
        "од 10%",
        facts=(r"Сопствено учество Почнувајќи од 10%",),
        extra=SALARY_SECURED,
        **SRB_HOUSING,
    ),
)

# --- Шпаркасе банка ---

SPARKASSE_PAGES = (
    PageSpec(
        "youth",
        "Потрошувачки кредит за млади (наменски)",  # the page gives no ages
        "https://www.sparkasse.mk/mk/private-clients/krediti/nenamenski-krediti1/"
        "vibe-on-namenski-kredit-za-mladi",
        rate=rf"Фиксна каматна стапка {PCT} за целиот период на отплата",
        term=r"Рок на отплата до (\d+) месеци",
        amount_min=rf"Максимален износ: {NUM} мкд - ",
        amount_max=rf"Максимален износ на кредит до {NUM} МКД",
        fees=(FeeSpec("Проверка во Кредитно биро", fixed=rf"МКБ: {NUM} МКД"),),
        conditions="По фактура: ИТ-опрема, возачки испит, образование, Work & Travel, апсолвентска "
        "екскурзија, тротинет или велосипед; без административен трошок и без трошок за апликација",
        facts=(
            r"IT Опрема Полагање на возачки испит Образование, дообразување",
            r"Work&Travel програми Апсолвентски екскурзии За купување на тротинет и велосипед",
            r"Административен трошок: 0 МКД",
            r"Трошок за апликација: 0 МКД",
        ),
        apr=Apr(
            rf"вклучено кредитно животно осигурување, СВТ изнесува {PCT}",
            "500.000 ден. на 60 месеци, со животно осигурување",
            rate=r"во износ од 500\.000 МКД и со рок на отплата од 60 месеци со фиксна каматна "
            rf"стапка {PCT}",
        ),
        segment=CONSUMER,
        extra={"secured": False},
        **MKD_LIMIT,
    ),
)


def household_sources() -> list[LoanPages]:
    return [
        LoanPages.households("komercijalna", "Комерцијална банка", KOMERCIJALNA_PAGES),
        LoanPages.households("nlb", "НЛБ банка", NLB_PAGES),
        LoanPages.households("halk", "Халкбанк", HALK_PAGES),
        LoanPages.households("ckb", "Централна кооперативна банка", CKB_PAGES),
        LoanPages.households("prokredit", "ПроКредит банка", PROKREDIT_PAGES),
        LoanPages.households("stopanska", "Стопанска банка", STOPANSKA_PAGES),
        LoanPages.households("alta", "АЛТА банка", ALTA_PAGES),
        # ttk.com.mk and srb.mk answer a computer in North Macedonia, but not GitHub's servers.
        LoanPages.households("ttk", "ТТК банка", TTK_HOUSEHOLD_PAGES, runs_on="local"),
        LoanPages.households("silk-road", "Силк Роуд Банка", SILK_ROAD_PAGES, runs_on="local"),
        LoanPages.households("sparkasse", "Шпаркасе банка", SPARKASSE_PAGES),
    ]
