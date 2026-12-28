import logging
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from email.utils import parsedate_to_datetime

import httpx

from lighthouse.sources.base import FetchBatch, FetchContext, RawJob, clean_posted_at, html_to_text
from lighthouse.sources.http import host_limiter

log = logging.getLogger(__name__)

HOST = "weworkremotely.com"
FEED_URL = "https://weworkremotely.com/remote-jobs.rss"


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
        async with host_limiter(HOST):
            resp: httpx.Response = await ctx.http.get(FEED_URL)
        if resp.status_code != 200:
            return FetchBatch(self.name, status=resp.status_code, error=f"HTTP {resp.status_code}")
        root = ET.fromstring(resp.content)
        jobs: dict[str, RawJob] = {}
        for item in root.iter("item"):
            try:
                job = self._parse(item, ctx)
            except Exception as exc:
                log.debug("wwr: skipping unparseable item: %r", exc)
                continue
            if job is not None:
                jobs.setdefault(job.source_job_id, job)
        return FetchBatch(self.name, list(jobs.values()), status=200)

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
