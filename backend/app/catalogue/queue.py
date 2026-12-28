"""Redis job transport.

PostgreSQL is the source of truth for job state; Redis only wakes workers up quickly. The
worker also sweeps queued rows from the database, so a lost Redis message delays a job instead
of losing it.
"""

from __future__ import annotations

import logging
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


async def enqueue_job(redis: Redis, queue_name: str, job_id: UUID) -> bool:
    """Push a job id onto the Redis list. Returns False when Redis is unavailable."""
    try:
        await redis.rpush(queue_name, str(job_id))
        return True
    except (RedisError, OSError) as exc:
        logger.warning(
            "Could not enqueue job in Redis; the worker database sweep will recover it",
            extra={"extra_fields": {"job_id": str(job_id), "error": type(exc).__name__}},
        )
        return False


async def dequeue_job(redis: Redis, queue_name: str, *, block_seconds: int) -> UUID | None:
    """Blocking pop. Returns None on timeout or when the queue is unavailable."""
    try:
        entry = await redis.blpop([queue_name], timeout=block_seconds)
    except (RedisError, OSError) as exc:
        logger.warning(
            "Redis dequeue failed; falling back to the database sweep",
            extra={"extra_fields": {"error": type(exc).__name__}},
        )
        return None
    if not entry:
        return None
    raw_job_id = entry[1] if isinstance(entry, (list, tuple)) else entry
    try:
        return UUID(str(raw_job_id))
    except ValueError:
        logger.warning("Discarding malformed job id from Redis queue")
        return None
