"""
Zero-dependency, Cloudflare-aware sliding-window rate limiter and concurrency guard.
Designed for public self-hosted Folio instances behind cloudflared / reverse proxies.
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional, Tuple

from fastapi import Request
from fastapi.responses import JSONResponse

from . import config

# Path prefixes classified by resource cost
_HEAVY_PREFIXES = (
    "/api/pdf/",
    "/api/convert",
    "/api/images/to-pdf",
    "/api/markup/to-pdf",
    "/api/pipeline/run",
    "/api/archive/pack",
)
_EXEMPT_PATHS = ("/api/health", "/api/capabilities", "/")


def get_client_ip(request: Request) -> str:
    """Extract the real client IP safely behind Cloudflare Tunnel or reverse proxies."""
    if config.TRUST_PROXY_HEADERS:
        cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
        if cf_ip:
            return cf_ip[:64]
        xff = (request.headers.get("x-forwarded-for") or "").strip()
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first[:64]
        xri = (request.headers.get("x-real-ip") or "").strip()
        if xri:
            return xri[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _classify_request(path: str, method: str) -> Optional[Tuple[str, int, int]]:
    """Return (bucket_name, max_requests, window_seconds) or None if exempt."""
    if not path.startswith("/api/"):
        return None
    if path in _EXEMPT_PATHS:
        return None
    if path.startswith("/api/upload/chunk/"):
        return ("chunk", config.RATE_LIMIT_CHUNKS_PER_MIN, 60)
    if path in ("/api/upload", "/api/upload/init") and method == "POST":
        return ("upload", config.RATE_LIMIT_UPLOADS_PER_MIN, 60)
    if path.startswith("/api/sample"):
        return ("sample", 15, 60)
    if any(path.startswith(p) for p in _HEAVY_PREFIXES) and method == "POST":
        # Inspect is lightweight compared to Ghostscript/LibreOffice/Tesseract
        if path.startswith("/api/pdf/inspect/"):
            return ("read", config.RATE_LIMIT_READS_PER_MIN, 60)
        return ("job", config.RATE_LIMIT_JOBS_PER_MIN, 60)
    return ("read", config.RATE_LIMIT_READS_PER_MIN, 60)


class RateLimiter:
    def __init__(self) -> None:
        self._buckets: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
        self._active_per_ip: Dict[str, int] = defaultdict(int)
        self._active_global: int = 0
        self._lock = asyncio.Lock()
        self._last_prune = time.monotonic()

    def _prune_unlocked(self, now: float) -> None:
        if now - self._last_prune < 120.0:
            return
        self._last_prune = now
        stale_keys = [k for k, dq in self._buckets.items() if not dq or now - dq[-1] > 120.0]
        for k in stale_keys:
            del self._buckets[k]
        stale_ips = [ip for ip, cnt in self._active_per_ip.items() if cnt <= 0]
        for ip in stale_ips:
            del self._active_per_ip[ip]

    async def check_and_record(
        self, ip: str, bucket: str, limit: int, window_s: int
    ) -> Tuple[bool, int, int]:
        """Returns (allowed, remaining, retry_after_seconds)."""
        if limit <= 0:
            return True, 999999, 0
        now = time.monotonic()
        cutoff = now - window_s
        key = (ip, bucket)
        async with self._lock:
            self._prune_unlocked(now)
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry = max(1, int(dq[0] + window_s - now) + 1)
                return False, 0, retry
            dq.append(now)
            return True, max(0, limit - len(dq)), 0

    async def acquire_job_slot(self, ip: str) -> Optional[str]:
        """Returns error message if concurrency cap hit, else None."""
        async with self._lock:
            if config.MAX_CONCURRENT_JOBS_GLOBAL > 0 and self._active_global >= config.MAX_CONCURRENT_JOBS_GLOBAL:
                return "Server is currently processing too many jobs. Please try again in a few seconds."
            if config.MAX_CONCURRENT_JOBS_PER_IP > 0 and self._active_per_ip[ip] >= config.MAX_CONCURRENT_JOBS_PER_IP:
                return f"Too many simultaneous jobs from your IP (max {config.MAX_CONCURRENT_JOBS_PER_IP}). Wait for your current job to finish."
            self._active_global += 1
            self._active_per_ip[ip] += 1
            return None

    async def release_job_slot(self, ip: str) -> None:
        async with self._lock:
            self._active_global = max(0, self._active_global - 1)
            if self._active_per_ip[ip] > 0:
                self._active_per_ip[ip] -= 1


limiter = RateLimiter()


async def rate_limit_middleware(request: Request, call_next):
    if not config.RATE_LIMIT_ENABLED:
        return await call_next(request)

    spec = _classify_request(request.url.path, request.method)
    if spec is None:
        return await call_next(request)

    bucket, limit, window_s = spec
    ip = get_client_ip(request)
    allowed, remaining, retry_after = await limiter.check_and_record(ip, bucket, limit, window_s)

    rate_headers = {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Window": str(window_s),
    }

    if not allowed:
        rate_headers["Retry-After"] = str(retry_after)
        return JSONResponse(
            status_code=429,
            content={
                "detail": f"Rate limit reached ({limit} {bucket} requests per minute). Please retry in {retry_after}s."
            },
            headers=rate_headers,
        )

    acquired_slot = False
    if bucket == "job":
        busy_msg = await limiter.acquire_job_slot(ip)
        if busy_msg:
            return JSONResponse(
                status_code=503,
                content={"detail": busy_msg},
                headers={"Retry-After": "5", **rate_headers},
            )
        acquired_slot = True

    try:
        response = await call_next(request)
        for k, v in rate_headers.items():
            response.headers[k] = v
        return response
    finally:
        if acquired_slot:
            await limiter.release_job_slot(ip)
