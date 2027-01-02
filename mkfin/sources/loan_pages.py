"""Loans read from the pages of the banks that offer them.

Each loan is described by a ``PageSpec``: where its page is and how the sentences with the rate,
term, fees and amount are worded. If a sentence no longer matches, the loan is reported as not
read instead of publishing a guess; the other loans of the bank are still read. If no loan can
be read, the source fails. ``firm_pages`` and ``household_pages`` hold the descriptions.

The sentence about a firm loan's purpose is the exception: if it is gone, the offer is read
without a purpose. That differs from the published data, so it waits for a person.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from mkfin.http import Fetcher, NoAnswer, SourceError
from mkfin.models import Fee, Offer, RunsOn
from mkfin.sources.base import SourceResult, parse_amount, parse_percent
from mkfin.sources.pages import Reader, plain

PCT = r"(\d{1,2}(?:[.,]\d{1,3})?)\s*%"
NUM = r"(\d[\d. ]*\d)"
EUR = r"\s*(?:[EЕ][УU][РR]|евра)"  # pages mix Latin and Cyrillic look-alikes


@dataclass(frozen=True)
class Purpose:
    """What a firm loan is for, as a person read it on the bank's page.

    A purpose counts only if the whole loan can be used for it. A capped share ("working capital
    up to 30% of the loan") does not, and the phrase then includes the cap, so that a new cap
    is noticed too.
    """

    kinds: tuple[str, ...]
    #: Regex: one group with the phrase that proves it. The menus of some sites and the text about
    #: other loans use the same words, so the pattern names the place or the whole sentence.
    phrase: str


@dataclass(frozen=True)
class FeeSpec:
    name: str
    percent: str | None = None  # regex with one percent group
    period: str = "one_off"
    up_to: bool = False
    fixed: str | None = None  # regex with one group, an amount in denars


@dataclass(frozen=True)
class Later:
    """What a rate becomes after its fixed period.

    ``read_page`` writes it at the start of ``conditions``, where ``stages`` reads it for every
    loan, the portal's included.
    """

    months: int  # the fixed period; the spec's ``rate`` names it in the page's words
    rate: str | None = None  # regex, one group: the later rate today
    least: str | None = None  # regex, one group: the lowest it can be
    formula: str | None = None  # how it is set, in our words; ``facts`` prove it
    kind: str = "променлива"


@dataclass(frozen=True)
class Apr:
    """The СВТ that the page gives for this loan's rate, and for which amount and term.

    ``facts`` prove the amount and the term of the example.
    """

    value: str  # regex, one group
    example: str | None = None  # None: the page gives the СВТ without an amount and a term
    #: Regex, one group: the rate that the example uses. Banks change a rate and forget the
    #: example, so without this loan's rate in it the СВТ is left out.
    rate: str | None = None


@dataclass(frozen=True)
class PageSpec:
    slug: str
    product: str
    url: str
    rate: str  # regex: one group = one rate, two groups = a range
    currency: str
    rate_type: str = "fixed"
    up_to: bool = False
    term: str | None = None  # regex: one group (maximum) or two (minimum, maximum)
    term_unit: int = 1  # 12 if the page gives years
    amount_min: str | None = None
    amount_max: str | None = None
    amount_currency: str = "EUR"
    fees: tuple[FeeSpec, ...] = ()
    no_fees: str | None = None  # regex of the sentence that says there are none
    conditions: str | None = None
    #: Regexes of what ``conditions`` repeats from the page: a formula, a last date, who can apply.
    #: If one is gone, the loan is not read, so that old conditions never stand beside a new rate.
    facts: tuple[str, ...] = ()
    #: Regex, one group: the last day of the loan's promotion. It is read together with the rate and
    #: written into ``conditions``, so that a new day never stands beside an old rate.
    last_day: str | None = None
    #: Rates of other offers that ``conditions`` names as „{package}“: name -> regex, one group.
    #: They are read each time, so that an old one never stands beside a new rate.
    quoted: dict[str, str] = field(default_factory=dict)
    purpose: Purpose | None = None  # None: the page does not say what the loan is for
    read: Reader = plain
    extra: dict[str, object] = field(default_factory=dict)
    segment: str = "firm"
    later: Later | None = None
    apr: Apr | None = None
    #: More addresses whose text belongs to this loan, e.g. the page of the same loan in a package.
    also: tuple[tuple[str, Reader], ...] = ()

    def offer_id(self, institution: str) -> str:
        return f"{institution}-loan-{self.segment}-{self.slug}"


def find(pattern: str, text: str, what: str, slug: str) -> tuple[str, ...]:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        raise SourceError(f"{slug}: the {what} is no longer where it was")
    return tuple(g for g in match.groups() if g is not None)


def rate_fields(numbers: tuple[str, ...], up_to: bool) -> dict[str, object]:
    rates = [parse_percent(n) for n in numbers]
    if len(rates) == 2 and rates[0] != rates[1]:
        return {"rate": min(rates), "rate_max": max(rates), "rate_qualifier": "range"}
    return {"rate": rates[0], "rate_qualifier": "up_to" if up_to else "exact"}


def purpose_fields(purpose: Purpose | None, text: str) -> dict[str, object]:
    """Nothing if the phrase is not there: an old purpose is never repeated without its proof."""
    match = re.search(purpose.phrase, text, re.IGNORECASE) if purpose else None
    if not match:
        return {}
    return {"purposes": list(purpose.kinds), "purpose_text": match.group(1)}


def percent(value: float) -> str:
    return f"{value:g}".replace(".", ",") + "%"


def _fee(spec: FeeSpec, text: str, slug: str) -> Fee:
    value: dict[str, object] = {}
    if spec.percent:
        value["percent"] = parse_percent(find(spec.percent, text, "fee", slug)[0])
    if spec.fixed:
        value["fixed"] = parse_amount(find(spec.fixed, text, "fee", slug)[0])
        value["fixed_currency"] = "MKD"
    return Fee(name=spec.name, period=spec.period, up_to=spec.up_to, **value)


def _stages(spec: PageSpec, rate: float, text: str) -> str:
    """„5% фиксна за првите 3 години, потоа 6% променлива, не пониска од 5,5%“."""
    later = spec.later
    years, rest = divmod(later.months, 12)
    period = f"{later.months} месеци" if rest or years == 1 else f"{years} години"
    words = [f"{percent(rate)} фиксна за првите {period}, потоа"]
    if later.rate:
        words.append(percent(parse_percent(find(later.rate, text, "later rate", spec.slug)[0])))
    words.append(later.kind + (f" ({later.formula})" if later.formula else ""))
    found = " ".join(words)
    if later.least:
        least = parse_percent(find(later.least, text, "lowest later rate", spec.slug)[0])
        found += f", не пониска од {percent(least)}"
    return found


def _same_rate(spec: PageSpec, rate: float, text: str) -> bool:
    if not spec.apr.rate:
        return True
    return parse_percent(find(spec.apr.rate, text, "rate of the example", spec.slug)[0]) == rate


def read_page(spec: PageSpec, text: str, institution: str, source: str, now: datetime) -> Offer:
    fields: dict[str, object] = rate_fields(find(spec.rate, text, "rate", spec.slug), spec.up_to)
    if spec.term:
        months = [int(n) * spec.term_unit for n in find(spec.term, text, "term", spec.slug)]
        fields["term_max_months"] = max(months)
        if len(months) == 2:
            fields["term_min_months"] = min(months)
    for name in ("amount_min", "amount_max"):
        if pattern := getattr(spec, name):
            fields[name] = parse_amount(find(pattern, text, name, spec.slug)[0])
            fields["amount_currency"] = spec.amount_currency
    if spec.fees:
        fields["fees"] = [_fee(fee, text, spec.slug) for fee in spec.fees]
    elif spec.no_fees:
        find(spec.no_fees, text, "no-fee sentence", spec.slug)
        fields["fees"] = []
    for fact in spec.facts:
        find(fact, text, "condition", spec.slug)
    conditions = [spec.conditions]
    if spec.quoted:
        rates = {
            name: percent(parse_percent(find(pattern, text, f"rate „{name}“", spec.slug)[0]))
            for name, pattern in spec.quoted.items()
        }
        conditions = [spec.conditions.format_map(rates)]
    if spec.later:
        conditions.insert(0, _stages(spec, fields["rate"], text))
    if spec.apr and _same_rate(spec, fields["rate"], text):
        fields["apr_published"] = parse_percent(find(spec.apr.value, text, "СВТ", spec.slug)[0])
        example = f"е за {spec.apr.example}" if spec.apr.example else "е без пример на страницата"
        conditions.append(f"СВТ {percent(fields['apr_published'])} {example}")
    if spec.last_day:
        day = datetime.strptime(find(spec.last_day, text, "last day", spec.slug)[0], "%d.%m.%Y")
        conditions.append(f"во промотивен период до {day:%d.%m.%Y}")
    return Offer(
        id=spec.offer_id(institution),
        institution_id=institution,
        kind="loan",
        segment=spec.segment,
        product=spec.product,
        currency=spec.currency,
        rate_type="combined" if spec.later else spec.rate_type,
        conditions="; ".join(c for c in conditions if c) or None,
        source=source,
        source_url=spec.url,
        checked_at=now,
        **fields,
        **purpose_fields(spec.purpose, text),
        **spec.extra,
    )


@dataclass(frozen=True)
class LoanPages:
    """All loan pages of one bank for one kind of client."""

    institution: str
    id: str
    name: str
    pages: tuple[PageSpec, ...]
    runs_on: RunsOn = "github"
    kinds: tuple[str, ...] = ("loan",)

    @classmethod
    def firms(
        cls, institution: str, name: str, pages: tuple[PageSpec, ...], runs_on: RunsOn = "github"
    ) -> LoanPages:
        return cls(
            institution, f"{institution}-firm-loans", f"{name}: кредити за фирми", pages, runs_on
        )

    @classmethod
    def households(
        cls, institution: str, name: str, pages: tuple[PageSpec, ...], runs_on: RunsOn = "github"
    ) -> LoanPages:
        return cls(
            institution,
            f"{institution}-household-loans",
            f"{name}: кредити за граѓани",
            pages,
            runs_on,
        )

    @property
    def institutions(self) -> tuple[str, ...]:
        return (self.institution,)

    @property
    def url(self) -> str:
        return self.pages[0].url

    def collect(self, fetcher: Fetcher, now: datetime) -> SourceResult:
        """Read every loan it can. Only a bank without any readable loan is a failed source."""
        result = SourceResult()
        texts = Texts(fetcher)
        for spec in self.pages:
            places = ((spec.url, spec.read), *spec.also)
            try:
                text = " ".join(texts.read(url, read) for url, read in places)
                offer = read_page(spec, text, self.institution, self.id, now)
            except (SourceError, ValueError) as error:
                result.unread[spec.offer_id(self.institution)] = str(error)[:300]
            else:
                result.offers.append(offer)
        if not result.offers:
            raise SourceError("; ".join(dict.fromkeys(result.unread.values())))
        return result


class Texts:
    """The texts of a bank's pages. Each page is read once, also when it cannot be read."""

    #: After so many pages without an answer, the rest of the site is not asked for.
    PATIENCE = 2

    def __init__(self, fetcher: Fetcher) -> None:
        self._fetcher = fetcher
        self._found: dict[tuple[str, Reader], str | Exception] = {}
        self._silent: Counter[str] = Counter()

    def read(self, url: str, read: Reader) -> str:
        if (url, read) not in self._found:
            self._found[url, read] = self._read(url, read)
        found = self._found[url, read]
        if isinstance(found, Exception):
            raise found
        return found

    def _read(self, url: str, read: Reader) -> str | Exception:
        site = urlsplit(url).netloc
        if self._silent[site] >= self.PATIENCE:
            return NoAnswer(f"not asked for, because {site} does not answer")
        try:
            return read(self._fetcher, url)
        except NoAnswer as error:
            self._silent[site] += 1
            return error
        except (SourceError, ValueError) as error:
            return error
