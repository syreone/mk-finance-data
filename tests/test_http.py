import httpx
import pytest

from mkfin import USER_AGENT
from mkfin.http import SourceError


def site(robots: httpx.Response, log: list, page=lambda n: httpx.Response(200, text="page")):
    def handler(request: httpx.Request) -> httpx.Response:
        log.append((request.url.path, request.headers["user-agent"]))
        if request.url.path == "/robots.txt":
            return robots
        return page(sum(path != "/robots.txt" for path, _ in log))

    return handler


def test_names_the_project_and_asks_for_a_page_once(make_fetcher):
    log = []
    fetcher = make_fetcher(site(httpx.Response(404), log))
    assert fetcher.get("https://bank.mk/a") == fetcher.get("https://bank.mk/a") == b"page"
    assert log == [("/robots.txt", USER_AGENT), ("/a", USER_AGENT)]


def test_robots_rules_are_followed(make_fetcher):
    robots = httpx.Response(200, text="\ufeffUser-agent: *\nDisallow: /bin/\n")
    fetcher = make_fetcher(site(robots, []))
    assert fetcher.get("https://bank.mk/loans") == b"page"
    with pytest.raises(SourceError, match=r"robots\.txt"):
        fetcher.get("https://bank.mk/bin/x")


def test_an_html_answer_is_not_a_robots_file(make_fetcher):
    robots = httpx.Response(200, text="\r\n<!DOCTYPE html><p>Disallow: /</p>")
    assert make_fetcher(site(robots, [])).get("https://bank.mk/a") == b"page"


def test_a_forbidden_robots_file_closes_the_site(make_fetcher):
    with pytest.raises(SourceError, match=r"robots\.txt"):
        make_fetcher(site(httpx.Response(403), [])).get("https://bank.mk/a")


def test_retries_then_succeeds(make_fetcher):
    log = []
    flaky = site(httpx.Response(404), log, lambda n: httpx.Response(503 if n < 3 else 200))
    make_fetcher(flaky).get("https://bank.mk/a")
    assert len(log) == 4


def test_gives_up_after_the_last_retry(make_fetcher):
    down = site(httpx.Response(404), [], lambda n: httpx.Response(503))
    with pytest.raises(SourceError, match="after 3 attempts"):
        make_fetcher(down).get("https://bank.mk/a")


def test_a_missing_page_is_not_retried(make_fetcher):
    log = []
    gone = site(httpx.Response(404), log, lambda n: httpx.Response(404))
    with pytest.raises(SourceError, match="HTTP 404"):
        make_fetcher(gone).get("https://bank.mk/a")
    assert len(log) == 2


def test_once_a_day_uses_the_saved_answer(make_fetcher, tmp_path):
    log = []
    page = site(httpx.Response(404), log)
    for _ in range(2):
        fetcher = make_fetcher(page, snapshot_dir=tmp_path, once_a_day=True)
        assert fetcher.get("https://nbrm.mk/a") == b"page"
    assert [path for path, _ in log] == ["/robots.txt", "/a"]
    make_fetcher(page, snapshot_dir=tmp_path).get("https://nbrm.mk/a")
    assert len(log) == 4


def test_once_a_day_does_not_repeat_a_failed_request(make_fetcher, tmp_path):
    log = []
    down = site(httpx.Response(404), log, lambda n: httpx.Response(503))
    with pytest.raises(SourceError, match="after 1 attempts"):
        make_fetcher(down, snapshot_dir=tmp_path, once_a_day=True).get("https://nbrm.mk/a")
    assert len(log) == 2
