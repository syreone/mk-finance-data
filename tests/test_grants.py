from datetime import date

import httpx
import pytest

from importers.vrska_grants import from_checkout, from_url, status_on, to_grant
from mkfin.http import SourceError

TODAY = date(2026, 12, 24)


@pytest.fixture
def programme():
    """The shape of врска's grant files, with invented values."""
    return {
        "id": "primer",
        "title_mk": "Пример – грант за опрема",
        "administrator": {"name_mk": "Институција", "short": "И", "url": "https://example.mk/"},
        "eligibility_mk": ["Мали претпријатија"],
        "calls": [
            {
                "year": 2027,
                "opens": "2026-12-01",
                "closes": "2027-01-10",
                "deadline_type": "fixed",
                "url": "https://example.mk/povik",
                "amount": {"max": {"value": 600000, "unit": "MKD"}, "text_mk": "до 600.000 ден."},
            }
        ],
        "sources": [{"url": "https://example.mk/povik"}, {"url": "https://example.mk/vest"}],
        "last_verified": "2026-12-12",
    }


def test_mapping(programme):
    grant = to_grant(programme, TODAY)
    assert (grant.programme, grant.provider) == ("Пример – грант за опрема", "Институција")
    assert (grant.amount_max_mkd, grant.amount_max_eur) == (600_000, None)
    assert (grant.status, grant.deadline) == ("open", date(2027, 1, 10))
    assert [str(u) for u in grant.source_urls] == [
        "https://example.mk/povik",
        "https://example.mk/vest",
    ]
    assert "врска" in grant.credit


@pytest.mark.parametrize(
    ("call", "extra", "expected"),
    [
        ({}, {}, "open"),
        ({"opens": "2026-12-28"}, {}, "announced"),
        ({"closes": "2026-12-23"}, {}, "closed"),
        ({"closes": "2026-12-23"}, {"next_expected": {}}, "expected"),
        ({"closes": "2026-12-24"}, {}, "open"),
        ({"deadline_type": "rolling", "closes": None}, {}, "open"),
        ({"deadline_type": "announced"}, {}, "announced"),
        ({"deadline_type": "unknown", "closes": None}, {}, "unknown"),
        ({"status_override": "closed"}, {}, "closed"),
    ],
)
def test_status(programme, call, extra, expected):
    programme["calls"][0] |= call
    assert status_on(programme | extra, TODAY) == expected


def test_an_amount_that_is_not_known(programme):
    programme["calls"][0]["amount"] = {"text_mk": "непознато"}
    grant = to_grant(programme, TODAY)
    assert (grant.amount, grant.amount_max_mkd, grant.amount_max_eur) == ("непознато", None, None)


def test_from_the_public_file(programme, make_fetcher):
    good = make_fetcher(lambda r: httpx.Response(200, json={"programmes": [programme]}))
    assert from_url("https://vrska.mk/data/grantovi.json", good) == [programme]
    bad = make_fetcher(lambda r: httpx.Response(200, text="<html>"))
    with pytest.raises(SourceError):
        from_url("https://vrska.mk/data/grantovi.json", bad)


def test_a_missing_checkout(tmp_path):
    with pytest.raises(SourceError, match="no grants"):
        from_checkout(tmp_path)
