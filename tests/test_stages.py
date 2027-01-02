import pytest

from mkfin import apr
from mkfin.stages import parse_stages

TTK_10 = (
    "СУПЕР СТАНБЕН со ризико животно осигурување; 3,30% фиксна во првите 10 години, 5,096% "
    "(6м ЕУРИБОР + 2,50 процентни поени, не пониска од 4,70%) годишна, променлива по истекот на "
    "првите 10 години."
)
TTK_5 = (
    "СУПЕР СТАНБЕН со ризико животно осигурување; 2,90% фиксна во првите 5 години; 4,896% "
    "(6м ЕУРИБОР + 2,30 процентни поени, не пониска од 4,50%) годишна, променлива по истекот на "
    "првите 5 години."
)
TTK_GREEN = (
    "ЗЕЛЕН КРЕДИТ со 30% грант обезбеден со меница; 5,30% фиксна во првите 3 години, односно "
    "6,90% фиксна каматна стапка во останатиот период од отплатата."
)
SILK = (
    "*8,00% фиксна непроменлива за првите пет години *8,50% (6 месечен Еурибор + 4,976% минимум "
    "8,50%)* променлива за останатиот период"
)
HALK = (
    "Почнувајќи од 5% до 5,4% фиксна каматна стапка за првите 5 години, Варијабилна каматна стапка "
    "дефинирана како : 1,15пп + референтната стапка која во моментов изнесува 4,25% (5,4% "
    "номинална годишна), не пониско од 6,5% за остатокот од периодот. Кредитна способност до 50%"
)
PROCREDIT = "после 5та година 3,7 pp + 6m. EURIBOR, мин. 4,95%"
NLB_TWO = (
    "фиксна камата за првите 120 м. со животно осигурување: 3,7% фиксна камата за првите 60 м.: "
    "3,45% За сите типови: После 120 или 60 месеци, варијабилна за остатокот: 3,6 п.п. + НРКС"
)


@pytest.mark.parametrize(
    ("text", "rate", "months", "later", "status"),
    [
        (TTK_10, 3.3, 120, 5.096, "stated"),
        (TTK_5, 2.9, 60, 4.896, "stated"),
        (TTK_GREEN, 5.3, 36, 6.9, "stated"),
        (SILK, 8.0, 60, 8.5, "stated"),
        (HALK, 5.0, 60, 6.5, "stated"),  # 5.4% today, but never below 6.5%
        ("Со животно осигурување. Потоа променлива 5.65%.", 3.2, None, 5.65, "stated"),
        (PROCREDIT, 3.65, 60, 4.95, "minimum"),
        (
            "6 месечен ЕУРИБОР* + 4,404%, минимум 7,00% - варијабилна за останатиот период",
            4.5,
            None,
            7.0,
            "minimum",
        ),
        # A margin over an index is not a rate, however it is written.
        (
            "за првите 60м. После 60 месеци, варијабилна: 5,5 п.п. + 6 м. ЕУРИБОР",
            7.2,
            60,
            None,
            "not_parsed",
        ),
        (
            "3,65% фиксна за првите 5 години - потоа 3,7% + 6 месечен еурибор",
            3.65,
            60,
            None,
            "not_parsed",
        ),
        (NLB_TWO, 3.9, None, None, "not_parsed"),  # several loans in one text
        (TTK_10, 3.2, None, None, "not_parsed"),  # the text is about another rate
        ("Учество: минимум 25%, хипотека до 75% од вредноста", 3.75, None, None, "not_parsed"),
        ("8,50% (НРКС+5.85%, минимум 8,50) – за неприматели", 6.5, None, None, "not_parsed"),
        (None, 3.0, None, None, "not_parsed"),
    ],
)
def test_stages(text, rate, months, later, status):
    found = parse_stages(text, rate)
    assert (found.fixed_months, found.later_rate, found.status) == (months, later, status)


@pytest.mark.parametrize(
    ("text", "rate", "published", "expected"),
    [(TTK_10, 3.3, 3.35, 4.06), (TTK_5, 2.9, 3.43, 4.26)],
)
def test_ttk_housing(make_offer, text, rate, published, expected):
    # The bank's own page gives the same СВТ: 4.06% and 4.26%.
    offer = apr.checked(
        make_offer(
            rate=rate,
            rate_type="combined",
            term_max_months=360,
            conditions=text,
            apr_published=published,
        )
    )
    assert (offer.apr_estimate.value, offer.apr_estimate.basis) == (expected, "both_rates")
    assert offer.apr_published == published and offer.apr_published_too_low is True
    assert apr.shown(offer) == expected


@pytest.mark.parametrize(
    ("published", "flag"), [(3.95, True), (3.96, False), (4.06, False), (5, False), (None, None)]
)
def test_the_flag_starts_above_a_tenth(make_offer, published, flag):
    offer = make_offer(
        rate=3.3,
        rate_type="combined",
        term_max_months=360,
        conditions=TTK_10,
        apr_published=published,
    )
    assert apr.checked(offer).apr_published_too_low is flag


def test_a_minimum_can_only_prove_a_value_too_low(make_offer):
    loan = {
        "rate": 3.65,
        "rate_type": "combined",
        "term_max_months": 300,
        "conditions": PROCREDIT,
    }
    low = apr.checked(make_offer(**loan, apr_published=3.88))
    assert low.apr_estimate.basis == "minimum_later_rate"
    assert low.apr_published_too_low is True
    assert apr.checked(make_offer(**loan, apr_published=5)).apr_published_too_low is None


def test_a_loan_that_cannot_be_read_says_so(make_offer):
    offer = apr.checked(make_offer(rate_type="combined", conditions="Хипотека", apr_published=4.5))
    assert (offer.rate_later, offer.rate_later_status) == (None, "not_parsed")
    assert offer.apr_estimate is None and offer.apr_published_too_low is None
    assert apr.shown(offer) == 4.5


def test_a_fixed_loan_with_a_second_rate(make_offer):
    loan = {"rate": 5.3, "term_max_months": 95, "conditions": TTK_GREEN, "apr_published": 6.66}
    offer = apr.checked(make_offer(**loan))
    assert offer.rate_type == "fixed" and offer.rate_later == 6.9
    assert offer.apr_estimate.basis == "both_rates"
    assert offer.apr_estimate.value > 5.43  # what one rate for the whole term would give
    # The second rate is there but not readable: no estimate at all.
    loan["conditions"] = "5,30% фиксна во првите 3 години, потоа според одлука на банката"
    unread = apr.checked(make_offer(**loan))
    assert unread.apr_estimate is None and unread.rate_later_status == "not_parsed"


def test_another_price_for_other_clients_is_not_a_second_stage(make_offer):
    offer = apr.checked(
        make_offer(rate=4.9, conditions="Каматна стапка за неприматели на плата изнесува 6.9%")
    )
    assert offer.rate_later_status is None and offer.apr_estimate.basis == "rate"


def test_an_example_is_checked_with_its_own_term(make_offer):
    """ТТК's eco loan: 6,49 % is right for 60 months, and our value for 95 months is higher."""
    stages = "4,7% фиксна за првите 2 години, потоа 7,45% променлива"
    loan = dict(
        kind="loan",
        segment="consumer",
        rate=4.7,
        rate_type="combined",
        term_max_months=95,
        apr_published=6.49,
        fees=[{"name": "Одобрување", "percent": 1.3, "period": "one_off"}],
    )
    shown = apr.checked(make_offer(**loan, conditions=stages))
    assert shown.apr_estimate.value == 6.73 and shown.apr_published_too_low is True
    example = f"{stages}; СВТ 6,49% е за 200.000 ден. на 60 месеци"
    offer = apr.checked(make_offer(**loan, conditions=example))
    assert offer.apr_estimate == shown.apr_estimate  # the published estimate keeps its term
    assert offer.apr_published_too_low is False
    long = f"{stages}; СВТ 6,49% е за 200.000 ден. на 95 месеци"
    assert apr.checked(make_offer(**loan, conditions=long)).apr_published_too_low is True
