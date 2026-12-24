from datetime import date

from mkfin.changes import changed_fields, compare, percent_mk, rematch, to_entries
from mkfin.models import Fee

DAY = date(2026, 12, 24)
ANSWERED = {("nbrm-portal-loans", "nlb")}


def entries(store, old, new, answered=ANSWERED):
    return to_entries(compare(old, new, answered), store.institutions(), DAY)


def test_only_the_date_moved(make_offer):
    old, new = make_offer(), make_offer(checked_at="2026-12-25T10:00:00Z")
    diff = compare([old], [new], ANSWERED)
    assert diff.confirmed == [new]
    assert not diff.needs_review


def test_rate_cut_sentence(store, make_offer):
    (entry,) = entries(store, [make_offer()], [make_offer(rate=3.9)])
    assert (entry.type, entry.field, entry.old, entry.new) == ("rate", "rate", 4.1, 3.9)
    assert entry.text_mk == (
        "НЛБ банка ја намали каматата на станбени кредити во денари од 4,10% на 3,90%"
    )


def test_deposit_rise_sentence(store, make_offer):
    values = {"kind": "deposit", "segment": "term", "term_max_months": 12, "currency": "EUR"}
    (entry,) = entries(store, [make_offer(**values, rate=2)], [make_offer(**values, rate=2.25)])
    assert entry.text_mk == (
        "НЛБ банка ја зголеми каматата на орочени депозити на 12 месеци во евра од 2,00% на 2,25%"
    )


def test_a_fee_and_a_condition(store, make_offer):
    fee = Fee(name="Обработка", percent=1, period="one_off")
    found = entries(store, [make_offer()], [make_offer(fees=[fee], secured=True)])
    assert [(e.type, e.field, e.old, e.new) for e in found] == [
        ("condition", "secured", None, "да"),
        ("fee", "fees", None, "Обработка 1,00%"),
    ]
    assert found[1].text_mk.startswith("НЛБ банка промени надоместоците за станбени кредити")


def test_the_yearly_cost_is_not_repeated_when_the_rate_moved(store, make_offer):
    old, new = make_offer(apr_published=5), make_offer(rate=3.9, apr_published=4.8)
    assert [e.field for e in entries(store, [old], [new])] == ["rate"]
    (entry,) = entries(store, [old], [make_offer(apr_published=4.8)])
    assert "го намали вкупниот трошок (ЕКС) за" in entry.text_mk


def test_new_and_removed(store, make_offer):
    old = make_offer()
    new = make_offer(id="nlb-loan-firm", segment="firm", product="Кредит за фирми")
    found = entries(store, [old], [new])
    assert sorted(e.type for e in found) == ["new", "removed"]
    assert any("објави нова понуда: „Кредит за фирми“" in e.text_mk for e in found)
    assert any("повеќе не ја објавува понудата" in e.text_mk for e in found)


def test_a_silent_source_changes_nothing(make_offer):
    diff = compare([make_offer()], [], set())
    assert diff.untouched == [make_offer()]
    assert not diff.needs_review


def test_a_rejected_value_does_not_remove_the_offer(make_offer):
    diff = compare([make_offer()], [], ANSWERED, {"nlb-loan-housing"})
    assert diff.untouched and not diff.removed


def test_a_reworded_offer_keeps_its_id(make_offer):
    old = make_offer(conditions="Со осигурување")
    new = make_offer(id="nlb-loan-housing-abc", conditions="Со животно осигурување")
    diff = compare([old], [new], ANSWERED)
    assert not diff.new and not diff.removed
    ((before, after),) = diff.changed
    assert after.id == before.id == old.id
    assert changed_fields(before, after) == ["conditions"]


def test_ambiguous_offers_are_not_paired(make_offer):
    old = {"a": make_offer(id="a")}
    new = {"b": make_offer(id="b"), "c": make_offer(id="c")}
    assert set(rematch(old, new)) == {"b", "c"}


def test_percent_format():
    assert [percent_mk(v) for v in (4.1, 0.375, 10)] == ["4,10%", "0,375%", "10,00%"]
