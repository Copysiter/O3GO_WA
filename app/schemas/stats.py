"""Request and read-model contracts for service statistics."""

import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.core.utc import UTCDateTime


MIN_STATS_DATE = datetime(1900, 1, 1, tzinfo=UTC)


def _require_user_id(value: Any) -> Any:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return value
    raise ValueError("User ID must be a positive integer")


StatsUserId = Annotated[
    int, Field(gt=0, le=2147483647), BeforeValidator(_require_user_id),
]
StatsCount = Annotated[int, Field(ge=0, strict=True)]
StatsGranularity = Literal["hour", "day"]
StatsCoverageState = Literal["recorded", "partial", "unavailable"]


class StatsModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, populate_by_name=True,
    )


class StatsGeoQuery(StatsModel):
    user_id: StatsUserId | None = None


class StatsGeoFilter(StatsModel):
    geo: str | None = Field(None, min_length=1, max_length=32)
    geo_missing: bool = False

    @field_validator("geo")
    @classmethod
    def validate_geo(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("GEO cannot contain a null character")
        return value

    @model_validator(mode="after")
    def validate_geo_selection(self) -> Self:
        if self.geo is not None and self.geo_missing:
            raise ValueError("geo and geo_missing cannot be used together")
        return self


class StatsLiveQuery(StatsGeoQuery, StatsGeoFilter):
    pass


class StatsSummaryQuery(StatsLiveQuery):
    start_at: UTCDateTime
    end_at: UTCDateTime | None = None

    @field_validator("start_at", "end_at")
    @classmethod
    def validate_minimum_date(cls, value: datetime | None) -> datetime | None:
        if value is not None and value < MIN_STATS_DATE:
            raise ValueError(
                "The reporting period cannot begin before 1900 UTC"
            )
        return value


class StatsScope(StatsGeoFilter):
    user_id: StatsUserId | None
    mode: Literal["all", "user"]
    label: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if (self.mode == "all") != (self.user_id is None):
            raise ValueError("Only an all-user scope can have a null user ID")
        return self


class StatsGeoOptions(StatsModel):
    scope: StatsScope
    values: list[str]


class StatsComparison(StatsModel):
    start_at: UTCDateTime
    end_at: UTCDateTime


class StatsPeriod(StatsModel):
    start_at: UTCDateTime
    end_at: UTCDateTime | None
    effective_end_at: UTCDateTime
    granularity: StatsGranularity
    comparison: StatsComparison


class StatsMetrics(StatsModel):
    # Required nullable fields distinguish unavailable data from omitted
    # metrics.
    opened: StatsCount | None
    finished: StatsCount | None
    session_bans: StatsCount | None
    account_bans: StatsCount | None
    sent: StatsCount | None
    delivered: StatsCount | None
    undelivered: StatsCount | None
    failed: StatsCount | None
    account_errors: StatsCount | None
    session_errors: StatsCount | None
    auto_finished: StatsCount | None
    accounts_uploaded: StatsCount | None
    uploads_reg: StatsCount | None
    uploads_load: StatsCount | None
    uploads_hash: StatsCount | None
    accounts_created: StatsCount | None
    accounts_updated: StatsCount | None
    account_file_delete_errors: StatsCount | None
    account_file_upload_errors: StatsCount | None
    closed: StatsCount | None


class StatsTrendPoint(StatsMetrics):
    key: UTCDateTime
    from_at: UTCDateTime
    to_at: UTCDateTime


class StatsCoverageGroup(StatsModel):
    """Quality of retained counts, not completeness of event collection.

    Recorded means retained data is countable, including zero events.
    Partial with missing_operation_id masks the affected error group/period.
    Missing upload snapshots affect only the three script counts.
    """

    from_at: UTCDateTime | None = Field(
        alias="from",
        description="Always null: no observed collection start date is known.",
    )
    current_state: StatsCoverageState
    previous_state: StatsCoverageState
    current_reason: str | None = None
    previous_reason: str | None = None


class StatsCoverage(StatsModel):
    lifecycle: StatsCoverageGroup
    message_events: StatsCoverageGroup
    account_errors: StatsCoverageGroup
    session_errors: StatsCoverageGroup
    account_events: StatsCoverageGroup
    upload_scripts: StatsCoverageGroup
    account_file_upload_errors: StatsCoverageGroup
    account_file_delete_errors: StatsCoverageGroup


class StatsSummary(StatsPeriod):
    generated_at: UTCDateTime
    scope: StatsScope
    totals: StatsMetrics
    previous: StatsMetrics
    trend: list[StatsTrendPoint] = Field(max_length=32)
    coverage: StatsCoverage


class StatsLive(StatsModel):
    as_of: UTCDateTime
    scope: StatsScope
    available: StatsCount
    active: StatsCount
    paused: StatsCount
    banned: StatsCount
    total: StatsCount
    other: StatsCount

    @model_validator(mode="after")
    def validate_total(self) -> Self:
        counted = (
            self.available
            + self.active
            + self.paused
            + self.banned
            + self.other
        )
        if self.total != counted:
            raise ValueError("Account categories must sum to the total")
        return self
