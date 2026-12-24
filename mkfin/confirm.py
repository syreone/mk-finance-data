"""Check what НБРМ's portal says against the bank's own page.

The portal's copy of a bank's table can be months old while the bank has already
moved its rates, and nothing in the portal shows it. So a portal offer counts only
if the page it links to shows the same rate. One that is not confirmed is reported
and, like any rejected value, changes nothing: a new offer is not published, and a
published one keeps its last date until it goes stale.
"""

from __future__ import annotations

import io
import re
from collections import defaultdict
from collections.abc import Callable
from urllib.parse import urldefrag, urljoin, urlsplit

import pdfplumber
from pdfplumber.utils.exceptions import PdfminerException
from selectolax.lexbor import LexborHTMLParser

from mkfin.http import Fetcher, SourceError
from mkfin.models import Offer
from mkfin.sources.base import collapse, html_text
from mkfin.sources.nbrm_portal import SITE

TERMS = "the institution's terms do not allow an automated comparison with its site"
#: Institutions that only a person can compare, and why.
BY_HAND = {
    "alta": "the bank's site only links a table from December 2025",
    "fulm": TERMS,
    "moznosti": TERMS,
    "univerzalna": TERMS,
}
#: Banks whose product pages only point to a PDF rate list: (page, text of the link to it).
RATE_LISTS = {
    ("stopanska", "deposit"): (
        "https://www.stb.com.mk/naselenie/za-bankata/kamatni-stapki/",
        "Листа на каматни стапки",
    ),
}


def page_text(content: bytes) -> str:
    """Page text, including the HTML that some sites ship inside a script as an escaped string."""
    parts = [html_text(content)]
    source = content.decode("utf-8", errors="replace")
    for script in LexborHTMLParser(source).css("script"):
        code = script.text()
        if "<\\/" in code:
            markup = code.replace("\\/", "/").replace("\\n", " ").replace("\\t", " ")
            parts.append(html_text(f"<body>{markup}</body>".encode()))
    return " ".join(parts)


def rate_list_text(page: str, label: str, fetcher: Fetcher) -> str:
    """Text of the PDF that ``page`` links to under ``label`` (its address changes monthly)."""
    tree = LexborHTMLParser(fetcher.get(page).decode("utf-8", errors="replace"))
    link = next((a for a in tree.css("a[href]") if collapse(a.text()) == label), None)
    if link is None:
        raise SourceError(f"no link „{label}“ on {page}")
    pdf = fetcher.get(urljoin(page, link.attributes["href"]))
    try:
        with pdfplumber.open(io.BytesIO(pdf)) as document:
            return collapse(" ".join(p.extract_text() for p in document.pages))
    except (PdfminerException, ValueError) as error:
        raise SourceError(f"the rate list cannot be read: {error}") from error


def shows_rate(text: str, rate: float) -> bool:
    """Is ``rate`` on the page as a rate? "3,60 %" is 3.6; "13 месеци" and "+ 3.6 п.п." are not."""
    whole, _, decimals = f"{rate:.4f}".rstrip("0").partition(".")
    if decimals:
        number = rf"{whole}\s?[.,]\s?{decimals}0*(?!\d|\s?(?:п\.?\s?п|пп|pp))"
    else:
        number = rf"{whole}(?:[.,]00?(?!\d)|(?:[.,]0+)?\s?%)"
    return re.search(rf"(?<![\d.,+])(?<!\+\s){number}", text) is not None


def unconfirmed(offers: list[Offer], fetcher: Fetcher) -> dict[str, str]:
    """Offer id -> why its bank's page does not confirm it."""
    reasons: dict[str, str] = {}
    pages: dict[str, list[Offer]] = defaultdict(list)
    lists: dict[tuple[str, str], list[Offer]] = defaultdict(list)
    for offer in offers:
        url = urldefrag(str(offer.source_url)).url
        if offer.institution_id in BY_HAND:
            reasons[offer.id] = BY_HAND[offer.institution_id]
        elif (offer.institution_id, offer.kind) in RATE_LISTS:
            lists[offer.institution_id, offer.kind].append(offer)
        elif url.startswith(SITE):
            reasons[offer.id] = "the portal has no link to the institution's page"
        else:
            pages[url].append(offer)

    def check(group: list[Offer], where: str, read: Callable[[], str]) -> None:
        try:
            text = read()
        except (SourceError, ValueError) as error:
            reasons.update({o.id: f"{where} could not be read: {error}" for o in group})
            return
        for offer in group:
            if not shows_rate(text, offer.rate):
                reasons[offer.id] = f"{where} does not show {offer.rate:g}%"

    for key, group in lists.items():
        page, label = RATE_LISTS[key]
        check(
            group, f"the rate list on {page}", lambda p=page, n=label: rate_list_text(p, n, fetcher)
        )

    # Take the sites in turn, so that waiting between requests to one costs nothing.
    by_site: dict[str, list[str]] = defaultdict(list)
    for url in pages:
        by_site[urlsplit(url).netloc].append(url)
    order = sorted((n, url) for urls in by_site.values() for n, url in enumerate(urls))
    for _, url in order:
        check(pages[url], url, lambda u=url: page_text(fetcher.get(u)))
    return reasons
