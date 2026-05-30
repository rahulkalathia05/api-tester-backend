from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.models.assertion_result import AssertionResult
from app.models.collection import Collection
from app.models.test_result import TestResult
from app.models.test_run import TestRun
from app.models.workspace import Workspace
from app.repositories.base import BaseRepository


class TestRunRepository(BaseRepository[TestRun]):
    model = TestRun

    async def get_owned(self, run_id: str, user_id: str) -> TestRun | None:
        """Return the run only if its workspace belongs to user_id."""
        result = await self._session.execute(
            select(TestRun)
            .join(Workspace, Workspace.id == TestRun.workspace_id)
            .where(TestRun.id == run_id, Workspace.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_detail(self, run_id: str, user_id: str) -> TestRun | None:
        """Owned run with eagerly loaded results and their assertion outcomes."""
        result = await self._session.execute(
            select(TestRun)
            .join(Workspace, Workspace.id == TestRun.workspace_id)
            .where(TestRun.id == run_id, Workspace.user_id == user_id)
            .options(
                selectinload(TestRun.results).selectinload(TestResult.assertion_results)
            )
        )
        return result.scalar_one_or_none()

    async def list_by_workspace(
        self,
        workspace_id: str,
        user_id: str,
        *,
        page: int,
        page_size: int,
        collection_id: str | None = None,
    ) -> tuple[list[TestRun], int]:
        base = (
            select(TestRun)
            .join(Workspace, Workspace.id == TestRun.workspace_id)
            .where(
                TestRun.workspace_id == workspace_id,
                Workspace.user_id == user_id,
            )
        )
        if collection_id:
            base = base.where(TestRun.collection_id == collection_id)

        total: int = (
            await self._session.execute(
                select(func.count()).select_from(base.subquery())
            )
        ).scalar() or 0

        rows = await self._session.execute(
            base.order_by(TestRun.started_at.desc().nullslast(), TestRun.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows.scalars().all()), total


class TestResultRepository(BaseRepository[TestResult]):
    model = TestResult

    async def get_detail(self, result_id: str, user_id: str) -> TestResult | None:
        """Result with assertion outcomes, verified via workspace ownership."""
        result = await self._session.execute(
            select(TestResult)
            .join(TestRun, TestRun.id == TestResult.test_run_id)
            .join(Workspace, Workspace.id == TestRun.workspace_id)
            .where(TestResult.id == result_id, Workspace.user_id == user_id)
            .options(selectinload(TestResult.assertion_results))
        )
        return result.scalar_one_or_none()
