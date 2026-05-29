"""
Ingestion worker entry point.

Usage:
    source venv/bin/activate
    python -m app.worker

Or via Docker:
    command: python -m app.worker
"""
import asyncio
import logging
import signal

from app.core.redis_client import get_redis_client
from app.utils.logger import setup_logging
from app.worker.queue import dequeue_run

setup_logging()
logger = logging.getLogger("app.worker")

_running = True


def _handle_signal(*_) -> None:
    global _running
    logger.info("Worker shutting down…")
    _running = False


async def main() -> None:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    redis = get_redis_client()
    logger.info("Worker started — waiting for jobs")

    while _running:
        job = await dequeue_run(redis, timeout=5)
        if job is None:
            continue

        run_id = job.get("run_id")
        logger.info("Dequeued run %s", run_id, extra={"run_id": run_id})

        try:
            # Phase 2: import and call the executor here
            # from app.worker.executor import execute_run
            # await execute_run(run_id)
            logger.info("Run %s processed (executor stub)", run_id)
        except Exception:
            logger.exception("Run %s failed", run_id, extra={"run_id": run_id})

    await redis.aclose()
    logger.info("Worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
