"""
Collection run executor — called by the background worker.

Execution contract
──────────────────
execute_collection_run(run_id, redis) is the single entry point.

  1. Load the TestRun and validate it is in a runnable state.
  2. Mark status=running, record started_at.
  3. Load collection + requests + assertions (eager).
  4. Load environment variables (if any).
  5. Execute each request in order_index order, evaluate assertions,
     persist TestResult + AssertionResult rows after every request.
  6. Mark run as passed/failed on clean exit.

Error handling / retry
──────────────────────
If an *unexpected* exception propagates out of step 5 (e.g. DB down,
asyncio.CancelledError from shutdown), the run is NOT immediately marked
error.  Instead:

  • retry_count = increment_retry(redis, run_id)
  • If retry_count <= RUN_MAX_RETRIES:
      schedule_retry(redis, run_id, delay=RUN_RETRY_DELAYS[retry_count-1])
      run.status = "pending"   ← will be re-queued by the scheduler loop
  • Else:
      clear_retry_count(redis, run_id)
      run.status = "error"     ← permanent failure

Assertion failures (status=failed) are NOT retried — only uncaught exceptions.

Stall recovery
──────────────
recover_stalled_runs() is called once at worker startup.  It finds TestRun
rows with status="running" and started_at older than RUN_STALL_THRESHOLD_SECONDS,
resets them to status="pending", and re-enqueues them.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import redis.asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.core.database import AsyncSessionLocal
from app.models.api_request import ApiRequest
from app.models.collection import Collection
from app.models.environment import EnvironmentVariable
from app.models.test_run import TestRun
from app.services.assertion_engine import evaluate_assertions
from app.services.runner_service import _build_payload, _persist_result, execute_http
from app.worker.queue import (
    clear_retry_count,
    enqueue_run,
    get_retry_count,
    increment_retry,
    schedule_retry,
)

logger = logging.getLogger("app.worker.executor")


# ── Public entry point ────────────────────────────────────────────────────────

async def execute_collection_run(run_id: str, redis: aioredis.Redis) -> None:
    """
    Execute one collection run end-to-end.  Handles retries and permanent
    failure internally — never raises to the caller.
    """
    async with AsyncSessionLocal() as session:
        run = await session.get(TestRun, run_id)
        if run is None:
            logger.warning("Run %s not found — skipping", run_id)
            return

        if run.status == "cancelled":
            logger.info("Run %s was cancelled — skipping", run_id)
            return

        if run.status not in ("pending",):
            logger.warning("Run %s has status=%s — skipping", run_id, run.status)
            return

        run.status     = "running"
        run.started_at = datetime.now(timezone.utc)
        await session.commit()
        logger.info("Run %s started", run_id, extra={"run_id": run_id})

        try:
            await _execute(session, run)
            await clear_retry_count(redis, run_id)

        except Exception as exc:
            logger.exception("Run %s raised %s", run_id, type(exc).__name__,
                             extra={"run_id": run_id})
            await _handle_failure(session, run, redis, exc)


# ── Internal execution ────────────────────────────────────────────────────────

async def _execute(session, run: TestRun) -> None:
    """Run all requests in the collection.  Raises on unexpected errors."""
    collection_row = await session.execute(
        select(Collection)
        .where(Collection.id == run.collection_id)
        .options(selectinload(Collection.requests).selectinload(ApiRequest.assertions))
    )
    collection = collection_row.scalar_one_or_none()

    if collection is None:
        run.status       = "error"
        run.completed_at = datetime.now(timezone.utc)
        await session.commit()
        logger.error("Run %s: collection %s not found", run.id, run.collection_id)
        return

    variables: dict[str, str] = {}
    if run.environment_id:
        env_rows = await session.execute(
            select(EnvironmentVariable).where(
                EnvironmentVariable.environment_id == run.environment_id
            )
        )
        variables = {v.key: v.value for v in env_rows.scalars().all()}

    stop_on_failure: bool = run.config.get("stop_on_failure", False)

    for req in collection.requests:
        payload     = _build_payload(req, variables)
        http_result = await execute_http(payload)
        outcomes    = evaluate_assertions(req.assertions, http_result)
        result, _   = await _persist_result(session, run, req, http_result, outcomes)

        logger.info(
            "Run %s | %s %s → %s | %dms",
            run.id, req.method, req.name, result.status,
            http_result.response_time_ms,
            extra={"run_id": run.id, "request": req.name,
                   "status": result.status, "ms": http_result.response_time_ms},
        )

        if stop_on_failure and result.status in ("failed", "error"):
            logger.info("Run %s stopping early (stop_on_failure=True)", run.id)
            break

        await session.commit()

    run.status       = "passed" if run.failed == 0 else "failed"
    run.completed_at = datetime.now(timezone.utc)
    await session.commit()

    logger.info(
        "Run %s complete: %s (%d/%d passed)",
        run.id, run.status, run.passed, run.total,
        extra={"run_id": run.id, "status": run.status,
               "passed": run.passed, "total": run.total},
    )


# ── Retry / failure handling ──────────────────────────────────────────────────

async def _handle_failure(session, run: TestRun, redis: aioredis.Redis, exc: Exception) -> None:
    """
    Decide whether to retry or permanently fail the run.

    Assertion failures (run.status already 'failed') are not retried;
    only uncaught exceptions trigger the retry path.
    """
    count = await increment_retry(redis, run.id)

    if count <= settings.RUN_MAX_RETRIES:
        delay_idx = min(count - 1, len(settings.RUN_RETRY_DELAYS) - 1)
        delay     = settings.RUN_RETRY_DELAYS[delay_idx]
        await schedule_retry(redis, run.id, delay_seconds=delay)

        run.status = "pending"     # will be re-picked up after delay
        await session.commit()

        logger.warning(
            "Run %s will retry in %ds (attempt %d/%d)",
            run.id, delay, count, settings.RUN_MAX_RETRIES,
            extra={"run_id": run.id, "attempt": count, "delay_s": delay},
        )
    else:
        await clear_retry_count(redis, run.id)
        run.status       = "error"
        run.completed_at = datetime.now(timezone.utc)
        await session.commit()

        logger.error(
            "Run %s permanently failed after %d attempts: %s",
            run.id, count, exc,
            extra={"run_id": run.id, "attempts": count},
        )


# ── Startup recovery ──────────────────────────────────────────────────────────

async def recover_stalled_runs(redis: aioredis.Redis) -> int:
    """
    Called once at worker startup.

    Finds TestRun rows with status='running' that haven't been updated
    for longer than RUN_STALL_THRESHOLD_SECONDS (meaning the previous
    worker crashed mid-execution) and re-queues them as 'pending'.

    Returns the number of runs recovered.
    """
    stall_cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=settings.RUN_STALL_THRESHOLD_SECONDS
    )

    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(TestRun).where(
                TestRun.status == "running",
                TestRun.started_at <= stall_cutoff,
            )
        )
        stalled = list(rows.scalars().all())

        if not stalled:
            return 0

        for run in stalled:
            run.status = "pending"
            await enqueue_run(redis, run.id)
            logger.warning(
                "Recovered stalled run %s (started at %s)",
                run.id, run.started_at,
                extra={"run_id": run.id},
            )

        await session.commit()

    logger.info("Recovered %d stalled run(s)", len(stalled))
    return len(stalled)
