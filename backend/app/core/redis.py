from redis.asyncio import Redis


def create_redis_client(url: str, *, socket_timeout: float | None = 1.0) -> Redis:
    """Create a lazily connecting Redis client.

    The health check uses a short socket timeout; the job queue uses no read timeout because
    blocking pop waits for new jobs.
    """
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=1.0,
        socket_timeout=socket_timeout,
    )
