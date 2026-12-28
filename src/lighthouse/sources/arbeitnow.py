import logging
from collections.abc import AsyncIterator

from lighthouse.sources.base import (
    ARBEITNOW_VISA_TAG,
    FetchBatch,
    FetchContext,
    RawJob,
    epoch_seconds,
    html_to_text,
    str_or_none,
)
from lighthouse.sources.http import get_json

log = logging.getLogger(__name__)

HOST = "www.arbeitnow.com"
BASE_URL = "https://www.arbeitnow.com/api/job-board-api"
MAX_PAGES = 20


class ArbeitnowSource:
    name = "arbeitnow"

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        try:
            batch = await self._fetch(ctx)
        except Exception as exc:  # a feed must never raise out of fetch
            log.warning("arbeitnow failed: %r", exc)
            batch = FetchBatch(self.name, error=f"{type(exc).__name__}: {exc}")
        yield batch

    async def _fetch(self, ctx: FetchContext) -> FetchBatch:
        jobs: dict[str, RawJob] = {}
        error: str | None = None
        status: int | None = None
        for url, tags in ((f"{BASE_URL}?visa_sponsorship=true", (ARBEITNOW_VISA_TAG,)), (BASE_URL, ())):
            err, status = await self._feed(ctx, url, tags, jobs)
            error = error or err
        return FetchBatch(self.name, list(jobs.values()), error=error, status=None if not error else status)

    async def _feed(
        self, ctx: FetchContext, url: str, tags: tuple[str, ...], jobs: dict[str, RawJob]
    ) -> tuple[str | None, int | None]:
        next_url: str | None = url
        for _ in range(MAX_PAGES):
            try:
                status, body = await get_json(ctx.http, HOST, next_url)
            except Exception as exc:
                return f"{type(exc).__name__}: {exc}", None
            if body is None:
                return f"HTTP {status}", status
            items = body.get("data") if isinstance(body, dict) else None
            if not isinstance(items, list):
                return "unexpected response shape", status
            for item in items:
                try:
                    job = self._parse(item, tags, ctx)
                except Exception as exc:
                    log.debug("arbeitnow: skipping unparseable item: %r", exc)
                    continue
                if job is None:
                    continue
                known = jobs.get(job.source_job_id)
                if known is None:
                    jobs[job.source_job_id] = job
                elif tags and not set(tags) <= set(known.tags):
                    jobs[job.source_job_id] = job
            links = body.get("links")
            nxt = links.get("next") if isinstance(links, dict) else None
            next_url = nxt if isinstance(nxt, str) and nxt else None
            if next_url is None:
                break
        return None, None

    def _parse(self, item: object, tags: tuple[str, ...], ctx: FetchContext) -> RawJob | None:
        if not isinstance(item, dict):
            return None
        slug, title, url = str_or_none(item.get("slug")), str_or_none(item.get("title")), str_or_none(item.get("url"))
        if not (slug and title and url):
            return None
        remote = item.get("remote")
        desc = item.get("description")
        return RawJob(
            source=self.name,
            source_job_id=slug,
            url=url,
            title=title,
            company=str_or_none(item.get("company_name")),
            location=str_or_none(item.get("location")),
            description=html_to_text(desc) if isinstance(desc, str) else "",
            posted_at=epoch_seconds(item.get("created_at"), ctx.now),
            remote_flag=remote if isinstance(remote, bool) else None,
            tags=tags,
        )
