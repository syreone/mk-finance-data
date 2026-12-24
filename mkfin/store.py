"""Reading and writing the files under ``data/`` and ``out/``."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from mkfin.models import Change, Institution, MarketSeries, Offer, SourceStatus


class Correction(BaseModel):
    """One row of ``data/corrections.yaml``, where the fields are explained."""

    model_config = ConfigDict(extra="forbid")

    offer: str
    when: dict[str, Any] = Field(min_length=1)
    set: dict[str, Any] = Field(min_length=1)
    reason: str

    def fits(self, offer: Offer) -> bool:
        return offer.id == self.offer and all(getattr(offer, k) == v for k, v in self.when.items())

    def corrected(self, offer: Offer) -> Offer:
        return Offer.model_validate(offer.model_dump() | self.set)


def dump(value: Any) -> str:
    """Pretty, stable JSON, so that a daily diff shows only what changed."""

    def plain(item: Any) -> Any:
        if isinstance(item, BaseModel):
            return item.model_dump(mode="json")
        if isinstance(item, dict):
            return {k: plain(v) for k, v in item.items()}
        if isinstance(item, list | tuple):
            return [plain(v) for v in item]
        return item

    return json.dumps(plain(value), ensure_ascii=False, indent=2) + "\n"


def offer_order(offer: Offer) -> tuple[Any, ...]:
    return (
        offer.kind,
        offer.segment,
        offer.institution_id,
        offer.currency,
        offer.term_max_months or 0,
        offer.id,
    )


@dataclass(frozen=True)
class Store:
    root: Path

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def out(self) -> Path:
        return self.root / "out"

    def write(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def institutions(self) -> dict[str, Institution]:
        rows = yaml.safe_load((self.data / "institutions.yaml").read_text("utf-8"))
        found = [Institution.model_validate(r) for r in rows]
        return {i.id: i for i in found}

    def offers(self) -> list[Offer]:
        found: list[Offer] = []
        for path in sorted((self.data / "offers").glob("*.json")):
            found += TypeAdapter(list[Offer]).validate_json(path.read_bytes())
        return found

    def save_offers(self, offers: Iterable[Offer]) -> None:
        by_institution: dict[str, list[Offer]] = defaultdict(list)
        for offer in offers:
            by_institution[offer.institution_id].append(offer)
        folder = self.data / "offers"
        for path in folder.glob("*.json"):
            if path.stem not in by_institution:
                path.unlink()
        for institution, group in by_institution.items():
            self.write(folder / f"{institution}.json", dump(sorted(group, key=offer_order)))

    def manual_offers(self) -> list[Offer]:
        found: list[Offer] = []
        for path in sorted((self.data / "manual").glob("*.yaml")):
            content = yaml.safe_load(path.read_text("utf-8")) or {}
            for row in content.get("offers") or []:
                found.append(
                    Offer.model_validate(
                        {**row, "institution_id": path.stem, "source": "manual", "status": "manual"}
                    )
                )
        return found

    def held(self) -> dict[tuple[str, float], str]:
        """(offer id, rate) -> why a person keeps this value out. A new rate lifts the hold."""
        path = self.data / "review.yaml"
        rows = yaml.safe_load(path.read_text("utf-8")) if path.exists() else None
        return {(row["offer"], row["rate"]): row["reason"] for row in rows or []}

    def corrections(self) -> dict[str, Correction]:
        """Offer id -> the known error in what its source reports."""
        path = self.data / "corrections.yaml"
        rows = yaml.safe_load(path.read_text("utf-8")) if path.exists() else None
        return {c.offer: c for c in map(Correction.model_validate, rows or [])}

    def market(self) -> list[MarketSeries]:
        path = self.data / "market" / "series.json"
        if not path.exists():
            return []
        return TypeAdapter(list[MarketSeries]).validate_json(path.read_bytes())

    def save_market(self, series: list[MarketSeries]) -> None:
        self.write(self.data / "market" / "series.json", dump(series))

    def changes(self) -> list[Change]:
        path = self.data / "changes.jsonl"
        if not path.exists():
            return []
        lines = path.read_text("utf-8").splitlines()
        return [Change.model_validate_json(line) for line in lines if line.strip()]

    def append_changes(self, entries: list[Change]) -> None:
        known = {c.id for c in self.changes()}
        path = self.data / "changes.jsonl"
        with path.open("a", encoding="utf-8") as file:
            for entry in entries:
                if entry.id not in known:
                    file.write(entry.model_dump_json() + "\n")

    def sources(self) -> dict[str, SourceStatus]:
        path = self.data / "sources.json"
        if not path.exists():
            return {}
        rows = TypeAdapter(list[SourceStatus]).validate_json(path.read_bytes())
        return {r.id: r for r in rows}

    def save_sources(self, rows: Iterable[SourceStatus]) -> None:
        self.write(self.data / "sources.json", dump(sorted(rows, key=lambda r: r.id)))
