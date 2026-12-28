import asyncio
import weakref

import httpx

TIMEOUT_SECONDS = 20
USER_AGENT = "Lighthouse/1.0"
DEFAULT_PER_HOST = 8

_limiters: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]]" = (
    weakref.WeakKeyDictionary()
)


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    )


def host_limiter(host: str) -> asyncio.Semaphore:
    """Shared semaphore bounding concurrent requests to `host` (per event loop)."""
    per_loop = _limiters.setdefault(asyncio.get_running_loop(), {})
    if host not in per_loop:
        per_loop[host] = asyncio.Semaphore(DEFAULT_PER_HOST)
    return per_loop[host]


async def get_response(
    client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    """GET under the per-host limit (the body is read before the slot is released).

    Raises httpx.HTTPError on transport failure.
    """
    async with host_limiter(host):
        return await client.get(url, headers=headers)


def json_body(resp: httpx.Response) -> tuple[int, object | None]:
    """(status, parsed body); body is None unless 200. Invalid JSON raises ValueError."""
    if resp.status_code != 200:
        return resp.status_code, None
    return 200, resp.json()


async def get_json(
    client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
) -> tuple[int, object | None]:
    """GET under the per-host limit. Returns (status, parsed body); body is None unless 200 with valid JSON.

    Raises httpx.HTTPError on transport failure; invalid JSON raises ValueError.
    """
    return json_body(await get_response(client, host, url, headers))
