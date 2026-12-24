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

    assert "already moved" in after_merge(clone, before)  # a second run adds nothing
    assert clone.published()[0] == time


def test_a_push_without_new_data_keeps_the_time(clone):
    before = clone.git("rev-parse", "HEAD")
    (clone.root / "v1" / "schema" / "offer.json").write_text("{}")
    clone.commit("a schema")
    clone.git("push", "origin", "main")
    assert "no published data changed" in after_merge(clone, before)
    assert clone.published()[0] == "2026-12-24T12:00:00Z"
