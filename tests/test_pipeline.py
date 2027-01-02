import io
import json
import os
import shutil
from datetime import timedelta
from xml.etree import ElementTree as ET

import httpx
import pytest
import yaml
from conftest import FIXTURES, NOW, ROOT, answer
from openpyxl import load_workbook
from pydantic import TypeAdapter

from mkfin import apr, cli, confirm, pipeline
from mkfin.build import SCHEMAS, apr_text, atom_feed, build, split_by_age
from mkfin.changes import compare
from mkfin.confirm import Example
from mkfin.github import plan_issues
from mkfin.models import Change, Meta, Offer
from mkfin.report import apr_section, pull_request, run_report

LATER = NOW + timedelta(days=1)


@pytest.fixture
def run(store, make_fetcher, monkeypatch):
    """One run of the pipeline against the fixtures, or against ``handler``."""
    monkeypatch.setattr(pipeline.nbrm_market, "FIRST_MONTH", "2026-11")
    monkeypatch.setattr(confirm, "RATE_LISTS", {})

    def once(now=NOW, handler=answer, accept=False, where=pipeline.EVERYWHERE):
        monkeypatch.setattr(pipeline, "Fetcher", lambda *_, **__: make_fetcher(handler))
        reading = pipeline.validate(store, pipeline.fetch(store, now, where=where), now)
        diff = pipeline.difference(store, reading)
        entries = pipeline.apply(store, reading, accept_changes=accept)
        return reading, diff, entries

    return once


def edited(change):
    """The recorded portal loans with one edit."""

    def handler(request: httpx.Request) -> httpx.Response:
        response = answer(request)
        if request.url.path.endswith("/public/loan"):
            payload = json.loads(response.content)
            change(payload["data"])
            return httpx.Response(200, json=payload)
        return response

    return handler


def test_first_load_is_not_news(store, run):
    reading, _, entries = run(accept=True)
    assert {s.status for s in reading.sources} == {"ok"}
    assert len(store.offers()) == len(reading.offers) > 70
    assert entries == [] and store.changes() == []
    assert len(store.market()) == 45


def test_a_quiet_day_moves_only_dates(store, run):
    run(accept=True)
    before = store.offers()
    _, diff, _ = run(LATER)
    assert not diff.needs_review
    after = store.offers()
    assert [o.model_dump(exclude={"checked_at"}) for o in before] == [
        o.model_dump(exclude={"checked_at"}) for o in after
    ]
    firm = next(o for o in after if o.source == "ttk-firm-loans")
    assert firm.checked_at == LATER


def test_a_change_waits_for_review(store, run):
    run(accept=True)

    def cut(rows):
        rows[0]["nominalInterestRate"] -= 0.5

    old = {o.id: o.rate for o in store.offers()}
    reading, diff, _ = run(LATER, edited(cut))
    ((before, after),) = diff.changed
    assert {o.id: o.rate for o in store.offers()} == old
    assert store.changes() == []

    body = pull_request(diff, reading, store.institutions())
    assert f"| {before.rate} | {after.rate} |" in body
    assert str(after.source_url) in body

    _, _, entries = run(LATER, edited(cut), accept=True)
    assert {o.id: o.rate for o in store.offers()}[after.id] == after.rate
    assert [e.id for e in store.changes()] == [e.id for e in entries]
    assert len(entries) == 1


def test_a_broken_source_leaves_its_data_alone(store, run):
    run(accept=True)
    before = store.offers()

    def broken(request):
        return httpx.Response(404) if "ttk.com.mk" in str(request.url) else answer(request)

    reading, diff, _ = run(LATER, broken)
    status = {s.id: s for s in reading.sources}["ttk-firm-loans"]
    assert status.status == "failing" and "404" in status.error
    assert status.last_success == NOW  # from the run before
    assert not diff.needs_review
    kept = [o for o in store.offers() if o.source == "ttk-firm-loans"]
    assert kept == [o for o in before if o.source == "ttk-firm-loans"]


def test_a_broken_loan_is_neither_removed_nor_confirmed(store, run):
    run(accept=True)
    before = {o.id: o for o in store.offers()}
    broken_id = "ckb-loan-firm-obrt"

    def reworded(request):
        page = answer(request)
        if "ccbank.mk" not in request.url.host:
            return page
        return httpx.Response(200, text=page.text.replace("приходите од продажба", "прометот"))

    reading, diff, _ = run(LATER, reworded)
    assert not diff.needs_review
    after = {o.id: o for o in store.offers()}
    assert after[broken_id] == before[broken_id]  # its old date too, so it goes stale in time
    others = [o for o in after.values() if o.source == "ckb-firm-loans" and o.id != broken_id]
    assert others and {o.checked_at for o in others} == {LATER}
    _, stale = split_by_age(store.offers(), NOW + timedelta(days=30, hours=1))
    assert broken_id in {o.id for o in stale} and not {o.id for o in others} & {o.id for o in stale}

    status = {s.id: s for s in reading.sources}["ckb-firm-loans"]
    assert (status.status, status.last_success, status.rejected) == ("ok", LATER, 1)
    assert broken_id in status.error
    assert f"`{broken_id}`: obrt: the condition" in run_report(store, reading, diff)
    (issue,) = plan_issues(reading.sources, {})
    assert issue.title == "Loans not read: Централна кооперативна банка: кредити за фирми"

    # Accepting other changes that day does not remove it either.
    run(LATER, reworded, accept=True)
    assert broken_id in {o.id for o in store.offers()}


def test_a_new_loan_does_not_take_the_id_of_a_broken_one(make_offer):
    values = {"source": "nlb-household-loans"}
    old, new = make_offer(id="old", **values), make_offer(id="new", **values)
    assert [o.id for o, _ in compare([old], [new], {(old.source, "nlb")}).changed] == []
    diff = compare([old], [new], {(old.source, "nlb")}, {"old"})
    assert [o.id for o in diff.new] == ["new"]
    assert [o.id for o in diff.untouched] == ["old"]


def test_an_institution_that_vanishes_is_a_fault_not_a_removal(store, run):
    run(accept=True)

    def drop(rows):
        rows[:] = [r for r in rows if "Халк" not in r["bankDescription"]]

    reading, diff, _ = run(LATER, edited(drop))
    status = {s.id: s for s in reading.sources}["nbrm-portal-loans"]
    assert status.status == "failing" and "halk" in status.error
    assert diff.removed == []


def test_an_implausible_value_goes_to_the_report_only(store, run):
    run(accept=True)

    def typo(rows):
        rows[0]["nominalInterestRate"] = 550

    portal = edited(typo)

    def handler(request):  # the bank's page has the same typo
        response = portal(request)
        shown = response.content.replace(b"</body>", b" 550% </body>")
        return httpx.Response(response.status_code, content=shown)

    reading, diff, _ = run(LATER, handler)
    (rejection,) = [r for r in reading.rejected if r.offer.rate == 550]
    assert "outside 0–25%" in rejection.problems[0]
    assert not diff.needs_review
    text = run_report(store, reading, diff)
    assert rejection.offer.id in text and "## Not published" in text


def test_a_bank_that_moved_ahead_of_the_portal(store, run):
    run(accept=True)
    before = {o.id: o for o in store.offers()}

    def moved(request):
        if "ttk.com.mk" in str(request.url) and "%A4%D0%98%D0%97%D0%98" in str(request.url):
            return httpx.Response(200, text="<html><body>1,11%</body></html>")
        return answer(request)

    reading, diff, _ = run(LATER, moved)
    unconfirmed = [r.offer.id for r in reading.rejected if "does not show" in r.problems[0]]
    assert unconfirmed and not diff.needs_review
    # Nothing is removed or changed; the date simply stops moving until the offer is stale.
    after = {o.id: o for o in store.offers()}
    assert [after[i] for i in unconfirmed] == [before[i] for i in unconfirmed]


def test_a_reviewer_can_hold_a_value_back(store, run):
    run(accept=True)
    offer = next(o for o in store.offers() if o.source == "nbrm-portal-loans")
    store.save_offers([])
    row = f"- {{offer: {offer.id}, rate: {offer.rate:g}, reason: другa понуда}}\n"
    (store.data / "review.yaml").write_text(row, "utf-8")
    run(accept=True)
    assert offer.id not in {o.id for o in store.offers()}
    (store.data / "review.yaml").write_text(row.replace(f"{offer.rate:g}", "9.99"), "utf-8")
    run(accept=True)
    assert offer.id in {o.id for o in store.offers()}


M_BANKA_LOAN = "m-banka-loan-general-mkd-eur-fixed-84m-unsecured-salary-6ba1c7"


def test_a_known_portal_error_stays_corrected(store, run):
    """The portal has 32000 МКД for this loan; the bank's page says 32.000 ЕУР."""
    shutil.copy(ROOT / "data" / "corrections.yaml", store.data)

    def amount():
        offer = next(o for o in store.offers() if o.id == M_BANKA_LOAN)
        return offer.amount_max, offer.amount_currency

    def portal_says(**values):
        def change(rows):
            (row,) = [
                r for r in rows if r["maxAmount"] == 32000 and "М Банка" in r["bankDescription"]
            ]
            assert row["currencyDescription"] == "МКД"
            row.update(values)

        return edited(change)

    run(accept=True)
    assert amount() == (32000, "EUR")

    reading, diff, _ = run(LATER)  # the next day the portal repeats its error
    assert not diff.needs_review and amount() == (32000, "EUR")
    assert M_BANKA_LOAN in reading.corrected
    text = run_report(store, reading, diff)
    assert "amount_currency MKD → EUR: https://mbank.mk/loans" in text
    # "publish" in scripts/local-nbrm.sh can validate one reading more than once
    assert pipeline.validate(store, reading, LATER).corrected == reading.corrected

    reading, diff, _ = run(LATER, portal_says(currencyDescription="ЕУР"))  # the portal is fixed
    assert not diff.needs_review and M_BANKA_LOAN not in reading.corrected

    reading, diff, _ = run(LATER, portal_says(maxAmount=35000.0))  # another value: ask a person
    assert [new.id for _, new in diff.changed] == [M_BANKA_LOAN]
    assert M_BANKA_LOAN not in reading.corrected and amount() == (32000, "EUR")


def test_a_corrected_term_keeps_the_id(store):
    """A new id would remove the loan on the first day that its page cannot be read."""
    shutil.copy(ROOT / "data" / "corrections.yaml", store.data)
    for known in store.corrections().values():
        if "term_max_months" in known.set:
            assert "id" not in known.set, known.offer


HALK_DEPOSIT = "halk-deposit-term-{}-fixed-36m-from-50-139792"


def test_a_known_spreadsheet_error_stays_corrected(store, run):
    """Халкбанк's file has 50 МКД for this deposit; its page says 50 ЕУР. GitHub reads the file."""
    shutil.copy(ROOT / "data" / "corrections.yaml", store.data)
    wrong, right = HALK_DEPOSIT.format("mkd"), HALK_DEPOSIT.format("eur")

    def file_says(currency="МКД ", minimum=50, rate=3):
        book = load_workbook(FIXTURES / "halk_deposits.xlsx")
        text = (
            "За клиенти приматели на плата/пензија; Рочна или месечна исплата на камата; "
            "со можност за дополнителни уплати"
        )
        link = "https://www.halkbank.mk/moj-depozit.nspx"
        cells = ("Халкбанк АД Скопје", "Фиксна", currency, minimum, 36, rate, text, link)
        for column, value in enumerate(cells, start=1):
            book.worksheets[0].cell(row=19, column=column, value=value)
        content = io.BytesIO()
        book.save(content)

        def handler(request):
            if request.url.path.endswith("Halk_Depozitni_Proizvodi.xlsx"):
                return httpx.Response(200, content=content.getvalue())
            return refuse_local(request)

        return handler

    def published():
        offers = {o.id: o for o in store.offers()}
        assert wrong not in offers
        offer = offers[right]
        return offer.rate, offer.currency, offer.amount_min, offer.amount_currency

    def check(handler):
        return run(LATER, handler, where=frozenset({"github"}))

    run(accept=True, handler=file_says(), where=frozenset({"github"}))
    assert published() == (3, "EUR", 50, "EUR")

    reading, diff, _ = check(file_says())  # the next day the file repeats its error
    assert not diff.needs_review and published() == (3, "EUR", 50, "EUR")
    assert list(reading.corrected) == [wrong]
    assert f"id {wrong} → {right}, currency MKD → EUR" in run_report(store, reading, diff)
    assert next(o for o in store.offers() if o.id == right).checked_at == LATER

    reading, diff, _ = check(file_says("ЕУР"))  # the bank corrects its file
    assert not diff.needs_review and not reading.corrected

    _, diff, _ = check(file_says(rate=3.1))  # a new rate waits for a person, on the same offer
    assert [(new.id, new.rate) for _, new in diff.changed] == [(right, 3.1)]
    assert not diff.new and not diff.removed and published() == (3, "EUR", 50, "EUR")


def test_doubtful_amounts_are_listed_and_not_changed(store, run):
    reading, diff, _ = run(accept=True)  # without data/corrections.yaml
    offer = next(o for o in store.offers() if o.id == M_BANKA_LOAN)
    assert (offer.amount_max, offer.amount_currency) == (32000, "MKD")
    text = run_report(store, reading, diff)
    assert "## Amounts that look implausible" in text
    assert "32,000 MKD | a household loan up to about 520 EUR | yes |" in text


def test_a_real_inconsistency_is_held_back(store, run):
    # The portal lists two fixed-rate НЛБ loans with a yearly cost below their own rate.
    reading, _, _ = run(accept=True)
    found = [r for r in reading.rejected if "published ЕКС" in r.problems[0]]
    assert [(r.offer.institution_id, r.offer.rate) for r in found] == [
        ("nlb", 5.7),
        ("nlb", 7.3),
    ]
    assert not {r.offer.id for r in reading.rejected} & {o.id for o in store.offers()}


def test_stale_after_thirty_days(make_offer):
    fresh = make_offer(id="a", checked_at=NOW - timedelta(days=30))
    old = make_offer(id="b", checked_at=NOW - timedelta(days=31))
    current, stale = split_by_age([old, fresh], NOW)
    assert [(o.id, o.status) for o in current] == [("a", "published")]
    assert [(o.id, o.status) for o in stale] == [("b", "stale")]


def test_report_on_the_published_apr(make_offer):
    two_rates = {
        "rate": 3.3,
        "rate_type": "combined",
        "term_max_months": 360,
        "conditions": "3,30% фиксна во првите 10 години, 5,096% променлива во останатиот период",
    }
    offers = [
        make_offer(id="low", apr_published=3.35, **two_rates),
        make_offer(id="same", apr_published=4.06, **two_rates),
        make_offer(id="silent", rate_type="combined", apr_published=4.5),
    ]
    shown = [Example(4.06, 360, 3.3, 5.096), Example(9.99, 240, 3.3)]
    reading = pipeline.Reading(
        started_at=NOW,
        offers=[apr.checked(o) for o in offers],
        examples={"low": shown, "same": shown},
    )
    low, page, unchecked = "\n".join(apr_section(reading)).split("\n## ")[1:]
    assert "`low`" in low and "| 3.35 | 4.06 |" in low and "`same`" not in low
    assert "2 offers, 1 different" in page and "| 3.35 | 4.06 |" in page and "9.99" not in page
    assert "`silent`" in unchecked and "`low`" not in unchecked


def test_the_page_ranks_by_our_value_when_the_published_one_is_too_low(make_offer):
    low = apr.checked(
        make_offer(
            rate=2.9,
            rate_type="combined",
            term_max_months=360,
            conditions="2,90% фиксна во првите 5 години; 4,896% променлива во останатиот период",
            apr_published=3.43,
        )
    )
    assert apr_text(low) == "≈ 4,26%"
    assert apr_text(make_offer(apr_published=3.99)) == "3,99%"


def test_old_snapshots_are_deleted(tmp_path):
    for name in ("2026-12-09", "2026-12-10", "2026-12-24", "old.example", "new.example"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "page").write_text("x")
    long_ago = (NOW - timedelta(days=20)).timestamp()
    os.utime(tmp_path / "old.example", (long_ago, long_ago))
    os.utime(tmp_path / "new.example", (NOW.timestamp(), NOW.timestamp()))
    assert cli.delete_old_snapshots(tmp_path, NOW.date()) == ["2026-12-09", "old.example"]
    assert {p.name for p in tmp_path.iterdir()} == {"2026-12-10", "2026-12-24", "new.example"}
    assert cli.delete_old_snapshots(tmp_path / "none", NOW.date()) == []


def test_published_files(store, run):
    run(accept=True)
    (store.data / "manual").mkdir()
    (store.data / "manual" / "one-leasing.yaml").write_text(
        "offers:\n  - {id: one-leasing-car, kind: leasing, segment: vehicle, product: Лизинг, "
        "currency: EUR, rate: 6, rate_type: fixed, term_max_months: 60, "
        f"source_url: 'https://www.oneleasing.mk/', checked_at: '{NOW.isoformat()}'}}\n"
    )
    counts = build(store, NOW)

    def items(name):
        content = json.loads((store.root / "v1" / name).read_text("utf-8"))
        assert content["count"] == len(content["items"])
        return content["items"]

    loans = TypeAdapter(list[Offer]).validate_python(items("loans.json"))
    split = [i for s in ("firm", "consumer", "housing") for i in items(f"loans/{s}.json")]
    assert len(loans) == counts["loans"] == len(split)
    (lease,) = items("leasing.json")
    assert (lease["status"], lease["apr_estimate"]["value"]) == ("manual", 6.17)
    assert all(len(s["points"]) == 1 for s in items("market/latest.json"))
    meta = Meta.model_validate_json((store.root / "v1/meta.json").read_bytes())
    assert meta.generated_at == NOW
    assert not (store.root / "v1/grants.json").exists()
    page = (store.root / "index.html").read_text("utf-8")
    assert "$" not in page and "24.12.2026, 12:00 UTC" in page

    # The same data builds the same bytes.
    first = {p: p.read_bytes() for p in (store.root / "v1").rglob("*.json")}
    build(store, NOW)
    assert first == {p: p.read_bytes() for p in (store.root / "v1").rglob("*.json")}

    # Once nothing confirms them, all offers leave the main files.
    late = build(store, NOW + timedelta(days=60))
    assert late["loans"] == late["deposits"] == 0
    assert len(items("loans-stale.json")) == counts["loans"]


def test_openapi_matches_the_published_files(store, run):
    run(accept=True)
    build(store, NOW)
    document = yaml.safe_load((store.root / "openapi.yaml").read_text("utf-8"))
    for path, item in document["paths"].items():
        assert (store.root / path.lstrip("/")).exists(), path
        content = item["get"]["responses"]["200"]["content"]["application/json"]
        assert content["example"]
    names = set(document["components"]["schemas"])
    references = set()

    def collect(node):
        if isinstance(node, dict):
            if "$ref" in node:
                references.add(node["$ref"].rsplit("/", 1)[-1])
            node = node.values()
        if not isinstance(node, str) and hasattr(node, "__iter__"):
            for child in node:
                collect(child)

    collect(document)
    assert references <= names


def test_openapi_examples_are_valid(store, run):
    run(accept=True)
    build(store, NOW)
    paths = yaml.safe_load((store.root / "openapi.yaml").read_text("utf-8"))["paths"]
    for name in ("loans", "deposits", "leasing", "loans/firm", "deposits-stale"):
        get = paths[f"/v1/{name}.json"]["get"]
        (example,) = get["responses"]["200"]["content"]["application/json"]["example"]["items"]
        Offer.model_validate(example)


def test_feed(make_offer):
    change = Change(
        id="0123456789ab",
        date=NOW.date(),
        type="rate",
        institution_id="nlb",
        institution="НЛБ банка",
        offer_id="x",
        kind="loan",
        segment="housing",
        product="A & B",
        old=4.1,
        new=3.9,
        source_url="https://www.nlb.mk/?a=1&b=2",
        text_mk="A < B",
    )
    feed = ET.fromstring(atom_feed([change]))
    ns = {"a": "http://www.w3.org/2005/Atom"}
    assert feed.findtext("a:entry/a:title", namespaces=ns) == "A < B"
    assert feed.findtext("a:updated", namespaces=ns) == "2026-12-24T05:00:00+00:00"
    assert ET.fromstring(atom_feed([])).findall("a:entry", ns) == []


def test_command_line(store, make_fetcher, monkeypatch, capsys):
    monkeypatch.setattr(pipeline.nbrm_market, "FIRST_MONTH", "2026-11")
    monkeypatch.setattr(confirm, "RATE_LISTS", {})
    monkeypatch.setattr(pipeline, "Fetcher", lambda *_, **__: make_fetcher())
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    for name in ("CI", "GITHUB_ACTIONS"):  # the tests themselves run in a workflow too
        monkeypatch.delenv(name, raising=False)
    root = ["--root", str(store.root)]
    assert cli.main([*root, "validate"]) == 1
    assert "fetch" in capsys.readouterr().err
    assert cli.main([*root, "run", "--accept-changes"]) == 0
    assert "# Run report 2026-12-24" in capsys.readouterr().out
    assert not (store.out / "pull_request.md").exists()
    assert cli.main([*root, "build", "--data-only"]) == 0


def test_a_lost_purpose_phrase_goes_to_the_review_request(store, make_fetcher, monkeypatch):
    """The commands of scripts/daily.sh, on the day a phrase is gone from ЦКБ's page."""
    offer_id = "ckb-loan-firm-rast"
    phrase = "Финансирање инвестиции, набавка на опрема и транспортни средства"
    page = {"handler": answer, "now": NOW}

    def reworded(request):
        text = answer(request)
        if "ccbank.mk" not in request.url.host:
            return text
        return httpx.Response(200, text=text.text.replace(phrase, "Развој на бизнисот"))

    monkeypatch.setattr(pipeline, "Fetcher", lambda *_, **__: make_fetcher(page["handler"]))
    monkeypatch.setattr(cli, "_now", lambda: page["now"])
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    def mkfin(*command):
        assert cli.main(["--root", str(store.root), *command]) == 0

    def published():
        items = json.loads((store.root / "v1/loans/firm.json").read_text("utf-8"))["items"]
        return next(i for i in items if i["id"] == offer_id)

    mkfin("run", "--accept-changes")
    before = published()
    assert (before["purposes"], before["purpose_text"]) == (["investment"], phrase)

    page |= {"handler": reworded, "now": LATER}
    for command in ("fetch", "validate", "build"):
        mkfin(command)
    # main: the offer stays as it was and is not confirmed, the others are.
    assert published() == before
    assert {o.checked_at for o in store.offers() if o.id != offer_id} == {LATER}
    assert store.changes() == []
    # the request, and the run report, name what was lost.
    for name in ("pull_request.md", "report.md"):
        body = (store.out / name).read_text("utf-8")
        assert "condition: purposes | investment | –" in body
        row = next(line for line in body.splitlines() if phrase in line)
        assert offer_id in row and "| investment |" in row and before["source_url"] in row

    # the review branch: merging it is what removes the purpose.
    mkfin("build", "--accept-changes", "--stamp", "keep")
    after = published()
    assert (after["purposes"], after["purpose_text"]) == (None, None)
    (entry,) = store.changes()
    assert (entry.type, entry.field, entry.old, entry.new) == (
        "condition",
        "purposes",
        "investment",
        None,
    )
    assert "промени намената за „Бизнис кредит – Раст“" in entry.text_mk


# --- where each source is read ---

NBRM = {"nbrm-exchange-rate", "nbrm-interest-rates", "nbrm-portal-deposits", "nbrm-portal-loans"}
LOCAL = NBRM | {"ttk-firm-loans", "ttk-household-loans", "silk-road-household-loans"}
LOCAL_HOSTS = ("nbrm.mk", "ttk.com.mk", "srb.mk")


def refuse_local(request):
    """НБРМ, ТТК and Силк Роуд do not answer GitHub's servers."""
    assert not request.url.host.endswith(LOCAL_HOSTS), f"asked: {request.url}"
    return answer(request)


def only_local(request):
    """The local sources, and the bank pages that confirm the portal's rates."""
    url = str(request.url)
    assert "KreditiranjeKategorija" not in url and not url.endswith(".xlsx"), url
    return answer(request)


def test_what_is_read_locally():
    assert {i for i, place in pipeline.runs_on().items() if place == "local"} == LOCAL


@pytest.mark.parametrize("name", ["CI", "GITHUB_ACTIONS"])
def test_a_workflow_reads_only_the_banks(name):
    assert pipeline.places(None, {name: "true"}) == {"github"}
    assert pipeline.places("local", {name: "true"}) == set()
    assert pipeline.places(None, {}) == {"github", "local"}
    assert pipeline.places("local", {}) == {"local"}


def test_a_workflow_leaves_local_data_alone(store, run):
    run(accept=True)
    before, market = store.offers(), store.market()
    reading, diff, _ = run(LATER, refuse_local, where=frozenset({"github"}))
    assert not LOCAL & {s.id for s in reading.sources}
    assert not diff.needs_review
    kept = [o for o in before if o.source in LOCAL]
    assert {o.source for o in kept} == {
        "nbrm-portal-deposits",
        "nbrm-portal-loans",
        "silk-road-household-loans",
        "ttk-firm-loans",
        "ttk-household-loans",
    }
    assert kept == [o for o in store.offers() if o.source in LOCAL]
    assert store.market() == market
    for status in store.sources().values():
        assert status.status == "ok"
        assert status.last_success == (NOW if status.id in LOCAL else LATER)


def test_the_local_run_leaves_the_other_banks_alone(store, run):
    run(accept=True)
    reading, diff, _ = run(LATER, only_local, where=frozenset({"local"}))
    assert {s.id for s in reading.sources} == LOCAL
    assert {s.status for s in reading.sources} == {"ok"}
    assert len(reading.market) == 45 and not diff.needs_review
    for status in store.sources().values():
        assert status.last_success == (LATER if status.id in LOCAL else NOW)


def test_the_local_run_asks_nbrm_once_for_each_address(run):
    asked = []

    def count(request):
        if "nbrm.mk" in request.url.host:
            asked.append((request.method, str(request.url), request.content))
        return answer(request)

    run(handler=count, where=frozenset({"local"}))
    assert len(asked) > 5 and len(asked) == len(set(asked))


def test_meta_shows_where_and_when(store, run):
    run(accept=True)
    run(LATER, refuse_local, where=frozenset({"github"}))
    build(store, LATER)
    sources = json.loads((store.root / "v1/meta.json").read_text("utf-8"))["sources"]
    shown = {s["id"]: (s["runs_on"], s["last_success"][:10]) for s in sources}
    assert shown == {
        i: ("local", "2026-12-24") if i in LOCAL else ("github", "2026-12-25")
        for i in pipeline.runs_on()
    }


def test_no_issue_for_a_source_that_was_not_read(store, run):
    def down(request):
        refused = request.url.host.endswith(LOCAL_HOSTS)
        return httpx.Response(403) if refused else answer(request)

    run(accept=True)
    run(LATER, down, where=frozenset({"local"}))  # failed on the maintainer's computer
    run(LATER, refuse_local, where=frozenset({"github"}))
    failing = {s.id for s in store.sources().values() if s.status == "failing"}
    assert failing == LOCAL
    assert plan_issues(store.sources().values(), {}) == []


def test_the_command_line_in_a_workflow(store, make_fetcher, monkeypatch, capsys):
    monkeypatch.setattr(pipeline, "Fetcher", lambda *_, **__: make_fetcher(refuse_local))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    root = ["--root", str(store.root)]
    assert cli.main([*root, "fetch"]) == 0
    assert "not read in this run: nbrm-exchange-rate" in capsys.readouterr().out
    assert cli.main([*root, "fetch", "--only", "local"]) == 1
    assert "not read in a workflow" in capsys.readouterr().err


# --- generated_at: sites download the data again only when it moves ---


@pytest.fixture
def published(store, run, monkeypatch):
    """Data published at NOW. Returns a build at LATER, which gives the new generated_at."""
    run(accept=True)
    build(store, NOW)
    monkeypatch.setattr(cli, "_now", lambda: LATER)

    def rebuild(*options):
        assert cli.main(["--root", str(store.root), "build", *options]) == 0
        content = (store.root / "v1/meta.json").read_bytes()
        return Meta.model_validate_json(content).generated_at

    return rebuild


def lower_a_rate(rows):
    rows[0]["nominalInterestRate"] -= 0.5


@pytest.mark.parametrize("options", [["--data-only"], ["--accept-changes"], []])
def test_a_rebuild_without_a_change_keeps_generated_at(store, published, options):
    def files():
        return {p: p.read_bytes() for p in store.root.rglob("*") if p.is_file()}

    before = files()
    assert published(*options) == NOW
    assert files() == before


@pytest.mark.parametrize("options", [["--data-only"], ["--accept-changes", "--data-only"]])
def test_a_manual_correction_moves_generated_at(store, published, options):
    first, *rest = store.offers()
    store.save_offers([first.model_copy(update={"rate": first.rate + 0.1}), *rest])
    assert published(*options) == LATER
    assert store.changes() == []


def test_an_accepted_review_moves_generated_at(store, run, published):
    # The daily check: the changed rate waits, and only the review branch has it.
    reading, diff, _ = run(handler=edited(lower_a_rate))
    assert len(diff.changed) == 1
    pipeline.save_reading(store, reading)
    assert published() == NOW  # the same dates as before, so main did not change
    assert (store.out / "pull_request.md").exists()
    assert published("--accept-changes", "--stamp", "keep") == NOW
    assert len(json.loads((store.root / "v1/changes.json").read_text("utf-8"))["items"]) == 1
    # Merging it runs scripts/after-merge.sh.
    assert published("--data-only") == NOW
    assert published("--data-only", "--stamp", "new") == LATER


def test_accepting_changes_by_hand_moves_generated_at(store, run, published):
    reading, diff, _ = run(handler=edited(lower_a_rate))
    assert len(diff.changed) == 1
    pipeline.save_reading(store, reading)
    assert published("--accept-changes") == LATER  # "make accept"
    assert len(store.changes()) == 1


def test_a_new_check_moves_generated_at(run, published):
    run(LATER)
    assert published("--data-only") == LATER


# --- the data in this repository ---


def test_repository_data_is_valid():
    from mkfin.store import Store

    real = Store(ROOT)
    institutions = real.institutions()
    kinds = [i.type for i in institutions.values()]
    assert (kinds.count("bank"), kinds.count("savings_house"), kinds.count("leasing")) == (13, 2, 7)
    for institution in institutions.values():
        if institution.collection == "manual":
            assert (real.data / "manual" / f"{institution.id}.yaml").exists()
    offers = real.offers() + real.manual_offers()
    assert {o.institution_id for o in offers} <= set(institutions)
    assert len({o.id for o in offers}) == len(offers)
    assert not {(o.id, o.rate) for o in offers} & set(real.held())
    corrections = real.corrections()
    assert not [o.id for o in offers if o.id in corrections and corrections[o.id].fits(o)]
    real.changes()
    for name in SCHEMAS:
        assert (ROOT / "schema" / f"{name}.json").exists()
