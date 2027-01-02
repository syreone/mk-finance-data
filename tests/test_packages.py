"""ПроКредит's consumer packages: loans from the PDF that the page links to."""

from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from conftest import answer

from mkfin import pipeline
from mkfin.build import split_by_age
from mkfin.pipeline import Reading
from mkfin.promotions import last_day
from mkfin.sources import pages
from mkfin.sources.household_pages import household_sources

NOW = datetime(2027, 1, 2, 12, tzinfo=UTC)
SOURCE = next(s for s in household_sources() if s.id == "prokredit-household-loans")
PAGE = "https://www.pcb.mk/potroshuvacki-kredit.nspx"
IDS = [f"prokredit-loan-consumer-package-{n}" for n in (1, 2, 3)]


@pytest.fixture
def read(make_fetcher, monkeypatch):
    """Read the bank with some words of the PDF, or of the page, replaced."""
    original = pages._pdf_text

    def once(now=NOW, pdf=(), page=()):
        def edited(text, edits):
            for old, new in edits:
                assert old in text
                text = text.replace(old, new)
            return text

        def handler(request: httpx.Request) -> httpx.Response:
            response = answer(request)
            if str(request.url) == PAGE:
                return httpx.Response(200, text=edited(response.text, page))
            return response

        monkeypatch.setattr(pages, "_pdf_text", lambda *args: edited(original(*args), pdf))
        return SOURCE.collect(make_fetcher(handler), now)

    return once


def packages(result):
    found = {o.id: o for o in result.offers}
    return [found[i] for i in IDS]


def test_the_packages(read):
    first, second, third = packages(read())
    assert [(o.rate, o.amount_min, o.amount_max) for o in (first, second, third)] == [
        (5.7, 300_001, 1_500_000),
        (6.4, 300_001, 1_500_000),
        (7.2, None, 1_500_000),
    ]
    for offer in (first, second, third):
        assert (offer.rate_type, offer.term_max_months, offer.currency) == ("fixed", 95, "MKD")
        assert offer.salary_in_bank and offer.apr_published is None
        assert last_day(offer) == date(2027, 1, 31)
        assert offer.conditions.endswith("; во промотивен период до 31.01.2027")
    assert "од најмалку 50.000 ден." in first.product  # the PDF: "плата => 50.000мкд"
    assert "од 30.001 до 50.000 ден." in second.product
    assert "до 30.000 ден. или за износ до 300.000 ден." in third.product
    assert "точно 300.000 ден. го вбројуваме тука" in third.conditions


def test_a_new_issue_waits_for_review(store, read):
    """New rates and the new day arrive together. Until a person merges them, nothing moves."""

    def run(result, now, accept=False):
        reading = Reading(
            started_at=now,
            offers=result.offers,
            unread=result.unread,
            answered=[(SOURCE.id, "prokredit")],
        )
        reading = pipeline.validate(store, reading, now)
        diff = pipeline.difference(store, reading)
        pipeline.apply(store, reading, accept_changes=accept)
        return diff

    def published():
        return [
            (o.rate, last_day(o)) for o in sorted(store.offers(), key=lambda o: o.id) if o.id in IDS
        ]

    run(read(), NOW, accept=True)
    before = published()
    assert before == [(rate, date(2027, 1, 31)) for rate in (5.7, 6.4, 7.2)]

    later = NOW + timedelta(days=30)  # 1 February
    new_day = ("31.01.2027", "28.02.2027")
    diff = run(read(later, pdf=[new_day, ("5,7%", "5,9%")]), later)
    assert sorted(new.id for _, new in diff.changed) == IDS
    assert published() == before
    assert not {o.id for o in split_by_age(store.offers(), later)[0]} & set(IDS)

    run(read(later, pdf=[new_day, ("5,7%", "5,9%")]), later, accept=True)
    assert published() == [(rate, date(2027, 2, 28)) for rate in (5.9, 6.4, 7.2)]

    diff = run(read(later, pdf=[new_day, ("5,7%", "6,1%")]), later)  # only a new rate
    assert [(old.rate, new.rate) for old, new in diff.changed] == [(5.9, 6.1)]


@pytest.mark.parametrize(
    ("edits", "lost"),
    [
        # Another range of salaries, or other terms, is another loan: the description is ours.
        ({"pdf": [("=> 50.000", "=> 60.000")]}, IDS[:1]),
        ({"pdf": [("до 50.000 мкд", "до 60.000 мкд")]}, IDS[1:2]),
        ({"pdf": [("Мин 300.001", "Мин 400.001")]}, IDS),
        ({"pdf": [("под 300.000 денари", "под 400.000 денари")]}, IDS[2:]),
        # The columns in another order.
        ({"pdf": [("за примател на плата | Фиксна", "| Фиксна")]}, IDS),
        ({"pdf": [("со важност до 31.01.2027", "")]}, IDS),
        ({"pdf": [("31.01.2027", "31.02.2027")]}, IDS),
        # The page links to two issues, or to none.
        ({"page": [("Promotivni%20Potroshuvacki paketi so vaznost do 31.01", "28.02")]}, IDS),
        ({"page": [("линк.<", "тука<")]}, IDS),
    ],
)
def test_a_list_that_cannot_be_trusted(read, edits, lost):
    result = read(**edits)
    assert sorted(result.unread) == lost
    assert len(result.offers) == len(SOURCE.pages) - len(lost)
