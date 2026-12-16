"""Shared Pydantic contracts for discovery, targets, and normalized job records."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_BOARD_SLUG_RE = re.compile(r"^[a-zA-Z0-9._-]+$")

ProviderName = Literal["greenhouse", "lever", "ashby", "manual"]
RemoteType = Literal["remote", "hybrid", "onsite", "unknown"]
TriageStatus = Literal["NEW", "SHORTLISTED", "SKIPPED", "ARCHIVED"]


class TargetConfig(BaseModel):
    """Configured public ATS board watchlist entry."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["greenhouse", "lever", "ashby"]
    board: str = Field(min_length=1, max_length=128)
    company: str = Field(min_length=1, max_length=200)
    enabled: bool = False

    @field_validator("board")
    @classmethod
    def _validate_board_slug(cls, value: str) -> str:
        cleaned = value.strip()
        if not _BOARD_SLUG_RE.match(cleaned):
            raise ValueError(f"Invalid ATS board slug: {value!r}")
        return cleaned


class TargetsFileConfig(BaseModel):
    """Top-level targets.yaml schema."""

    model_config = ConfigDict(extra="forbid")

    targets: list[TargetConfig] = Field(default_factory=list)


class NormalizedJob(BaseModel):
    """Provider-agnostic job posting emitted by discovery adapters without DB side effects."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    board_id: str = Field(min_length=1)
    external_id: str | None = None
    source_url: str = Field(min_length=1)
    canonical_url: str | None = None
    requisition_id: str | None = None
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    location: str | None = None
    jd_text: str = ""
    jd_hash: str = Field(min_length=64, max_length=64)
    posted_at: datetime | None = None
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    remote_type: RemoteType = "unknown"
    salary_text: str | None = None
    sponsorship: bool | None = None


class AdapterCapabilities(BaseModel):
    """Explicit retrieval capabilities declared by a discovery source adapter."""

    model_config = ConfigDict(extra="forbid")

    list_board: bool
    search_query: bool
    get_description: bool


class FetchResult(BaseModel):
    """Outcome of fetching one configured discovery source."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    board_id: str
    capabilities: AdapterCapabilities = Field(
        default_factory=lambda: AdapterCapabilities(
            list_board=True, search_query=False, get_description=True
        )
    )
    jobs: list[NormalizedJob] = Field(default_factory=list)
    complete: bool
    status_code: int | None = None
    error: str | None = None
