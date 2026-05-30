"""
Collection run executor — called by the background worker.

Loads a pending TestRun, executes all requests in the collection in order,
stores every result, and marks the run complete.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import AsyncSessionLocal
from app.models.api_request import ApiRequest
from app.models.collection import Collection
from app.models.environment import EnvironmentVariable
from app.models.test_run import TestRun
from app.services.assertion_engine import evaluate_assertions
from app.services.runner_service import (
    ExecutionPayload,
    _build_payload,
    _persist_result,
    execute_http,
)

logger = logging.getLogger("app.worker.executor")


async def execute_collection_run(run_id: str) -> None:
    """
    Entry point for the worker.  Opens its own DB session so it can be called
    independently of any HTTP request.
    """
    async with AsyncSessionLocal() as session:
        run = await session.get(TestRun, run_id)
        if run is None:
            logger.warning("Run %s not found — skipping", run_id)
            return

        if run.status not in ("pending", "running"):
            logger.warning("Run %s has status %s — skipping", run_id, run.status)
            return

        run.status     = "running"
        run.started_at = datetime.now(timezone.utc)
        await session.flush()
        await session.commit()

        try:
            await _run(session, run)
        except Exception:
            logger.exception("Run %s failed with unhandled exception", run_id)
            run.status       = "error"
            run.completed_at = datetime.now(timezone.utc)
            await session.commit()
            raise


async def _run(session, run: TestRun) -> None:
    # ── Load collection + requests + assertions ────────────────────────────────
    result = await session.execute(
        select(Collection)
        .where(Collection.id == run.collection_id)
        .options(
            selectinload(Collection.requests).selectinload(ApiRequest.assertions)
        )
    )
    collection = result.scalar_one_or_none()
    if collection is None:
        run.status       = "error"
        run.completed_at = datetime.now(timezone.utc)
        await session.commit()
        return

    # ── Load environment variables ─────────────────────────────────────────────
    variables: dict[str, str] = {}
    if run.environment_id:
        env_rows = await session.execute(
            select(EnvironmentVariable).where(
                EnvironmentVariable.environment_id == run.environment_id
            )
        )
        variables = {v.key: v.value for v in env_rows.scalars().all()}

    stop_on_failure: bool = run.config.get("stop_on_failure", False)

    # ── Execute each request in order ─────────────────────────────────────────
    for req in collection.requests:
        payload     = _build_payload(req, variables)
        http_result = await execute_http(payload)
        outcomes    = evaluate_assertions(req.assertions, http_result)
        test_result, _ = await _persist_result(session, run, req, http_result, outcomes)

        logger.info(
            "Run %s | request %s | status=%s | %dms",
            run.id, req.name, test_result.status,
            http_result.response_time_ms,
            extra={"run_id": run.id, "request": req.name},
        )

        if stop_on_failure and test_result.status in ("failed", "error"):
            logger.info("Run %s stopping early (stop_on_failure)", run.id)
            break

        await session.commit()  # persist each result before moving on

    run.status       = "passed" if run.failed == 0 else "failed"
    run.completed_at = datetime.now(timezone.utc)
    await session.commit()
    logger.info("Run %s complete: %s (%d/%d passed)", run.id, run.status, run.passed, run.total)
