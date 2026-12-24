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
from dataclasses import dataclass
from urllib.parse import urldefrag, urljoin, urlsplit

import pdfplumber
from pdfplumber.utils.exceptions import PdfminerException
from selectolax.lexbor import LexborHTMLParser

from mkfin.http import Fetcher, SourceError
from mkfin.models import Offer
from mkfin.sources.base import collapse, html_text, parse_percent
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


# --- the СВТ examples on the banks' pages ---

PCT = r"(\d{1,2}(?:[.,]\d{1,3})?)\s?%"
TERM = r"рок на отплата\s*(?:од\s+)?(\d{1,3}) месеци"
#: "7,41% СВТ за износ на кредит од 1.500.000 МКД, каматна стапка 6,80%, рок на отплата 120 месеци"
APR_FIRST = rf"{PCT}\s?СВТ за износ на кредит((?:(?!СВТ).){{1,300}}?){TERM}"
#: "Рок на отплата 360 месеци. … Каматна стапка 2,90% … (СВТ) 4,26%"
APR_LAST = rf"{TERM}((?:(?!СВТ|{TERM}).){{1,600}})\(СВТ\)\s*{PCT}"


@dataclass(frozen=True)
class Example:
    """A worked example on a bank's page: "4,26% СВТ at 2,90%, later 4,896%, for 360 months"."""

    apr: float
    term: int
    rate: float
    later: float | None = None

    def fits(self, offer: Offer) -> bool:
        """Same rate and term? A later rate counts too, where both name one."""
        return (self.rate, self.term) == (offer.rate, offer.term_max_months) and (
            self.later is None or offer.rate_later is None or self.later == offer.rate_later
        )


def examples(text: str) -> list[Example]:
    """The examples that give an СВТ with its rate and term. One without either is skipped."""
    found = []
    rows = [(m[1], m[2], m[3]) for m in re.finditer(APR_FIRST, text, re.IGNORECASE)]
    rows += [(m[4], m[2], m[1]) for m in re.finditer(APR_LAST, text, re.IGNORECASE)]
    for value, terms, months in rows:
        # A margin ("каматна маргина 2%") is not a rate.
        rates = [parse_percent(n) for n in re.findall(PCT, terms)]
        if rates and re.search("каматна стапка", terms, re.IGNORECASE):
            later = rates[1] if len(rates) > 1 else None
            found.append(Example(parse_percent(value), int(months), rates[0], later))
    return found


def page_examples(offers: list[Offer], fetcher: Fetcher) -> dict[str, list[Example]]:
    """Offer id -> the examples on its page. For confirmed offers, whose page was just read."""
    pages: dict[str, list[Offer]] = defaultdict(list)
    for offer in offers:
        if offer.apr_published is not None:
            pages[urldefrag(str(offer.source_url)).url].append(offer)
    result = {}
    for url, group in pages.items():
        if found := examples(page_text(fetcher.get(url))):
            result |= {o.id: found for o in group}
    return result
