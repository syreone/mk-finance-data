"""Issues for sources and loans that cannot be read, through ``gh`` in the daily workflow."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from mkfin.models import SourceStatus

PREFIX = "Source failing: "
PARTLY = "Loans not read: "
LABEL = "source-failing"


@dataclass(frozen=True)
class IssueAction:
    kind: str  # "open", "update" or "close"
    title: str
    body: str
    number: int | None = None


def plan_issues(statuses: Iterable[SourceStatus], open_issues: dict[str, int]) -> list[IssueAction]:
    """One issue per source that fails, or that could not read all its loans; closed again once
    the source answers in full.

    Sources that the daily workflow does not read are not its business.
    """
    actions = []
    for status in statuses:
        if status.runs_on == "local":
            continue
        failing = status.status == "failing"
        last = f"{status.last_success:%Y-%m-%d %H:%M} UTC" if status.last_success else "never"
        page = f"[{status.name}]({status.url})"
        error = f"- Error: `{(status.error or 'unknown').replace('`', '')}`\n"
        bodies = {
            PREFIX: f"The daily check could not read {page}.\n\n{error}- Last success: {last}\n\n"
            "Its published offers were left as they are and go stale 30 days after their last "
            "confirmation. This issue closes by itself when the source answers again.",
            PARTLY: f"The daily check could not read every loan of {page}.\n\n{error}\n"
            "These loans were left as they are and go stale 30 days after their last "
            "confirmation; the others were checked as usual. Compare the page with the loan's "
            "`PageSpec`. This issue closes by itself when they can be read again.",
        }
        wanted = PREFIX if failing else PARTLY if status.error else None
        for prefix, body in bodies.items():
            title = prefix + status.name
            number = open_issues.get(title)
            if prefix == wanted:
                actions.append(IssueAction("update" if number else "open", title, body, number))
            elif number:
                done = "The source answers again." if not failing else "The whole source fails now."
                actions.append(IssueAction("close", title, done, number))
    return actions


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def sync_issues(
    statuses: Iterable[SourceStatus], gh: Callable[..., str] = _gh
) -> list[IssueAction]:
    listed = json.loads(
        gh(
            "issue",
            "list",
            "--label",
            LABEL,
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,title",
        )
    )
    actions = plan_issues(statuses, {i["title"]: i["number"] for i in listed})
    if any(a.kind == "open" for a in actions):
        gh(
            "label",
            "create",
            LABEL,
            "--force",
            "--color",
            "B60205",
            "--description",
            "A source could not be read by the daily check",
        )
    for action in actions:
        if action.kind == "open":
            gh("issue", "create", "--title", action.title, "--body", action.body, "--label", LABEL)
        elif action.kind == "update":
            gh("issue", "edit", str(action.number), "--body", action.body)
        else:
            gh("issue", "close", str(action.number), "--comment", action.body)
    return actions
