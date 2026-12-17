"""Shared Pydantic contracts for discovery, targets, and normalized job records."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_BOARD_SLUG_RE = re.compile(r"^[a-zA-Z0-9._-]+$")

ProviderName = Literal["greenhouse", "lever", "ashby", "manual", "browser"]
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


SourceKind = Literal["aggregator", "company_portal", "hiring_post", "ats_feed"]
SourceAccessMode = Literal["browser", "manual_import", "api"]
SourceAccessStatus = Literal["pending_review", "approved", "restricted"]


class SourceConfig(BaseModel):
    """Configured discovery source entry per JOB_DISCOVERY_RANKING_SPEC.md §3.1."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    kind: SourceKind
    priority: int = Field(ge=0, le=10)
    start_url: str | None = None
    allowed_hosts: list[str] = Field(default_factory=list)
    access_mode: SourceAccessMode = "manual_import"
    access_status: SourceAccessStatus = "pending_review"
    enabled: bool = False

    @field_validator("id")
    @classmethod
    def _validate_source_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not _BOARD_SLUG_RE.match(cleaned):
            raise ValueError(f"Invalid source id: {value!r}")
        return cleaned


class DiscoveryLimitsConfig(BaseModel):
    """Execution budgets for discovery runs."""

    model_config = ConfigDict(extra="forbid")

    total_run_seconds: int = Field(default=1800, ge=10, le=7200)
    per_source_seconds: int = Field(default=300, ge=10, le=3600)
    per_source_actions: int = Field(default=40, ge=1, le=500)
    per_source_pages: int = Field(default=10, ge=1, le=100)
    per_source_detail_reads: int = Field(default=25, ge=1, le=200)
    per_source_llm_calls: int = Field(default=20, ge=0, le=200)
    total_llm_calls: int = Field(default=60, ge=0, le=500)
    max_retries: int = Field(default=1, ge=0, le=5)
    max_parallel_sources: int = Field(default=1, ge=1, le=4)


class SourcesFileConfig(BaseModel):
    """Top-level sources.yaml schema."""

    model_config = ConfigDict(extra="forbid")

    sources: list[SourceConfig] = Field(default_factory=list)
    limits: DiscoveryLimitsConfig = Field(default_factory=DiscoveryLimitsConfig)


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
    source_kind: str = "unknown"
    post_url: str | None = None
    direct_job_url: str | None = None
    queue_state: str = "ready"
    link_verification_state: str = "unverified"
    missing_fields: list[str] = Field(default_factory=list)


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
