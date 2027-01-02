"""Command line: ``python -m mkfin fetch | validate | build | report | run | issues``."""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from mkfin import pipeline, report
from mkfin.build import build
from mkfin.github import sync_issues
from mkfin.http import SourceError
from mkfin.store import Store

KEEP_SNAPSHOTS = timedelta(days=14)


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def delete_old_snapshots(folder: Path, today: date) -> list[str]:
    """Remove the days older than ``KEEP_SNAPSHOTS``, by the date in the folder name."""
    old = []
    for path in sorted(folder.glob("*")):
        try:
            day = date.fromisoformat(path.name)
        except ValueError:  # the first runs named folders after sites: go by their age
            day = datetime.fromtimestamp(path.stat().st_mtime, UTC).date()
        if path.is_dir() and not path.is_symlink() and today - day > KEEP_SNAPSHOTS:
            shutil.rmtree(path)
            old.append(path.name)
    return old


def cmd_fetch(store: Store, args: argparse.Namespace) -> int:
    now = _now()
    where = pipeline.places(args.only)
    skipped = sorted(i for i, place in pipeline.runs_on().items() if place not in where)
    if not where:
        raise SourceError(f"these sources are not read in a workflow: {', '.join(skipped)}")
    snapshots = store.root / "snapshots"
    if deleted := delete_old_snapshots(snapshots, now.date()):
        print(f"old snapshots deleted: {', '.join(deleted)}")
    reading = pipeline.fetch(store, now, snapshots / f"{now:%Y-%m-%d}", where)
    pipeline.save_reading(store, reading)
    failing = [s for s in reading.sources if s.status == "failing"]
    print(f"{len(reading.offers)} offers and {len(reading.market)} market series read")
    if skipped:
        print(f"not read in this run: {', '.join(skipped)}")
    for status in failing:
        print(f"failing: {status.name}: {status.error}", file=sys.stderr)
    return 1 if len(failing) == len(reading.sources) else 0


def cmd_validate(store: Store, args: argparse.Namespace) -> int:
    """Check the last reading, then write the run report while the old data is still there."""
    reading = pipeline.validate(store, pipeline.load_reading(store), _now())
    pipeline.save_reading(store, reading)
    store.write(
        store.out / "report.md",
        report.run_report(store, reading, pipeline.difference(store, reading)),
    )
    print(f"{len(reading.offers)} offers are valid, {len(reading.rejected)} were rejected")
    return 0


def cmd_build(store: Store, args: argparse.Namespace) -> int:
    body = store.out / "pull_request.md"
    body.unlink(missing_ok=True)
    if (store.out / "reading.json").exists() and not args.data_only:
        reading = pipeline.load_reading(store)
        diff = pipeline.difference(store, reading)
        if diff.needs_review and store.offers():
            store.write(body, report.pull_request(diff, reading, store.institutions()))
        pipeline.apply(store, reading, accept_changes=args.accept_changes)
        waiting = len(diff.changed) + len(diff.new) + len(diff.removed)
        if waiting and not args.accept_changes:
            print(f"{waiting} changes wait for review (use --accept-changes to include them)")
    counts = build(store, _now(), args.stamp)
    print(", ".join(f"{name}: {number}" for name, number in counts.items()))
    return 0


def cmd_report(store: Store, args: argparse.Namespace) -> int:
    path = store.out / "report.md"
    if not path.exists():
        raise SourceError("no report yet: run 'python -m mkfin run' first")
    print(path.read_text("utf-8"))
    return 0


def cmd_run(store: Store, args: argparse.Namespace) -> int:
    for step in (cmd_fetch, cmd_validate, cmd_build, cmd_report):
        if code := step(store, args):
            return code
    return 0


def cmd_issues(store: Store, args: argparse.Namespace) -> int:
    for action in sync_issues(store.sources().values()):
        print(f"{action.kind}: {action.title}")
    return 0


COMMANDS = {
    "fetch": (cmd_fetch, "read every source into out/"),
    "validate": (cmd_validate, "check what was read and write the run report"),
    "build": (cmd_build, "update data/ and write the published files"),
    "report": (cmd_report, "print the last run report"),
    "run": (cmd_run, "all of the above"),
    "issues": (cmd_issues, "open or close GitHub issues for failing sources"),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mkfin", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository folder")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (_, text) in COMMANDS.items():
        command = commands.add_parser(name, help=text)
        if name in ("fetch", "run"):
            command.add_argument(
                "--only",
                choices=("github", "local"),
                help="read only the sources for GitHub, or only НБРМ, ТТК and Силк Роуд (local)",
            )
        if name in ("build", "run"):
            command.add_argument(
                "--accept-changes",
                action="store_true",
                help="also write changed, new and removed offers (reviewed by a person)",
            )
            command.add_argument(
                "--data-only",
                action="store_true",
                help="ignore the last reading and rebuild from data/",
            )
            command.add_argument(
                "--stamp",
                choices=("auto", "keep", "new"),
                default="auto",
                help="generated_at in v1/meta.json: move it if a published file changes (auto), "
                "leave it (keep, for the review branch) or always move it (new)",
            )
    args = parser.parse_args(argv)
    try:
        return COMMANDS[args.command][0](Store(args.root.resolve()), args)
    except (SourceError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
