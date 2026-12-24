"""Typed models for everything the project stores and publishes."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class InstitutionType(StrEnum):
    bank = "bank"
    savings_house = "savings_house"
    leasing = "leasing"


class Kind(StrEnum):
    loan = "loan"
    deposit = "deposit"
    leasing = "leasing"


class Currency(StrEnum):
    MKD = "MKD"
    EUR = "EUR"
    MKD_EUR = "MKD_EUR"  # denars with a EUR clause


SEGMENTS: dict[str, tuple[str, ...]] = {
    "loan": ("firm", "consumer", "housing"),
    "deposit": ("term", "savings", "demand"),
    "leasing": ("vehicle", "equipment", "real_estate"),
}


class Institution(Model):
    id: str = Field(pattern=r"^[a-z0-9-]+$", examples=["komercijalna"])
    name: str = Field(description="Legal name as written in the official register")
    short_name: str = Field(description="Everyday name, used in feed sentences")
    type: InstitutionType
    website: HttpUrl | None = None
    register_source: HttpUrl = Field(description="Official register that lists the institution")
    collection: Literal["scraper", "manual"]
    manual_reason: str | None = Field(
        default=None, description="Why nothing is collected automatically"
    )
    notes: str | None = Field(default=None, description="What is and is not covered")

    @model_validator(mode="after")
    def _manual_needs_reason(self) -> Institution:
        if self.collection == "manual" and not self.manual_reason:
            raise ValueError("a manual institution needs manual_reason")
        return self


class Fee(Model):
    name: str
    percent: float | None = Field(default=None, ge=0, description="Percent of the principal")
    fixed: float | None = Field(default=None, ge=0, description="Fixed amount")
    fixed_currency: Literal["MKD", "EUR"] | None = None
    period: Literal["one_off", "yearly"]
    up_to: bool = Field(default=False, description="True if the source states a maximum")

    @model_validator(mode="after")
    def _has_value(self) -> Fee:
        if self.percent is None and self.fixed is None:
            raise ValueError("a fee needs percent or fixed")
        if self.fixed is not None and self.fixed_currency is None:
            raise ValueError("a fixed fee needs fixed_currency")
        return self


class AprEstimate(Model):
    value: float = Field(description="Estimated ЕКС in percent; the institution's own is binding")
    basis: Literal["rate", "upper_bound", "both_rates", "minimum_later_rate"] = Field(
        description="rate: one rate for the whole term; upper_bound: the highest rate of a "
        "published range; both_rates: the first rate and the later one; minimum_later_rate: the "
        "first rate and the lowest the later one can be, so the ЕКС is at least this"
    )
    includes_fees: bool = Field(description="False if the source publishes no fees")
    term_months: int


class Offer(Model):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    institution_id: str
    kind: Kind
    segment: str
    product: str = Field(min_length=2)
    currency: Currency
    rate: float = Field(description="Nominal yearly rate in percent; the lowest if a range")
    rate_max: float | None = Field(default=None, description="Highest rate of a published range")
    rate_qualifier: Literal["exact", "range", "up_to"] = "exact"
    rate_type: Literal["fixed", "variable", "combined"]
    rate_fixed_months: int | None = Field(
        default=None, description="Initial fixed period in months, if the conditions state it"
    )
    rate_later: float | None = Field(
        default=None, description="Yearly rate after the fixed period, read from the conditions"
    )
    rate_later_status: Literal["stated", "minimum", "not_parsed"] | None = Field(
        default=None,
        description="stated: the conditions give the later rate; minimum: they give only its "
        "lowest possible value, which is then rate_later; not_parsed: it could not be read; "
        "null: the loan has one rate",
    )
    fees: list[Fee] | None = Field(
        default=None, description="null: not published by the source; []: published as none"
    )
    amount_min: float | None = None
    amount_max: float | None = None
    amount_currency: Literal["MKD", "EUR"] | None = None
    term_min_months: int | None = None
    term_max_months: int | None = None
    secured: bool | None = None
    salary_in_bank: bool | None = Field(
        default=None, description="True if the terms need a salary or pension paid into the bank"
    )
    conditions: str | None = Field(default=None, description="Conditions as the source words them")
    purposes: list[Literal["investment", "working_capital"]] | None = Field(
        default=None,
        min_length=1,
        description="What the whole of a firm loan may be used for, if the bank's own page says "
        "so. A capped share does not count; liquidity counts as working_capital. null: the page "
        "does not say, or it is not a firm loan",
    )
    purpose_text: str | None = Field(
        default=None, description="The phrase on the bank's page that proves purposes"
    )
    apr_published: float | None = Field(
        default=None,
        description="ЕКС as published. For household loans: what the bank reports to НБРМ, which "
        "can differ from the СВТ on the bank's own page",
    )
    apr_published_too_low: bool | None = Field(
        default=None,
        description="true: apr_published is more than 0.1 below the ЕКС of the two rate stages, "
        "see apr_estimate; false: it is not; null: not checked, or it cannot be told",
    )
    apr_estimate: AprEstimate | None = None
    source: str = Field(description="Id of the source it was read from")
    source_url: HttpUrl
    checked_at: datetime = Field(description="Last time the source confirmed these terms")
    status: Literal["published", "stale", "manual"] = "published"

    @model_validator(mode="after")
    def _segment_fits_kind(self) -> Offer:
        if self.segment not in SEGMENTS[self.kind]:
            raise ValueError(f"segment {self.segment!r} does not fit kind {self.kind!r}")
        return self

    @model_validator(mode="after")
    def _purposes_need_proof(self) -> Offer:
        if (self.purposes is None) != (self.purpose_text is None):
            raise ValueError("purposes and purpose_text go together")
        if self.purposes and len(set(self.purposes)) != len(self.purposes):
            raise ValueError("a purpose is listed twice")
        return self


class MarketPoint(Model):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    value: float


class MarketSeries(Model):
    id: str
    title: str = Field(description="Label as НБРМ publishes it, with its group")
    kind: Literal["loan", "deposit", "exchange_rate"]
    holder: Literal["households", "firms", "all"] | None = None
    segment: str | None = None
    currency: Currency | None = None
    unit: Literal["percent_per_year", "mkd_per_eur"]
    source_url: HttpUrl
    source_code: str
    points: list[MarketPoint]


class Change(Model):
    id: str
    date: date
    type: Literal["rate", "fee", "condition", "new", "removed"]
    institution_id: str
    institution: str
    offer_id: str
    kind: Kind
    segment: str
    product: str
    field: str | None = None
    old: str | float | None = None
    new: str | float | None = None
    source_url: HttpUrl
    text_mk: str = Field(description="One-line Macedonian sentence, ready to post")


RunsOn = Literal["github", "local"]


class SourceStatus(Model):
    id: str
    name: str
    url: HttpUrl
    runs_on: RunsOn = Field(
        default="github",
        description="github: read by the daily workflow; local: from the maintainer's computer",
    )
    status: Literal["ok", "failing"]
    offers: int = 0
    rejected: int = 0
    skipped: int = Field(default=0, description="Rows outside the scope, such as USD deposits")
    last_success: datetime | None = Field(
        default=None, description="Last run that read this source without a problem"
    )
    error: str | None = None


class Meta(Model):
    schema_version: str
    generated_at: datetime = Field(
        description="When a data file under v1/ last changed. Download the data again when it moves"
    )
    sources: list[SourceStatus]
    counts: dict[str, int]
    license: str = "CC-BY-4.0"
    attribution: str
    disclaimer: str


class Grant(Model):
    id: str
    programme: str
    provider: str
    eligible: list[str] = Field(description="Who can apply")
    amount: str | None = None
    amount_max_mkd: float | None = None
    amount_max_eur: float | None = None
    opens: date | None = None
    deadline: date | None = None
    status: str
    source_urls: list[HttpUrl]
    last_checked: date | None = None
    credit: str = "врска (https://vrska.mk)"
