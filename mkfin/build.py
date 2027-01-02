"""Turn ``data/`` into the published files: ``v1/``, ``feed.xml``, ``openapi.yaml``, the page."""

from __future__ import annotations

import html
import json
import shutil
from datetime import UTC, date, datetime, time
from importlib.resources import files
from pathlib import Path
from string import Template
from typing import Any, Literal
from xml.etree import ElementTree as ET

import yaml
from pydantic import TypeAdapter

from mkfin import REPO_URL, SCHEMA_VERSION, apr
from mkfin.changes import percent_mk
from mkfin.models import (
    SEGMENTS,
    Change,
    Grant,
    Institution,
    MarketSeries,
    Meta,
    Offer,
    SourceStatus,
)
from mkfin.store import Store, dump, offer_order
from mkfin.validate import is_current, problems

SITE_URL = "https://syreone.github.io/mk-finance-data"
KIND_FILES = {"loan": "loans", "deposit": "deposits", "leasing": "leasing"}
ATTRIBUTION = "mk-finance-data (https://github.com/syreone/mk-finance-data), CC BY 4.0"
DISCLAIMER = (
    "Public terms as published by the institutions, for information only. Not financial advice "
    "and not a personal offer. Verify with the institution before you decide."
)
SCHEMAS = {
    "institution": Institution,
    "offer": Offer,
    "market-series": MarketSeries,
    "change": Change,
    "grant": Grant,
    "meta": Meta,
}
MAX_CHANGES, MAX_FEED = 500, 50
ATOM = "http://www.w3.org/2005/Atom"


def split_by_age(offers: list[Offer], now: datetime) -> tuple[list[Offer], list[Offer]]:
    """Offers not confirmed for 30 days, and those whose promotion is over, are marked stale and
    leave the main files."""
    current, stale = [], []
    for offer in sorted(offers, key=offer_order):
        if is_current(offer, now):
            current.append(offer)
        else:
            stale.append(offer.model_copy(update={"status": "stale"}))
    return current, stale


def envelope(items: list[Any]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "license": "CC-BY-4.0",
        "attribution": ATTRIBUTION,
        "count": len(items),
        "items": items,
    }


#: When ``generated_at`` moves. Sites download the data again only when it does.
#: "auto": if the build changes a file under ``v1/``. "keep": never, for the review branch.
#: "new": always, for the merge of that branch.
Stamp = Literal["auto", "keep", "new"]


def read_published(api: Path) -> tuple[dict[str, str], datetime | None]:
    """The data files under ``v1/`` as they are now, and their ``generated_at``.

    The schemas are left out: they describe the data and are not part of it.
    """
    found = {
        path.relative_to(api).as_posix(): path.read_text("utf-8")
        for path in api.rglob("*.json")
        if path.parent != api / "schema"
    }
    if "meta.json" not in found:
        return found, None
    return found, datetime.fromisoformat(json.loads(found["meta.json"])["generated_at"])


def build(store: Store, now: datetime, stamp: Stamp = "auto") -> dict[str, int]:
    """Write every published file and return the counts shown in ``meta.json``."""
    institutions = store.institutions()
    manual = []
    for offer in store.manual_offers():
        if found := problems(offer, now):
            raise ValueError(f"data/manual/{offer.institution_id}.yaml: {offer.id}: {found}")
        manual.append(apr.checked(offer))
    offers = store.offers() + manual
    unknown = {o.institution_id for o in offers} - set(institutions)
    if unknown:
        raise ValueError(f"offers of institutions that are not in the register: {unknown}")
    current, stale = split_by_age(offers, now)
    market, changes = store.market(), store.changes()[::-1]
    sources = sorted(store.sources().values(), key=lambda s: s.id)

    published: dict[str, str] = {}

    def publish(name: str, value: Any) -> None:
        published[name] = dump(value)

    publish("institutions.json", envelope(list(institutions.values())))
    for kind, name in KIND_FILES.items():
        publish(f"{name}.json", envelope([o for o in current if o.kind == kind]))
        publish(f"{name}-stale.json", envelope([o for o in stale if o.kind == kind]))
    for segment in SEGMENTS["loan"]:
        rows = [o for o in current if o.kind == "loan" and o.segment == segment]
        publish(f"loans/{segment}.json", envelope(rows))
    publish("market/history.json", envelope(market))
    latest = [s.model_copy(update={"points": s.points[-1:]}) for s in market if s.points]
    publish("market/latest.json", envelope(latest))
    publish("changes.json", envelope(changes[:MAX_CHANGES]))
    grants_file = store.data / "grants.json"
    if grants_file.exists():
        grants = TypeAdapter(list[Grant]).validate_json(grants_file.read_bytes())
        publish("grants.json", envelope(grants))

    counts = {
        "institutions": len(institutions),
        **{name: sum(o.kind == kind for o in current) for kind, name in KIND_FILES.items()},
        "stale": len(stale),
        "market_series": len(market),
        "changes": len(changes),
    }

    def publish_meta(generated_at: datetime) -> None:
        meta = Meta(
            schema_version=SCHEMA_VERSION,
            generated_at=generated_at,
            sources=sources,
            counts=counts,
            attribution=ATTRIBUTION,
            disclaimer=DISCLAIMER,
        )
        publish("meta.json", meta)

    api = store.root / "v1"
    before, generated_at = read_published(api)
    publish_meta(generated_at or now)
    if generated_at is None or stamp == "new" or (stamp == "auto" and published != before):
        generated_at = now
        publish_meta(now)

    shutil.rmtree(api, ignore_errors=True)
    for name, text in published.items():
        store.write(api / name, text)
    write_schemas(store)
    store.write(store.root / "openapi.yaml", openapi(grants_file.exists()))
    store.write(store.root / "feed.xml", atom_feed(changes[:MAX_FEED]))
    store.write(
        store.root / "index.html",
        landing_page(institutions, current, market, sources, generated_at),
    )
    return counts


def write_schemas(store: Store) -> None:
    for name, model in SCHEMAS.items():
        schema = dump(
            {"$schema": "https://json-schema.org/draft/2020-12/schema", **model.model_json_schema()}
        )
        store.write(store.root / "schema" / f"{name}.json", schema)
        store.write(store.root / "v1" / "schema" / f"{name}.json", schema)


# --- OpenAPI ---------------------------------------------------------------------------------

EXAMPLE_OFFER = {
    "id": "example-loan-housing",
    "institution_id": "example",
    "kind": "loan",
    "segment": "housing",
    "product": "Станбен кредит",
    "currency": "MKD_EUR",
    "rate": 3.2,
    "rate_max": None,
    "rate_qualifier": "exact",
    "rate_type": "combined",
    "rate_fixed_months": 60,
    "rate_later": 5.1,
    "rate_later_status": "stated",
    "fees": None,
    "amount_min": None,
    "amount_max": 200000,
    "amount_currency": "EUR",
    "term_min_months": None,
    "term_max_months": 360,
    "secured": True,
    "salary_in_bank": True,
    "conditions": "3,20% фиксна во првите 5 години, 5,10% променлива во останатиот период",
    "purposes": None,
    "purpose_text": None,
    "apr_published": 3.4,
    "apr_published_too_low": True,
    "apr_estimate": {
        "value": 4.5,
        "basis": "both_rates",
        "includes_fees": False,
        "term_months": 360,
    },
    "source": "nbrm-portal-loans",
    "source_url": "https://example.com/loan",
    "checked_at": "2026-01-15T10:00:00+01:00",
    "status": "published",
}
ONE_RATE = {
    "rate_type": "fixed",
    "rate_fixed_months": None,
    "rate_later": None,
    "rate_later_status": None,
    "conditions": None,
    "apr_published": None,
    "apr_published_too_low": None,
    "apr_estimate": None,
}
FOR_FIRMS = {
    **ONE_RATE,
    "product": "Кредит за бизнисот",
    "rate": 5.0,
    "term_max_months": 60,
    "salary_in_bank": None,
    "purposes": ["investment", "working_capital"],
    "purpose_text": "за финансирање на работен капитал или инвестициони потреби",
    "source": "example-firm-loans",
}
EXAMPLE_CHANGE = {
    "id": "0123456789ab",
    "date": "2026-01-15",
    "type": "rate",
    "institution_id": "example",
    "institution": "Банка А",
    "offer_id": "example-loan-housing",
    "kind": "loan",
    "segment": "housing",
    "product": "Станбен кредит",
    "field": "rate",
    "old": 4.1,
    "new": 3.9,
    "source_url": "https://example.com/loan",
    "text_mk": "Банка А ја намали каматата на станбени кредити во денари од 4,10% на 3,90%",
}
EXAMPLE_SERIES = {
    "id": "loans-households-housing-mkd",
    "title": "New housing loans to households, denars",
    "kind": "loan",
    "holder": "households",
    "segment": "housing",
    "currency": "MKD",
    "unit": "percent_per_year",
    "source_url": "https://nbstat.nbrm.mk/api/v1/mk/",
    "source_code": "WA12111",
    "points": [{"month": "2026-01", "value": 3.5}],
}
EXAMPLE_INSTITUTION = {
    "id": "example",
    "name": "Банка А АД Скопје",
    "short_name": "Банка А",
    "type": "bank",
    "website": "https://example.com/",
    "register_source": "https://www.nbrm.mk/banki.nspx",
    "collection": "scraper",
    "manual_reason": None,
    "notes": None,
}


def openapi(with_grants: bool) -> str:
    ref = "#/components/schemas/"
    paths: dict[str, Any] = {}

    def add(path: str, summary: str, model: str, example: Any, listed: bool = True) -> None:
        item = {"$ref": f"{ref}{model}"}
        schema = (
            item
            if not listed
            else {
                "allOf": [
                    {"$ref": f"{ref}Envelope"},
                    {"type": "object", "properties": {"items": {"type": "array", "items": item}}},
                ]
            }
        )
        content = {"schema": schema, "example": envelope([example]) if listed else example}
        paths[f"/v1/{path}"] = {
            "get": {
                "summary": summary,
                "operationId": path.removesuffix(".json").replace("/", "-"),
                "responses": {
                    "200": {"description": "OK", "content": {"application/json": content}}
                },
            }
        }

    meta = Meta(
        schema_version=SCHEMA_VERSION,
        generated_at=datetime(2026, 1, 15, 5, tzinfo=UTC),
        sources=[
            SourceStatus(
                id="nbrm-portal-loans",
                name="НБРМ споредба: кредити",
                url="https://sporedi.nbrm.mk/loans",
                status="ok",
                offers=164,
            )
        ],
        counts={"loans": 189},
        attribution=ATTRIBUTION,
        disclaimer=DISCLAIMER,
    ).model_dump(mode="json")
    add(
        "meta.json",
        "Time of the last change, status of each source, counts",
        "Meta",
        meta,
        listed=False,
    )
    add("institutions.json", "Every licensed institution", "Institution", EXAMPLE_INSTITUTION)
    add("loans.json", "All current loan offers", "Offer", EXAMPLE_OFFER)
    for segment in SEGMENTS["loan"]:
        example = EXAMPLE_OFFER | {"segment": segment, "id": f"example-loan-{segment}"}
        if segment == "firm":
            example |= FOR_FIRMS
        add(f"loans/{segment}.json", f"Current loan offers, {segment}", "Offer", example)
    deposit = {
        **EXAMPLE_OFFER,
        **ONE_RATE,
        "id": "example-deposit-term",
        "kind": "deposit",
        "segment": "term",
        "rate": 2.5,
        "product": "Орочен депозит",
        "currency": "MKD",
        "amount_min": 6000,
        "amount_max": None,
        "amount_currency": "MKD",
        "term_min_months": 12,
        "secured": None,
        "term_max_months": 12,
        "salary_in_bank": None,
        "source": "nbrm-portal-deposits",
    }
    add("deposits.json", "All current deposit offers", "Offer", deposit)
    lease = {
        **EXAMPLE_OFFER,
        **ONE_RATE,
        "id": "example-leasing",
        "kind": "leasing",
        "segment": "vehicle",
        "product": "Финансиски лизинг",
        "source": "manual",
        "status": "manual",
    }
    add("leasing.json", "All current leasing offers", "Offer", lease)
    for name, example in (("loans", EXAMPLE_OFFER), ("deposits", deposit), ("leasing", lease)):
        add(
            f"{name}-stale.json",
            f"{name.capitalize()} not confirmed for 30 days, or whose promotion is over",
            "Offer",
            example | {"status": "stale"},
        )
    add("market/latest.json", "Latest value of every НБРМ series", "MarketSeries", EXAMPLE_SERIES)
    add("market/history.json", "Every НБРМ series since 2015-01", "MarketSeries", EXAMPLE_SERIES)
    add("changes.json", "Confirmed changes, newest first", "Change", EXAMPLE_CHANGE)
    if with_grants:
        add(
            "grants.json",
            "Grant programmes, from врска",
            "Grant",
            {
                "id": "example",
                "programme": "Пример",
                "provider": "Институција",
                "eligible": ["МСП"],
                "amount": None,
                "amount_max_mkd": None,
                "amount_max_eur": None,
                "opens": None,
                "deadline": None,
                "status": "open",
                "source_urls": ["https://example.com/"],
                "last_checked": None,
                "credit": "врска (https://vrska.mk)",
            },
        )

    schemas: dict[str, Any] = {
        "Envelope": {
            "type": "object",
            "required": ["schema_version", "license", "attribution", "count", "items"],
            "properties": {
                "schema_version": {"type": "string"},
                "license": {"type": "string"},
                "attribution": {"type": "string"},
                "count": {"type": "integer"},
                "items": {"type": "array", "items": {"type": "object"}},
            },
        }
    }
    for model in SCHEMAS.values():
        if model is Grant and not with_grants:
            continue
        schema = model.model_json_schema(ref_template=ref + "{model}")
        schemas |= schema.pop("$defs", {})
        schemas[model.__name__] = schema
    document = {
        "openapi": "3.1.0",
        "info": {
            "title": "mk-finance-data",
            "version": SCHEMA_VERSION,
            "description": "Macedonian loan, deposit and leasing offers and НБРМ market rates as "
            "static JSON files, updated daily. " + DISCLAIMER,
            "license": {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/"},
            "contact": {"url": REPO_URL},
        },
        "servers": [{"url": SITE_URL}],
        "paths": paths,
        "components": {"schemas": dict(sorted(schemas.items()))},
    }
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=100)


# --- Atom feed -------------------------------------------------------------------------------


def atom_feed(changes: list[Change]) -> str:
    ET.register_namespace("", ATOM)

    def element(parent: ET.Element, name: str, text: str | None = None, **attributes: str) -> None:
        node = ET.SubElement(parent, f"{{{ATOM}}}{name}", attributes)
        node.text = text

    def stamp(day: date) -> str:
        return datetime.combine(day, time(5), UTC).isoformat()

    feed = ET.Element(f"{{{ATOM}}}feed", {"{http://www.w3.org/XML/1998/namespace}lang": "mk"})
    element(feed, "title", "mk-finance-data: промени кај кредити, депозити и лизинг")
    element(feed, "id", f"{SITE_URL}/feed.xml")
    element(feed, "link", rel="self", href=f"{SITE_URL}/feed.xml")
    element(feed, "link", rel="alternate", href=f"{SITE_URL}/")
    element(feed, "updated", stamp(changes[0].date if changes else date(2026, 1, 1)))
    author = ET.SubElement(feed, f"{{{ATOM}}}author")
    element(author, "name", "mk-finance-data")
    for change in changes:
        entry = ET.SubElement(feed, f"{{{ATOM}}}entry")
        element(entry, "title", change.text_mk)
        element(entry, "id", f"{SITE_URL}/v1/changes.json#{change.id}")
        element(entry, "link", rel="alternate", href=str(change.source_url))
        element(entry, "updated", stamp(change.date))
        element(entry, "summary", change.text_mk)
    ET.indent(feed)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(feed, "unicode") + "\n"


# --- Landing page ----------------------------------------------------------------------------

ENDPOINTS = (
    ("v1/meta.json", "Последна проверка, состојба на изворите, бројки"),
    ("v1/institutions.json", "Сите банки, штедилници и лизинг-компании со дозвола"),
    ("v1/loans.json", "Сите кредити"),
    ("v1/loans/firm.json", "Кредити за фирми"),
    ("v1/loans/consumer.json", "Потрошувачки кредити"),
    ("v1/loans/housing.json", "Станбени кредити"),
    ("v1/deposits.json", "Депозити"),
    ("v1/leasing.json", "Лизинг"),
    ("v1/market/latest.json", "Последни пазарни каматни стапки и курс на еврото (НБРМ)"),
    ("v1/market/history.json", "Истите серии по месеци, од јануари 2015"),
    ("v1/changes.json", "Потврдени промени, најновите први"),
    ("feed.xml", "Истите промени како Atom-фид"),
    ("openapi.yaml", "OpenAPI-опис на сите адреси"),
)
MARKET_ROWS = (
    ("loans-households-housing-mkd-eur", "Станбени кредити, денари со клаузула"),
    ("loans-households-consumer-mkd", "Потрошувачки кредити, денари"),
    ("loans-firms-up-to-250k-mkd", "Кредити за фирми до 250.000 €, денари"),
    ("deposits-households-1y-2y-mkd", "Депозити на граѓани од 1 до 2 години, денари"),
    ("deposits-households-1y-2y-eur", "Депозити на граѓани од 1 до 2 години, евра"),
)
RATE_WORDS = {"fixed": "фиксна", "variable": "променлива", "combined": "фиксна, па променлива"}


def apr_text(offer: Offer) -> str:
    ours = offer.apr_published_too_low and offer.apr_estimate
    least = ours and ours.basis == "minimum_later_rate"
    return ("≥ " if least else "≈ " if ours else "") + percent_mk(apr.shown(offer) or 0)


def rate_text(offer: Offer) -> str:
    if offer.rate_qualifier == "range" and offer.rate_max is not None:
        return f"{percent_mk(offer.rate)} – {percent_mk(offer.rate_max)}"
    prefix = "до " if offer.rate_qualifier == "up_to" else ""
    return prefix + percent_mk(offer.rate)


def best_per_institution(offers: list[Offer], key: Any) -> list[Offer]:
    best: dict[str, Offer] = {}
    for offer in sorted(offers, key=lambda o: (key(o), o.id)):
        best.setdefault(offer.institution_id, offer)
    return list(best.values())


def _table(caption: str, head: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    cells = "".join(f'<th scope="col">{html.escape(h)}</th>' for h in head)
    body = (
        "".join(
            "<tr>"
            + "".join(
                f'<th scope="row">{c}</th>' if n == 0 else f"<td>{c}</td>"
                for n, c in enumerate(row)
            )
            + "</tr>\n"
            for row in rows
        )
        or f'<tr><td colspan="{len(head)}">Засега нема објавени понуди.</td></tr>\n'
    )
    return (
        f'<div class="scroll"><table><caption>{html.escape(caption)}</caption>\n'
        f"<thead><tr>{cells}</tr></thead>\n<tbody>\n{body}</tbody></table></div>\n"
    )


def landing_page(
    institutions: dict[str, Institution],
    offers: list[Offer],
    market: list[MarketSeries],
    sources: list[SourceStatus],
    now: datetime,
) -> str:
    def link(offer: Offer) -> str:
        name = html.escape(institutions[offer.institution_id].short_name)
        return f'<a href="{html.escape(str(offer.source_url), quote=True)}">{name}</a>'

    def loans(segment: str) -> list[tuple[str, ...]]:
        rows = [
            o
            for o in offers
            if o.kind == "loan" and o.segment == segment and o.apr_published is not None
        ]
        best = best_per_institution(rows, lambda o: (apr.shown(o), o.rate))
        return [
            (
                link(o),
                rate_text(o),
                RATE_WORDS[o.rate_type],
                apr_text(o),
                f"{o.term_max_months} мес.",
            )
            for o in best
        ]

    firm = sorted(
        (o for o in offers if o.kind == "loan" and o.segment == "firm"),
        key=lambda o: (o.rate_max or o.rate, o.id),
    )
    deposits = [
        o
        for o in offers
        if o.kind == "deposit"
        and o.segment == "term"
        and o.currency == "MKD"
        and o.term_max_months == 12
        and (o.amount_min or 0) <= 300_000  # rates for very large amounts would lead the table
    ]
    best_deposits = best_per_institution(deposits, lambda o: -o.rate)
    series = {s.id: s for s in market}
    market_rows = [
        (html.escape(label), percent_mk(series[key].points[-1].value), series[key].points[-1].month)
        for key, label in MARKET_ROWS
        if key in series and series[key].points
    ]
    head = ("Институција", "Камата", "Вид", "ЕКС", "Најдолг рок")
    tables = {
        "housing": _table("Станбени кредити, најниска ЕКС по институција", head, loans("housing")),
        "consumer": _table(
            "Потрошувачки кредити, најниска ЕКС по институција", head, loans("consumer")
        ),
        "firm": _table(
            "Кредити за фирми со објавена камата",
            ("Институција", "Производ", "Камата", "Вид"),
            [
                (link(o), html.escape(o.product), rate_text(o), RATE_WORDS[o.rate_type])
                for o in firm
            ],
        ),
        "deposits": _table(
            "Денарски депозити на 12 месеци за влог до 300.000 ден., по институција",
            ("Институција", "Камата", "Вид", "Од износ"),
            [
                (
                    link(o),
                    rate_text(o),
                    RATE_WORDS[o.rate_type],
                    f"{o.amount_min or 0:,.0f} ден.".replace(",", "."),
                )
                for o in best_deposits
            ],
        ),
        "market": _table(
            "Просечни камати на нови договори (НБРМ)", ("Серија", "Стапка", "Месец"), market_rows
        ),
    }
    endpoints = "".join(
        f'<tr><th scope="row"><a href="{p}"><code>/{p}</code></a></th>'
        f"<td>{html.escape(t)}</td></tr>\n"
        for p, t in ENDPOINTS
    )
    source_list = "".join(
        f'<li><a href="{html.escape(str(s.url), quote=True)}">{html.escape(s.name)}</a>'
        f"{'' if s.status == 'ok' else ' (моментално не одговара)'}</li>\n"
        for s in sources
    )
    template = Template(files("mkfin").joinpath("templates/index.html").read_text("utf-8"))
    return template.substitute(
        **{f"table_{k}": v for k, v in tables.items()},
        endpoints=endpoints,
        sources=source_list,
        repo=REPO_URL,
        site=SITE_URL,
        updated_iso=now.isoformat(timespec="minutes"),
        updated=f"{now:%d.%m.%Y, %H:%M} UTC",
        n_loans=sum(o.kind == "loan" for o in offers),
        n_deposits=sum(o.kind == "deposit" for o in offers),
        n_institutions=len(institutions),
    )
