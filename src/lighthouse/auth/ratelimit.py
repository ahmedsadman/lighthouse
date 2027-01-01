"""Small in-memory sliding-window rate limiter for the unauthenticated auth endpoints (single web process)."""

import math
from collections import deque
from datetime import datetime, timedelta

from fastapi import HTTPException, Request

from lighthouse import clock

AUTH_MAX_REQUESTS = 10
AUTH_WINDOW = timedelta(minutes=5)
_MAX_KEYS = 10_000  # bound memory under address-spraying; expired buckets are swept first


class RateLimiter:
    def __init__(self, max_requests: int, window: timedelta):
        self.max_requests = max_requests
        self.window = window
        self._hits: dict[str, deque[datetime]] = {}

    def hit(self, key: str) -> int | None:
        """Record a request. Returns None when allowed, else the seconds until the next one is."""
        now = clock.utcnow()
        cutoff = now - self.window
        if len(self._hits) >= _MAX_KEYS and key not in self._hits:
            self._sweep(cutoff)
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= self.max_requests:
            return max(1, math.ceil((hits[0] - cutoff).total_seconds()))
        hits.append(now)
        return None

    def _sweep(self, cutoff: datetime) -> None:
        for key in [k for k, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            del self._hits[key]
        if len(self._hits) >= _MAX_KEYS:  # still full: forget the oldest buckets
            for key in sorted(self._hits, key=lambda k: self._hits[k][-1])[: len(self._hits) // 2]:
                del self._hits[key]


def client_ip(request: Request) -> str:
    """Cloudflare's `CF-Connecting-IP` when trusted (TRUST_CF_CONNECTING_IP) and present, else the peer address, else
    "unknown"."""
    if request.app.state.settings.trust_cf_connecting_ip:
        cf = request.headers.get("cf-connecting-ip", "").strip()
        if cf:
            return cf
    return request.client.host if request.client else "unknown"


def limit_auth(request: Request) -> None:
    """Dependency: per client IP and endpoint. With TRUST_CF_CONNECTING_IP (production: the origin only accepts
    traffic from Cloudflare) `CF-Connecting-IP` identifies the real client; otherwise the peer address is used."""
    limiter: RateLimiter = request.app.state.auth_limiter
    ip = client_ip(request)
    retry = limiter.hit(f"{ip} {request.url.path}")
    if retry is not None:
        raise HTTPException(
            status_code=429, detail="Too many attempts, try again later", headers={"Retry-After": str(retry)}
        )
