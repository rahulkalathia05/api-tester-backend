"""
Redis-backed run queue.

Jobs are JSON-encoded strings pushed to a list.
The worker uses BLPOP for a blocking pop with timeout.
"""
import json
from typing import Any

import redis.asyncio as redis

from app.config import settings


async def enqueue_run(redis_client: redis.Redis, run_id: str, **meta: Any) -> None:
    payload = json.dumps({"run_id": run_id, **meta})
    await redis_client.rpush(settings.RUN_QUEUE_KEY, payload)


async def dequeue_run(redis_client: redis.Redis, timeout: int = 5) -> dict | None:
    result = await redis_client.blpop([settings.RUN_QUEUE_KEY], timeout=timeout)
    if result is None:
        return None
    _, raw = result
    return json.loads(raw)


async def queue_length(redis_client: redis.Redis) -> int:
    return await redis_client.llen(settings.RUN_QUEUE_KEY)
