import logging
import time
import threading
import uuid
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional
from fastapi import HTTPException, Request, status
from app.core.config import settings

logger = logging.getLogger("finpilot")


class SlidingWindowRateLimiter:
    """
    Sliding-window rate limiter supporting shared Redis storage when `REDIS_URL`
    is configured, with automatic thread-safe in-memory fallback for tests/dev.
    Enforces trusted-proxy verification for X-Forwarded-For resolution.
    """

    def __init__(self, key_prefix: str, limit_provider: Callable[[], int], window_seconds: int = 60):
        self.key_prefix = key_prefix
        self.limit_provider = limit_provider
        self.window_seconds = window_seconds
        self._requests: Dict[str, List[float]] = defaultdict(list)
        self._lock = threading.Lock()
        self._redis_client: Optional[Any] = None
        self._redis_url: Optional[str] = None

    def _get_redis_client(self) -> Optional[Any]:
        redis_url = getattr(settings, "REDIS_URL", None)
        if not redis_url:
            return None
        if self._redis_client is not None and self._redis_url == redis_url:
            return self._redis_client
        try:
            import redis.asyncio as aioredis
            self._redis_client = aioredis.from_url(redis_url, decode_responses=True)
            self._redis_url = redis_url
            return self._redis_client
        except Exception as exc:
            logger.warning(f"Redis rate-limit client init failed, using in-memory fallback: {exc}")
            return None

    def _get_client_identifier(self, request: Request) -> str:
        direct_ip = request.client.host if request.client else "unknown_client"
        trusted_proxies = settings.trusted_proxies_list

        # Trust X-Forwarded-For ONLY when request originates from explicitly configured trusted proxies
        if direct_ip in trusted_proxies:
            forwarded = request.headers.get("X-Forwarded-For")
            if forwarded:
                parts = [p.strip() for p in forwarded.split(",") if p.strip()]
                client_ip = next((ip for ip in reversed(parts) if ip not in trusted_proxies), parts[0] if parts else direct_ip)
            else:
                client_ip = direct_ip
        else:
            client_ip = direct_ip

        return f"{self.key_prefix}:{client_ip}"

    def check_rate_limit(self, request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return

        limit = self.limit_provider()
        if limit <= 0:
            return

        key = self._get_client_identifier(request)
        now = time.time()
        window_start = now - self.window_seconds

        with self._lock:
            active = [t for t in self._requests.get(key, []) if t > window_start]
            if not active:
                self._requests.pop(key, None)
            else:
                self._requests[key] = active

            if len(active) >= limit:
                retry_after = int(self.window_seconds - (now - active[0])) + 1
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please try again later.",
                    headers={"Retry-After": str(max(1, retry_after))},
                )

            self._requests[key].append(now)

    async def check_rate_limit_async(self, request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return

        limit = self.limit_provider()
        if limit <= 0:
            return

        redis_client = self._get_redis_client()
        if redis_client is None:
            self.check_rate_limit(request)
            return

        key = f"ratelimit:{self._get_client_identifier(request)}"
        now = time.time()
        window_start = now - self.window_seconds
        member = f"{now}:{uuid.uuid4().hex}"

        try:
            pipe = redis_client.pipeline(transaction=True)
            pipe.zremrangebyscore(key, 0, window_start)
            pipe.zcard(key)
            pipe.zadd(key, {member: now})
            pipe.expire(key, self.window_seconds + 5)
            results = await pipe.execute()
            current_count = int(results[1])

            if current_count >= limit:
                await redis_client.zrem(key, member)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Rate limit exceeded. Please try again later.",
                    headers={"Retry-After": str(self.window_seconds)},
                )
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning(f"Redis rate-limit check failed, falling back to in-memory: {exc}")
            self.check_rate_limit(request)

    def reset(self) -> None:
        """Clear recorded requests (useful for tests)."""
        with self._lock:
            self._requests.clear()

    async def __call__(self, request: Request) -> None:
        await self.check_rate_limit_async(request)


# Backward-compatible alias
InMemoryRateLimiter = SlidingWindowRateLimiter

# Pre-configured route rate limiters
rate_limit_auth = SlidingWindowRateLimiter("auth", lambda: settings.RATE_LIMIT_AUTH_PER_MINUTE)
rate_limit_ai = SlidingWindowRateLimiter("ai", lambda: settings.RATE_LIMIT_AI_PER_MINUTE)
rate_limit_import = SlidingWindowRateLimiter("import", lambda: settings.RATE_LIMIT_IMPORT_PER_MINUTE)
rate_limit_general = SlidingWindowRateLimiter("general", lambda: settings.RATE_LIMIT_DEFAULT_PER_MINUTE)
