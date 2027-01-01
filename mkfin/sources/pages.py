"""Ways to turn a bank's page into one line of text.

Most pages are plain HTML. Some sites ship their content as HTML inside a script, and some keep
the rate only in a PDF price list that a page links to.
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from datetime import date, datetime
from functools import lru_cache, partial
from urllib.parse import urljoin

import pdfplumber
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


@lru_cache(maxsize=8)  # several offers can come from one price list
def _pdf_text(content: bytes) -> str:
    try:
        with pdfplumber.open(io.BytesIO(content)) as document:
            return collapse(" ".join(p.extract_text() for p in document.pages))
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


def plain(fetcher: Fetcher, url: str) -> str:
    return html_text(fetcher.get(url))


def scripted(fetcher: Fetcher, url: str) -> str:
    return page_text(fetcher.get(url))
