from fastapi import APIRouter, Query

from app.dependencies import CurrentUser, DBDep, RedisDep
from app.schemas.collection import Page
from app.schemas.runner import (
    CollectionRunRequest,
    SingleRunRequest,
    TestResultOut,
    TestRunDetail,
    TestRunOut,
)
from app.services.runner_service import RunnerService
from app.worker.queue import enqueue_run

router = APIRouter(tags=["runner"])


# ── Single-request run ────────────────────────────────────────────────────────

@router.post(
    "/requests/{request_id}/run",
    response_model=TestResultOut,
    status_code=201,
    summary="Execute one request synchronously",
)
async def run_single_request(
    request_id: str,
    body: SingleRunRequest,
    current_user: CurrentUser,
    db: DBDep,
) -> TestResultOut:
    """
    Execute a single API request immediately.
    Returns the full result (status code, headers, body, response time,
    assertion outcomes) in the same HTTP response.
    """
    return await RunnerService(db).run_single(current_user, request_id, body)


# ── Collection run ────────────────────────────────────────────────────────────

@router.post(
    "/collections/{collection_id}/run",
    response_model=TestRunOut,
    status_code=202,
    summary="Start an async collection run",
)
async def run_collection(
    collection_id: str,
    body: CollectionRunRequest,
    current_user: CurrentUser,
    db: DBDep,
    redis: RedisDep,
) -> TestRunOut:
    """
    Create a TestRun for the collection and enqueue it for the background worker.
    Returns immediately with status='pending' and a run id to poll.
    Poll GET /runs/{id} for results.
    """
    run = await RunnerService(db).create_collection_run(current_user, collection_id, body)
    await enqueue_run(redis, run.id, collection_id=collection_id)
    return run


# ── Run history ───────────────────────────────────────────────────────────────

@router.get(
    "/workspaces/{workspace_id}/runs",
    response_model=Page[TestRunOut],
    summary="List test runs for a workspace",
)
async def list_runs(
    workspace_id: str,
    current_user: CurrentUser,
    db: DBDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    collection_id: str | None = Query(default=None, description="Filter by collection"),
) -> Page[TestRunOut]:
    return await RunnerService(db).list_runs(
        current_user, workspace_id,
        page=page, page_size=page_size,
        collection_id=collection_id,
    )


@router.get(
    "/runs/{run_id}",
    response_model=TestRunDetail,
    summary="Get a run with all results",
)
async def get_run(
    run_id: str,
    current_user: CurrentUser,
    db: DBDep,
) -> TestRunDetail:
    return await RunnerService(db).get_run(current_user, run_id)


@router.get(
    "/results/{result_id}",
    response_model=TestResultOut,
    summary="Get a single request result with assertion outcomes",
)
async def get_result(
    result_id: str,
    current_user: CurrentUser,
    db: DBDep,
) -> TestResultOut:
    return await RunnerService(db).get_result(current_user, result_id)
