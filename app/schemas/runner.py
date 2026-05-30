from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


# ── Request bodies ────────────────────────────────────────────────────────────

class SingleRunRequest(BaseModel):
    environment_id: str | None = None


class CollectionRunRequest(BaseModel):
    environment_id: str | None = None
    config: dict = Field(default_factory=dict)
    # config keys: stop_on_failure (bool)


# ── Sort / filter types ───────────────────────────────────────────────────────

RunStatus   = Literal["pending", "running", "passed", "failed", "error"]
TriggerType = Literal["manual", "scheduled", "api"]
SortBy      = Literal["started_at", "completed_at", "status", "total", "passed", "duration_ms"]
SortDir     = Literal["asc", "desc"]


# ── Output ────────────────────────────────────────────────────────────────────

class AssertionResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    assertion_id: str | None
    assertion_snapshot: dict   # {type, operator, expected_value, path}
    passed: bool
    actual_value: str | None
    error_message: str | None


class TestResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    test_run_id: str
    request_id: str | None
    request_snapshot: dict     # copy of the request at execution time
    status: str                # passed | failed | error | skipped
    response_status: int | None
    response_headers: dict
    response_body: str | None
    response_time_ms: int | None
    executed_at: datetime
    retry_count: int
    error_message: str | None
    assertion_results: list[AssertionResultOut] = []


class TestRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    collection_id: str | None
    collection_name: str | None = None   # joined from collections table in list queries
    environment_id: str | None
    triggered_by: str | None
    trigger_type: str
    status: str
    total: int
    passed: int
    failed: int
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: int | None = None       # computed: completed_at - started_at


class TestRunDetail(TestRunOut):
    results: list[TestResultOut] = []


# ── Aggregate stats ───────────────────────────────────────────────────────────

class RunStats(BaseModel):
    """Workspace-level aggregate stats for the history dashboard header."""
    total_runs: int
    passed_runs: int
    failed_runs: int
    error_runs: int
    pass_rate: float            # 0.0–1.0
    avg_duration_ms: float | None
    avg_response_time_ms: float | None
