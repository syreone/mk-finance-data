"""Issues for failing sources, through the ``gh`` command of the daily workflow."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from mkfin.models import SourceStatus

PREFIX = "Source failing: "
LABEL = "source-failing"


@dataclass(frozen=True)
class IssueAction:
    kind: str  # "open", "update" or "close"
    title: str
    body: str
    number: int | None = None


def plan_issues(statuses: Iterable[SourceStatus], open_issues: dict[str, int]) -> list[IssueAction]:
    """One issue per failing source; closed again once the source answers.

    Sources that the daily workflow does not read are not its business.
    """
    actions = []
    for status in statuses:
        if status.runs_on == "local":
            continue
        title = PREFIX + status.name
        number = open_issues.get(title)
        if status.status == "failing":
            last = f"{status.last_success:%Y-%m-%d %H:%M} UTC" if status.last_success else "never"
            body = (
                f"The daily check could not read [{status.name}]({status.url}).\n\n"
                f"- Error: `{(status.error or 'unknown').replace('`', '')}`\n"
                f"- Last success: {last}\n\n"
                "Its published offers were left as they are and go stale 30 days after their last "
                "confirmation. This issue closes by itself when the source answers again."
            )
            actions.append(IssueAction("update" if number else "open", title, body, number))
        elif number:
            actions.append(IssueAction("close", title, "The source answers again.", number))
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
