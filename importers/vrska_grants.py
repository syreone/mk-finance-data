"""Grant programmes from врска (https://vrska.mk) → ``data/grants.json``.

Two ways in, both read-only:

* a local checkout of врска. Its grant files are plain TypeScript data, so Node
  (22 or newer) prints them as JSON; nothing in the checkout is written.
* the public JSON file on vrska.mk. Off by default: set ``MKFIN_VRSKA_GRANTS_URL``
  or pass ``--url`` once the site is live.

``python -m mkfin build`` publishes ``v1/grants.json`` only if ``data/grants.json`` exists.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from mkfin.http import Fetcher, SourceError
from mkfin.models import Grant
from mkfin.store import Store, dump

CHECKOUT = Path("~/vc-funding/frontend/src/data/grants")
URL_SETTING = "MKFIN_VRSKA_GRANTS_URL"
PRINT_GRANTS = """
import { pathToFileURL } from 'node:url'
const { GRANTS } = await import(pathToFileURL(process.argv[1]))
console.log(JSON.stringify(GRANTS))
"""


def from_checkout(folder: Path) -> list[dict[str, Any]]:
    index = (folder.expanduser() / "index.ts").resolve()
    if not index.exists():
        raise SourceError(f"no grants in {folder}")
    command = [
        "node",
        "--disable-warning=ExperimentalWarning",
        "--experimental-strip-types",
        "--input-type=module",
        "-e",
        PRINT_GRANTS,
        str(index),
    ]
    try:
        done = subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        raise SourceError(f"Node could not read the grants: {error}") from error
    return json.loads(done.stdout)


def from_url(url: str, fetcher: Fetcher) -> list[dict[str, Any]]:
    try:
        return json.loads(fetcher.get(url))["programmes"]
    except (ValueError, KeyError, TypeError) as error:
        raise SourceError(f"unexpected grants file at {url}: {error}") from error


def status_on(programme: dict[str, Any], today: date) -> str:
    """The status of the newest call, by the same rules as on врска."""
    call = programme["calls"][0]
    if override := call.get("status_override"):
        return override
    if call["deadline_type"] == "rolling":
        return "open"
    if call["deadline_type"] == "announced":
        return "announced"
    day = today.isoformat()
    if call.get("opens") and day < call["opens"]:
        return "announced"
    if closes := call.get("closes"):
        if day <= closes:
            return "open"
        return "expected" if programme.get("next_expected") is not None else "closed"
    return "unknown"


def to_grant(programme: dict[str, Any], today: date) -> Grant:
    call = programme["calls"][0]
    maximum = call["amount"].get("max") or {}
    amounts = {"MKD": None, "EUR": None} | {maximum.get("unit"): maximum.get("value")}
    urls = [call.get("url"), *(s["url"] for s in programme["sources"])]
    return Grant(
        id=programme["id"],
        programme=programme["title_mk"],
        provider=programme["administrator"]["name_mk"],
        eligible=programme["eligibility_mk"],
        amount=call["amount"]["text_mk"],
        amount_max_mkd=amounts["MKD"],
        amount_max_eur=amounts["EUR"],
        opens=call.get("opens"),
        deadline=call.get("closes"),
        status=status_on(programme, today),
        source_urls=list(dict.fromkeys(u for u in urls if u)),
        last_checked=programme.get("last_verified"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--checkout", type=Path, default=CHECKOUT)
    parser.add_argument("--url", default=os.environ.get(URL_SETTING))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    today = datetime.now(UTC).astimezone(ZoneInfo("Europe/Skopje")).date()
    try:
        if args.url:
            with Fetcher() as fetcher:
                programmes = from_url(args.url, fetcher)
        else:
            programmes = from_checkout(args.checkout)
    except SourceError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    grants = sorted((to_grant(p, today) for p in programmes), key=lambda g: g.id)
    store = Store(args.root.resolve())
    store.write(store.data / "grants.json", dump(grants))
    print(f"{len(grants)} grant programmes written to data/grants.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
