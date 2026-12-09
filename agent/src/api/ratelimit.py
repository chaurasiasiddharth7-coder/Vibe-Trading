"""Per-caller request limits, so one runaway script or tab cannot starve the desk.

Two token buckets per caller: a general one (default 50 requests a second, burst 200) and a tighter one for
requests that start work or touch live trading (default 5 a second, burst 15). A caller is the bearer key
(hashed) or, without one, the client address (the first ``X-Forwarded-For`` hop when the peer is the local proxy).
Over the limit the answer is ``429`` with ``Retry-After``.

Settings: ``API_RATE_LIMIT_RPS`` (0 turns the limiter off), ``API_RATE_LIMIT_BURST``, ``API_RATE_LIMIT_HEAVY_RPS``.
In process and dependency free, like the rest of the API (one worker, no shared cache).
"""

from __future__ import annotations

import hashlib
import math
import os
import threading
import time

from fastapi import Request
from fastapi.responses import JSONResponse

_EXEMPT = ("/live", "/health", "/favicon.ico")
_HEAVY_PREFIXES = ("/api/desk/board/scan", "/api/desk/board/replay", "/api/desk/live", "/api/desk/intraday",
                   "/api/desk/btst", "/live/", "/swarm", "/runs", "/sessions")
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
_MAX_BUCKETS = 5000


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


class _Bucket:
    __slots__ = ("tokens", "stamp")

    def __init__(self, tokens: float, stamp: float) -> None:
        self.tokens, self.stamp = tokens, stamp


class TokenBuckets:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._b: dict[tuple[str, str], _Bucket] = {}

    def take(self, key: str, kind: str, rate: float, burst: float, now: float | None = None) -> float:
        """Spend one token. Returns 0 when allowed, else the seconds until one is free."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if len(self._b) > _MAX_BUCKETS:
                self._b = {k: v for k, v in self._b.items() if now - v.stamp < 60}
            b = self._b.get((key, kind))
            if b is None:
                b = self._b[(key, kind)] = _Bucket(burst, now)
            b.tokens = min(burst, b.tokens + (now - b.stamp) * rate)
            b.stamp = now
            if b.tokens >= 1:
                b.tokens -= 1
                return 0.0
            return (1 - b.tokens) / rate

    def reset(self) -> None:
        with self._lock:
            self._b.clear()


_BUCKETS = TokenBuckets()


def reset() -> None:
    _BUCKETS.reset()


def caller_key(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer ") and len(auth) > 8:
        return "k:" + hashlib.sha256(auth[7:].strip().encode()).hexdigest()[:16]
    peer = request.client.host if request.client else "unknown"
    if peer in ("127.0.0.1", "::1"):
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if fwd:
            return "ip:" + fwd[:45]
    return "ip:" + peer


def is_heavy(request: Request) -> bool:
    return request.method.upper() in _MUTATING and request.url.path.startswith(_HEAVY_PREFIXES)


async def rate_limit_middleware(request: Request, call_next):
    rps = _env_float("API_RATE_LIMIT_RPS", 50.0)
    if rps <= 0 or request.method.upper() == "OPTIONS" or request.url.path in _EXEMPT:
        return await call_next(request)
    key = caller_key(request)
    burst = max(_env_float("API_RATE_LIMIT_BURST", 200.0), 1.0)
    wait = _BUCKETS.take(key, "all", rps, burst)
    if wait == 0 and is_heavy(request):
        heavy = max(_env_float("API_RATE_LIMIT_HEAVY_RPS", 5.0), 0.1)
        wait = _BUCKETS.take(key, "heavy", heavy, max(heavy * 3, 1.0))
    if wait > 0:
        retry = max(1, math.ceil(wait))
        return JSONResponse(status_code=429, headers={"Retry-After": str(retry)},
                            content={"detail": f"Too many requests. Try again in {retry}s."})
    return await call_next(request)
