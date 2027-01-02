"""scripts/after-merge.sh, against a real git repository without a network."""

import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import NOW, ROOT

from mkfin.build import build
from mkfin.store import Store


class Clone:
    def __init__(self, root: Path) -> None:
        self.root, self.store = root, Store(root)

    def run(self, *command: str) -> str:
        env = os.environ | {
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "PYTHONPATH": str(ROOT),
            "RETRY_AFTER": "0",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
        done = subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout.strip()

    def git(self, *args: str) -> str:
        return self.run("git", *args)

    def commit(self, message: str) -> str:
        self.git("add", "-A")
        self.git("commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def set_rate(self, offer_id: str, rate: float) -> None:
        offers = self.store.offers()
        self.store.save_offers(
            [o.model_copy(update={"rate": rate}) if o.id == offer_id else o for o in offers]
        )

    def published(self) -> tuple[str, dict[str, float]]:
        api = self.root / "v1"
        loans = json.loads((api / "loans.json").read_text("utf-8"))["items"]
        time = json.loads((api / "meta.json").read_text("utf-8"))["generated_at"]
        return time, {o["id"]: o["rate"] for o in loans}


@pytest.fixture
def clone(tmp_path, store, make_offer) -> Clone:
    """main with two published loans."""
    root = store.root
    (root / ".gitignore").write_text("origin.git\n__pycache__\n")
    work = Clone(root)
    # Far apart in the files, as offers of two banks are.
    store.save_offers(
        [make_offer(id="nlb-a"), make_offer(id="ttk-b", institution_id="ttk", rate=5.0)]
    )
    build(store, NOW)
    work.git("init", "--bare", "-b", "main", "origin.git")
    work.git("init", "-b", "main")
    work.git("config", "user.name", "test")
    work.git("config", "user.email", "test@example.com")
    work.git("remote", "add", "origin", str(tmp_path / "origin.git"))
    work.commit("start")
    work.git("push", "-u", "origin", "main")
    return work


def after_merge(clone: Clone, before: str) -> str:
    return clone.run("bash", str(ROOT / "scripts" / "after-merge.sh"), before)


@pytest.mark.parametrize("how", ["--no-ff", "--squash"])
def test_a_merged_review_gets_a_new_time_without_a_conflict(clone, how):
    clone.git("switch", "-c", "data-changes")
    clone.set_rate("nlb-a", 3.9)
    build(clone.store, NOW + timedelta(minutes=1), "keep")
    clone.commit("Changes")

    # While the request is open, the other machine commits its check to main.
    clone.git("switch", "main")
    clone.set_rate("ttk-b", 5.2)
    later = NOW + timedelta(hours=3)
    build(clone.store, later)
    before = clone.commit("data: another check")

    clone.git("merge", how, "data-changes")  # fails on a conflict
    if how == "--squash":
        clone.git("commit", "-m", "Changes (#1)")
    clone.git("push", "origin", "main")
    assert clone.published() == ("2026-12-24T15:00:00Z", {"nlb-a": 3.9, "ttk-b": 5.2})

    after_merge(clone, before)
    time, rates = clone.published()
    assert time != "2026-12-24T15:00:00Z" and rates == {"nlb-a": 3.9, "ttk-b": 5.2}
    assert clone.git("status", "--porcelain") == ""
    assert clone.git("rev-parse", "HEAD") == clone.git("ls-remote", "origin", "main").split()[0]
    assert clone.git("diff", "--name-only", "HEAD~1").split() == ["index.html", "v1/meta.json"]

    assert "up to date" in after_merge(clone, before)  # a second run adds nothing
    assert clone.published()[0] == time


def head(clone: Clone) -> str:
    return clone.git("ls-remote", "origin", "main").split()[0]


def test_only_data_changed(clone):
    before = clone.git("rev-parse", "HEAD")
    clone.set_rate("nlb-a", 3.9)
    pushed = clone.commit("a correction in data/")
    clone.git("push", "origin", "main")
    assert clone.published() == ("2026-12-24T12:00:00Z", {"nlb-a": 4.1, "ttk-b": 5.0})

    after_merge(clone, before)
    time, rates = clone.published()
    assert time != "2026-12-24T12:00:00Z" and rates == {"nlb-a": 3.9, "ttk-b": 5.0}
    assert clone.git("status", "--porcelain") == ""
    assert clone.git("rev-parse", "HEAD~1") == pushed
    assert clone.git("rev-parse", "HEAD") == head(clone)

    rebuilt = head(clone)
    for start in (before, pushed):  # a second run, and a run for the rebuild itself: no loop
        assert "up to date" in after_merge(clone, start)
    assert head(clone) == rebuilt and clone.published()[0] == time


def test_a_push_that_rebuilt_everything_is_left_alone(clone):
    """The local job, the daily check and "make accept" build before they push."""
    before = clone.git("rev-parse", "HEAD")
    clone.set_rate("nlb-a", 3.9)
    build(clone.store, NOW + timedelta(hours=3))
    pushed = clone.commit("data: НБРМ update")
    clone.git("push", "origin", "main")
    assert "up to date" in after_merge(clone, before)
    assert head(clone) == pushed
    assert clone.published()[0] == "2026-12-24T15:00:00Z"


@pytest.mark.parametrize("path", ["data/review.yaml", "mkfin/http.py"])
def test_a_push_that_changes_nothing_published(clone, path):
    before = clone.git("rev-parse", "HEAD")
    (clone.root / path).parent.mkdir(exist_ok=True)
    (clone.root / path).write_text("# a comment\n")
    pushed = clone.commit("a comment")
    clone.git("push", "origin", "main")
    assert "up to date" in after_merge(clone, before)
    assert head(clone) == pushed
    assert clone.published()[0] == "2026-12-24T12:00:00Z"


def test_a_new_page_or_schema_keeps_the_time(clone):
    """Sites download the data again when the time moves, and the data is the same."""
    before = clone.git("rev-parse", "HEAD")
    (clone.root / "v1" / "schema" / "offer.json").write_text("{}")
    (clone.root / "index.html").write_text("the page of an older version")
    clone.commit("code that builds another page and schema")
    clone.git("push", "origin", "main")
    after_merge(clone, before)
    changed = clone.git("diff", "--name-only", "HEAD~1").split()
    assert changed == ["index.html", "v1/schema/offer.json"]
    assert clone.git("rev-parse", "HEAD") == head(clone)
    assert clone.published()[0] == "2026-12-24T12:00:00Z"
