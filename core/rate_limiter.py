import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Union
from uuid import UUID
import redis

from core.config import settings

logger = logging.getLogger(__name__)

# Atomic Redis Lua script for Token Bucket rate limiting
TOKEN_BUCKET_LUA_SCRIPT = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1]) or 10
local refill_rate = tonumber(ARGV[2]) or 0.5
local requested = tonumber(ARGV[3]) or 1
local now = tonumber(ARGV[4]) or 0

if refill_rate <= 0 then
    refill_rate = 0.0001
end

-- Retrieve current bucket state
local data = redis.call("HMGET", key, "tokens", "last_updated")
local tokens = nil
local last_updated = nil

if data[1] then
    tokens = tonumber(data[1])
end
if data[2] then
    last_updated = tonumber(data[2])
end

if tokens == nil or last_updated == nil then
    -- First access: initialize bucket with full capacity
    tokens = capacity
    last_updated = now
else
    -- Refill tokens based on elapsed time since last request
    local elapsed = math.max(0, now - last_updated)
    tokens = math.min(capacity, tokens + (elapsed * refill_rate))
    last_updated = now
end

local allowed = 0
local remaining = tokens
local retry_after = 0

if tokens >= requested then
    allowed = 1
    tokens = tokens - requested
    remaining = tokens
else
    allowed = 0
    remaining = tokens
    retry_after = math.max(1, math.ceil((requested - tokens) / refill_rate))
end

-- Key TTL: Time needed to refill from 0 to full capacity + safety margin (min 3600s)
local ttl = math.max(3600, math.ceil((capacity / refill_rate) * 2))
redis.call("HMSET", key, "tokens", string.format("%.6f", tokens), "last_updated", string.format("%.6f", last_updated))
redis.call("EXPIRE", key, ttl)

return {allowed, string.format("%.6f", remaining), tostring(retry_after)}
"""


@dataclass
class RateLimitResult:
    allowed: bool
    remaining: float
    retry_after: int
    capacity: int


class TokenBucketRateLimiter:
    """
    Redis-backed Token-Bucket Rate Limiter with atomic Lua script execution.
    Keyed per tenant_id to isolate rate limit budgets across tenants.
    """

    def __init__(
        self,
        capacity: Optional[int] = None,
        refill_rate: Optional[float] = None,
        key_prefix: str = "rate_limit:booking",
        redis_url: Optional[str] = None,
    ):
        self.capacity = capacity if capacity is not None else settings.RATE_LIMIT_BOOKING_CAPACITY
        self.refill_rate = refill_rate if refill_rate is not None else settings.RATE_LIMIT_BOOKING_REFILL_RATE
        self.key_prefix = key_prefix
        self.redis_url = redis_url or settings.REDIS_URL
        self._redis_client: Optional[redis.Redis] = None
        self._script: Optional[Any] = None

    def _get_redis(self) -> redis.Redis:
        if self._redis_client is None:
            kwargs: Dict[str, Any] = {
                "decode_responses": True,
                "socket_connect_timeout": 3,
            }
            if self.redis_url.startswith("rediss://"):
                kwargs["ssl_cert_reqs"] = None
            self._redis_client = redis.Redis.from_url(self.redis_url, **kwargs)
        return self._redis_client

    def _get_script(self, r: redis.Redis) -> Any:
        if self._script is None:
            self._script = r.register_script(TOKEN_BUCKET_LUA_SCRIPT)
        return self._script

    def check_rate_limit(
        self,
        tenant_id: Union[str, UUID],
        requested: int = 1,
    ) -> RateLimitResult:
        """
        Atomically checks and consumes `requested` tokens from the tenant's bucket in Redis.
        Returns a RateLimitResult with allow status, remaining tokens, and retry-after wait time.
        """
        redis_key = f"{self.key_prefix}:{str(tenant_id)}"
        now_ts = time.time()

        try:
            r = self._get_redis()
            script = self._get_script(r)
            res = script(
                keys=[redis_key],
                args=[
                    self.capacity,
                    f"{self.refill_rate:.6f}",
                    requested,
                    f"{now_ts:.6f}",
                ],
            )
            # res is [allowed (1 or 0), remaining (str), retry_after (str)]
            allowed = bool(int(res[0]))
            remaining = max(0.0, float(res[1]))
            retry_after = int(float(res[2]))

            return RateLimitResult(
                allowed=allowed,
                remaining=remaining,
                retry_after=retry_after,
                capacity=self.capacity,
            )
        except Exception as exc:
            logger.error(f"Rate limiter Redis error: {exc}. Failing open.")
            return RateLimitResult(
                allowed=True,
                remaining=float(self.capacity - requested),
                retry_after=0,
                capacity=self.capacity,
            )
