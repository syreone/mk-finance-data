"""Ways to turn a bank's page into one line of text.

Most pages are plain HTML. Some sites ship their content as HTML inside a script, and some keep
the rate only in a PDF price list that a page links to.
"""

from __future__ import annotations

import html
import io
import json
import re
from collections.abc import Callable
from datetime import date, datetime
from functools import lru_cache, partial
from urllib.parse import unquote, urljoin, urlsplit

import pdfplumber
from pdfplumber.page import Page
from pdfplumber.utils.exceptions import PdfminerException
from selectolax.lexbor import LexborHTMLParser

from mkfin.http import Fetcher, SourceError
from mkfin.sources.base import collapse, html_text

#: How a page is read: (fetcher, address) -> text
Reader = Callable[[Fetcher, str], str]


def _markups(content: bytes) -> list[str]:
    """The page, and the HTML that some sites ship inside a script as an escaped string."""
    source = content.decode("utf-8", errors="replace")
    found = [source]
    for script in LexborHTMLParser(source).css("script"):
        code = script.text()
        if "<\\/" in code:
            markup = code.replace("\\/", "/").replace("\\n", " ").replace("\\t", " ")
            found.append(f"<body>{markup}</body>")
    return found


def page_text(content: bytes) -> str:
    """Page text, including the HTML inside scripts."""
    return " ".join(html_text(markup.encode()) for markup in _markups(content))


def _links(page: str, label: str, fetcher: Fetcher) -> list[tuple[re.Match[str], str]]:
    """Every link on ``page`` whose whole text fits the regex ``label``, with its address."""
    return [
        (match, urljoin(page, link.attributes["href"]))
        for markup in _markups(fetcher.get(page))
        for link in LexborHTMLParser(markup).css("a[href]")
        if (match := re.fullmatch(label, collapse(link.text())))
    ]


def _cells(page: Page) -> str:
    """Every cell of the tables, row by row, apart even where their texts overlap in print."""
    rows = [row for table in page.extract_tables() for row in table]
    return " | ".join(cell for row in rows for cell in row if cell is not None) + " |"


@lru_cache(maxsize=8)  # several offers can come from one price list
def _pdf_text(content: bytes, read: Callable[[Page], str] = Page.extract_text) -> str:
    try:
        with pdfplumber.open(io.BytesIO(content)) as document:
            return collapse(" ".join(read(p) for p in document.pages))
    except (PdfminerException, ValueError) as error:
        raise SourceError(f"the rate list cannot be read: {error}") from error


def rate_list_text(page: str, label: str, fetcher: Fetcher) -> str:
    """Text of the PDF that ``page`` links to under ``label`` (its address changes monthly)."""
    links = _links(page, re.escape(label), fetcher)
    if not links:
        raise SourceError(f"no link „{label}“ on {page}")
    return _pdf_text(fetcher.get(links[0][1]))


def _day(text: str) -> date:
    return datetime.strptime(text, "%d.%m.%Y").date()


def _price_list(label: str, cover: str, fetcher: Fetcher, url: str) -> str:
    dated = [(match[1], link) for match, link in _links(url, label, fetcher)]
    in_force = [(day, link) for day, link in dated if _day(day) <= date.today()]
    if not in_force:
        raise SourceError(f"no price list in force on {url}")
    day, link = max(in_force, key=lambda item: _day(item[0]))
    text = _pdf_text(fetcher.get(link))
    if cover.format(day) not in text:
        raise SourceError(f"{link} does not say „{cover.format(day)}“, as its link does")
    return text


def price_list(label: str, cover: str) -> Reader:
    """Reads the newest PDF in force where a page keeps the older ones online too.

    ``label`` is a regex of the link text with one group, the date. The PDF must repeat that date
    in the words of ``cover``, because links on such pages have pointed to the wrong file.
    """
    return partial(_price_list, label, cover)


def _linked_table(label: str, fetcher: Fetcher, url: str) -> str:
    links = {unquote(link): link for _, link in _links(url, label, fetcher)}
    if len(links) != 1:
        raise SourceError(f"{len(links)} files instead of one under „{label}“ on {url}")
    return _pdf_text(fetcher.get(*links.values()), _cells)


def linked_table(label: str) -> Reader:
    """Reads the cells of the PDF that a page links to, as „cell | cell |“.

    ``label`` is a regex of the link text, because the name of the file changes with each issue.
    If the page links to two issues, none is read: nothing says which one is in force.
    """
    return partial(_linked_table, label)


def plain(fetcher: Fetcher, url: str) -> str:
    return html_text(fetcher.get(url))


def scripted(fetcher: Fetcher, url: str) -> str:
    return page_text(fetcher.get(url))


#: kb.mk ships each article in a script, in three languages: Title:"…",Intro:…,Content:'…',TitleEn:
_ARTICLE = re.compile(
    r"""Title:"((?:[^"\\]|\\.)*)",Intro:.*?,Content:(["'])(.*?)(?<!\\)\2,TitleEn:""", re.DOTALL
)
#: A rate that the page itself fills in later: <span class="… 4_200_1_1_807_Fixed_NominalInterest">
_BLANK = re.compile(r'<span class="templateInline\w* (\w+)"[^>]*>[^<]*</span>')
_ESCAPES = {"n": " ", "t": " ", "r": " "}


def articles(fetcher: Fetcher, url: str) -> str:
    """The Macedonian articles of a kb.mk page, each after „§ its title:“.

    The page loads some of its rates from a public list and writes them into marked places. They
    are put there here too; a place without a value stays empty, so its loan is not read.
    """
    source = fetcher.get(url).decode("utf-8", errors="replace")
    found = [
        (title, re.sub(r"\\(.)", lambda m: _ESCAPES.get(m[1], m[1]), content))
        for script in LexborHTMLParser(source).css("script")
        for title, _, content in _ARTICLE.findall(script.text())
    ]
    blanks = any(_BLANK.search(body) for _, body in found)
    values = _templates(fetcher, url) if blanks else {}
    return collapse(
        " ".join(
            f"§ {title}: {html_text(f'<body>{_fill(body, values)}</body>'.encode())}"
            for title, body in found
        )
    )


def _fill(body: str, values: dict[str, str]) -> str:
    return _BLANK.sub(lambda m: html.escape(values.get(m[1], "")), body)


def _templates(fetcher: Fetcher, url: str) -> dict[str, str]:
    site = "{0.scheme}://{0.netloc}".format(urlsplit(url))
    rows = json.loads(fetcher.get(f"{site}/Services/Templates.asmx/GetTemplates?group=4"))
    return {row["title"]: row["value"] or "" for row in rows}
