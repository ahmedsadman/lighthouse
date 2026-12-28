import asyncio
import logging
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from email.utils import parsedate_to_datetime

import httpx

from lighthouse.sources.base import FetchBatch, FetchContext, RawJob, clean_posted_at, html_to_text
from lighthouse.sources.http import host_limiter

log = logging.getLogger(__name__)

HOST = "weworkremotely.com"
FEED_URL = "https://weworkremotely.com/remote-jobs.rss"  # latest jobs across all categories (short)
# Category feeds reach further back than the main feed for the roles users search most.
CATEGORY_URL = "https://weworkremotely.com/categories/{}.rss"
CATEGORIES = (
    "remote-programming-jobs",
    "remote-devops-sysadmin-jobs",
    "remote-full-stack-programming-jobs",
    "remote-back-end-programming-jobs",
    "remote-front-end-programming-jobs",
    "remote-design-jobs",
    "remote-product-jobs",
    "remote-customer-support-jobs",
    "remote-sales-and-marketing-jobs",
)
FEED_URLS = (FEED_URL, *(CATEGORY_URL.format(c) for c in CATEGORIES))


def _text(item: ET.Element, tag: str) -> str | None:
    value = item.findtext(tag)
    return value.strip() or None if value else None


class WWRSource:
    name = "wwr"

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        try:
            batch = await self._fetch(ctx)
        except Exception as exc:  # a feed must never raise out of fetch
            log.warning("wwr failed: %r", exc)
            batch = FetchBatch(self.name, error=f"{type(exc).__name__}: {exc}")
        yield batch

    async def _fetch(self, ctx: FetchContext) -> FetchBatch:
        """Main feed plus category feeds, merged by guid (first occurrence kept). A failing feed is reported
        but does not lose the others."""
        results = await asyncio.gather(*(self._feed(ctx, url) for url in FEED_URLS), return_exceptions=True)
        jobs: dict[str, RawJob] = {}
        errors: list[str] = []
        status: int | None = 200
        for url, res in zip(FEED_URLS, results, strict=True):
            if isinstance(res, BaseException):
                errors.append(f"{url}: {type(res).__name__}: {res}")
                continue
            code, items = res
            if items is None:
                status = code
                errors.append(f"{url}: HTTP {code}")
                continue
            for job in items:
                jobs.setdefault(job.source_job_id, job)
        error = f"{len(errors)}/{len(FEED_URLS)} feeds failed: {errors[0]}" if errors else None
        return FetchBatch(self.name, list(jobs.values()), status=status, error=error)

    async def _feed(self, ctx: FetchContext, url: str) -> tuple[int, list[RawJob] | None]:
        async with host_limiter(HOST):
            resp: httpx.Response = await ctx.http.get(url)
        if resp.status_code != 200:
            return resp.status_code, None
        root = ET.fromstring(resp.content)
        jobs: list[RawJob] = []
        for item in root.iter("item"):
            try:
                job = self._parse(item, ctx)
            except Exception as exc:
                log.debug("wwr: skipping unparseable item: %r", exc)
                continue
            if job is not None:
                jobs.append(job)
        return 200, jobs

    def _parse(self, item: ET.Element, ctx: FetchContext) -> RawJob | None:
        raw_title, link = _text(item, "title"), _text(item, "link")
        job_id = _text(item, "guid") or link
        if not (raw_title and job_id and (link or job_id)):
            return None
        company: str | None = None
        title = raw_title
        if ":" in raw_title:
            head, _, tail = raw_title.partition(":")
            if head.strip() and tail.strip():
                company, title = head.strip(), tail.strip()
        posted = None
        pub = _text(item, "pubDate")
        if pub:
            try:
                posted = clean_posted_at(parsedate_to_datetime(pub), ctx.now)
            except (TypeError, ValueError):
                posted = None
        return RawJob(
            source=self.name,
            source_job_id=job_id,
            url=link or job_id,
            title=title,
            company=company,
            location=_text(item, "region"),
            description=html_to_text(item.findtext("description") or ""),
            posted_at=posted,
            remote_flag=True,
        )
