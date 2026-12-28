import asyncio
import weakref

import httpx

TIMEOUT_SECONDS = 20
DEFAULT_PER_HOST = 8

_limiters: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]]" = (
    weakref.WeakKeyDictionary()
)


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, headers={"User-Agent": "Lighthouse/1.0"}, follow_redirects=True
    )


def host_limiter(host: str) -> asyncio.Semaphore:
    """Shared semaphore bounding concurrent requests to `host` (per event loop)."""
    per_loop = _limiters.setdefault(asyncio.get_running_loop(), {})
    if host not in per_loop:
        per_loop[host] = asyncio.Semaphore(DEFAULT_PER_HOST)
    return per_loop[host]


async def get_json(
    client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
) -> tuple[int, object | None]:
    """GET under the per-host limit. Returns (status, parsed body); body is None unless 200 with valid JSON.

    Raises httpx.HTTPError on transport failure; invalid JSON raises ValueError.
    """
    async with host_limiter(host):
        resp = await client.get(url, headers=headers)
    if resp.status_code != 200:
        return resp.status_code, None
    return 200, resp.json()
