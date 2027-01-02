"""Polite HTTP client: robots.txt, one request per page, retries, snapshots."""

from __future__ import annotations

import hashlib
import json
import ssl
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from mkfin import USER_AGENT

RETRY_STATUS = {429, 500, 502, 503, 504}


class SourceError(RuntimeError):
    """A source could not be read, or no longer looks the way we expect."""


class NoAnswer(SourceError):
    """A site that did not answer after every retry. Its next page will hardly do better."""


class Fetcher:
    """Fetches each URL at most once per run and keeps the raw answer on disk."""

    #: One request at a time per site, also when several sources are read side by side.
    _turns: ClassVar[defaultdict[str, threading.Lock]] = defaultdict(threading.Lock)
    _last_request: ClassVar[dict[str, float]] = {}

    def __init__(
        self,
        snapshot_dir: Path | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        retries: int = 3,
        backoff: float = 2.0,
        delay: float = 1.0,
        timeout: float = 20.0,
        once_a_day: bool = False,
    ) -> None:
        """``once_a_day``: ask for nothing that ``snapshot_dir``, the folder of the day, already
        holds, and do not repeat a request that fails."""
        self._client = httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "mk"},
            timeout=httpx.Timeout(timeout, connect=10.0),
            follow_redirects=True,
            transport=transport,
            verify=ssl.create_default_context(),
        )
        self._snapshots = snapshot_dir
        self._once_a_day = once_a_day
        self._retries, self._backoff, self._delay = 1 if once_a_day else retries, backoff, delay
        self._memory: dict[str, bytes] = {}
        self._robots: dict[str, RobotFileParser] = {}

    def __enter__(self) -> Fetcher:
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()

    def get(self, url: str, **kwargs: Any) -> bytes:
        return self._fetch("GET", url, **kwargs)

    def post_json(self, url: str, body: Any) -> bytes:
        return self._fetch("POST", url, json=body)

    def _fetch(self, method: str, url: str, **kwargs: Any) -> bytes:
        key = f"{method} {url} {json.dumps(kwargs, sort_keys=True, default=str)}"
        if key in self._memory:
            return self._memory[key]
        snapshot = None
        if self._snapshots:
            name = hashlib.sha256(key.encode()).hexdigest()[:16]
            snapshot = self._snapshots / urlsplit(url).netloc / name
            if self._once_a_day and snapshot.exists():
                self._memory[key] = snapshot.read_bytes()
                return self._memory[key]
        if not self._allowed(url):
            raise SourceError(f"robots.txt does not allow {url}")
        response = self._send(method, url, **kwargs)
        if response.status_code != 200:
            raise SourceError(f"HTTP {response.status_code} from {url}")
        self._memory[key] = response.content
        if snapshot:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            snapshot.write_bytes(response.content)
        return response.content

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        host = urlsplit(url).netloc
        for attempt in range(self._retries):
            with self._turns[host]:
                wait = self._last_request.get(host, 0) + self._delay - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                try:
                    response = self._client.request(method, url, **kwargs)
                    if response.status_code not in RETRY_STATUS:
                        return response
                    problem = f"HTTP {response.status_code}"
                except httpx.HTTPError as error:
                    problem = f"{type(error).__name__}: {error}"
                finally:
                    self._last_request[host] = time.monotonic()
            if attempt + 1 < self._retries:
                time.sleep(self._backoff * 2**attempt)
        raise NoAnswer(f"{problem} from {url} after {self._retries} attempts")

    def _allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser = RobotFileParser()
            response = self._send("GET", f"{origin}/robots.txt")
            text = response.text if response.status_code == 200 else ""
            # Several sites answer /robots.txt with their HTML home page: that is no rule file.
            is_html = text.lstrip("\ufeff \r\n\t").lower().startswith("<")
            if response.status_code in (401, 403):
                parser.parse(["User-agent: *", "Disallow: /"])
            else:
                parser.parse([] if is_html else text.lstrip("\ufeff").splitlines())
            self._robots[origin] = parser
        return self._robots[origin].can_fetch(USER_AGENT, url)
