import json

from mkfin.github import LABEL, PARTLY, PREFIX, plan_issues, sync_issues
from mkfin.models import SourceStatus


def status(name, state, error=None):
    return SourceStatus(id=name, name=name, url="https://x.mk/", status=state, error=error)


def test_open_update_and_close():
    statuses = [
        status("A", "failing", "HTTP 503 `x`"),
        status("B", "failing"),
        status("C", "ok"),
        status("D", "ok"),
    ]
    actions = plan_issues(statuses, {f"{PREFIX}B": 7, f"{PREFIX}C": 8})
    assert [(a.kind, a.title, a.number) for a in actions] == [
        ("open", f"{PREFIX}A", None),
        ("update", f"{PREFIX}B", 7),
        ("close", f"{PREFIX}C", 8),
    ]
    assert "`HTTP 503 x`" in actions[0].body and "Last success: never" in actions[0].body


def test_loans_that_could_not_be_read_have_their_own_issue():
    partly = status("A", "ok", "1 offers could not be read: x")
    (opened,) = plan_issues([partly], {})
    assert (opened.kind, opened.title) == ("open", f"{PARTLY}A")
    assert "1 offers could not be read: x" in opened.body
    # The whole source fails: one issue closes and the other opens.
    actions = plan_issues([status("A", "failing")], {f"{PARTLY}A": 3})
    assert [(a.kind, a.title) for a in actions] == [("open", f"{PREFIX}A"), ("close", f"{PARTLY}A")]
    actions = plan_issues([status("A", "ok")], {f"{PARTLY}A": 3})
    assert [(a.kind, a.number) for a in actions] == [("close", 3)]


def test_sync_calls_gh():
    calls = []

    def gh(*args):
        calls.append(args)
        return json.dumps([{"number": 8, "title": f"{PREFIX}C"}]) if args[1] == "list" else ""

    sync_issues([status("A", "failing"), status("C", "ok")], gh)
    assert [c[:2] for c in calls] == [
        ("issue", "list"),
        ("label", "create"),
        ("issue", "create"),
        ("issue", "close"),
    ]
    assert LABEL in calls[2]
