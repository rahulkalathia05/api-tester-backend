from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import redis.asyncio as aioredis

from app.models.test_run import TestRun
from app.models.user import User
from app.models.workspace import Workspace
from app.repositories.workspace_repo import WorkspaceRepository
from app.schemas.runner import CancelRunResponse, QueueStatus
from app.worker.queue import queue_length, scheduled_count


class QueueService:

    def __init__(
        self,
        db: AsyncSession,
        redis: aioredis.Redis | None = None,
    ) -> None:
        self._db      = db
        self._redis   = redis
        self._ws_repo = WorkspaceRepository(db)

    async def get_status(
        self, user: User, workspace_id: str
    ) -> QueueStatus:
        if await self._ws_repo.get_owned(workspace_id, user.id) is None:
            raise HTTPException(status_code=404, detail="Workspace not found")

        # Count pending TestRun rows for this workspace
        pending_row = await self._db.execute(
            select(func.count(TestRun.id))
            .join(Workspace, Workspace.id == TestRun.workspace_id)
            .where(
                TestRun.workspace_id == workspace_id,
                Workspace.user_id    == user.id,
                TestRun.status       == "pending",
            )
        )
        total_pending = pending_row.scalar() or 0

        # Redis counters (global — not scoped per workspace)
        depth     = await queue_length(self._redis) if self._redis else 0
        scheduled = await scheduled_count(self._redis) if self._redis else 0

        return QueueStatus(
            queue_depth=depth,
            scheduled_retries=scheduled,
            total_pending=total_pending,
        )

    async def cancel_run(self, user: User, run_id: str) -> CancelRunResponse:
        """
        Cancel a pending run.

        Only runs with status='pending' can be cancelled — running runs
        are already executing and would need worker-side interruption which
        is not implemented.
        """
        row = await self._db.execute(
            select(TestRun)
            .join(Workspace, Workspace.id == TestRun.workspace_id)
            .where(TestRun.id == run_id, Workspace.user_id == user.id)
        )
        run = row.scalar_one_or_none()

        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")

        if run.status == "cancelled":
            return CancelRunResponse(
                run_id=run_id,
                cancelled=False,
                message="Run was already cancelled",
            )

        if run.status != "pending":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Cannot cancel a run with status='{run.status}'. "
                       "Only pending runs can be cancelled.",
            )

        run.status = "cancelled"
        await self._db.flush()

        return CancelRunResponse(
            run_id=run_id,
            cancelled=True,
            message="Run cancelled successfully",
        )
