import asyncio
import logging
from collections.abc import AsyncIterator
from urllib.parse import urlencode

from lighthouse.matching.normalize import chip_key
from lighthouse.sources.base import FetchBatch, FetchContext, RawJob, epoch_seconds, html_to_text, str_or_none
from lighthouse.sources.http import get_json

log = logging.getLogger(__name__)

HOST = "himalayas.app"
SEARCH_URL = "https://himalayas.app/jobs/api/search"
MAX_REQUESTS = 60
MAX_PAGES = 5
PAGE_SIZE = 20


class HimalayasSource:
    name = "himalayas"

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        try:
            batch = await self._fetch(ctx)
        except Exception as exc:  # a feed must never raise out of fetch
            log.warning("himalayas failed: %r", exc)
            batch = FetchBatch(self.name, error=f"{type(exc).__name__}: {exc}")
        yield batch

    @staticmethod
    def _queries(ctx: FetchContext) -> list[tuple[str, str | None]]:
        """Page-1 queries in priority order, so the request cap is shared fairly: every title's worldwide query,
        then country queries round-robin across titles (residence countries first, then relocation targets)."""
        titles: dict[str, str] = {}
        for title in ctx.titles:  # one query per normalized title; the shortest wording is the broadest search
            key = chip_key(title) or title.casefold().strip()
            if key not in titles or len(title) < len(titles[key]):
                titles[key] = title
        ordered = list(titles.values())
        countries = list(dict.fromkeys([*sorted(ctx.residence_countries), *sorted(ctx.countries)]))
        return [(t, None) for t in ordered] + [(t, c) for c in countries for t in ordered]

    async def _fetch(self, ctx: FetchContext) -> FetchBatch:
        queries = self._queries(ctx)
        if not queries:
            return FetchBatch(self.name)
        headers = {"Authorization": f"Bearer {ctx.himalayas_key}"} if ctx.himalayas_key else None

        async def one(title: str, country: str | None, page: int) -> tuple[int, object | None]:
            params = {"q": title, **({"country": country} if country else {}), **({"page": page} if page > 1 else {})}
            return await get_json(ctx.http, HOST, f"{SEARCH_URL}?{urlencode(params)}", headers)

        jobs: dict[str, RawJob] = {}
        errors: list[str] = []
        status: int | None = None
        sent = 0
        active = queries  # breadth-first: page 1 of every query (in priority order), then page 2 of those with more
        for page in range(1, MAX_PAGES + 1):
            if not active:
                break
            if sent + len(active) > MAX_REQUESTS:
                log.warning("himalayas: capping requests at %d (page %d)", MAX_REQUESTS, page)
                active = active[: MAX_REQUESTS - sent]
                capped = True
            else:
                capped = False
            sent += len(active)
            results = await asyncio.gather(*(one(t, c, page) for t, c in active), return_exceptions=True)
            more = []
            for query, res in zip(active, results, strict=True):
                if isinstance(res, BaseException):
                    errors.append(f"{type(res).__name__}: {res}")
                    continue
                code, body = res
                if body is None:
                    status = code
                    errors.append(f"HTTP {code}")
                    continue
                items = body.get("jobs") if isinstance(body, dict) else None
                if not isinstance(items, list):
                    errors.append("unexpected response shape")
                    continue
                for item in items:
                    try:
                        job = self._parse(item, ctx)
                    except Exception as exc:
                        log.debug("himalayas: skipping unparseable item: %r", exc)
                        continue
                    if job is not None:
                        jobs.setdefault(job.source_job_id, job)
                limit = body.get("limit")
                full = limit if isinstance(limit, int) and limit > 0 else PAGE_SIZE
                if len(items) >= full:
                    more.append(query)
            if capped:
                break
            active = more
        error = None
        if errors:
            error = f"{len(errors)}/{sent} requests failed: {errors[0]}"
        return FetchBatch(self.name, list(jobs.values()), error=error, status=status)

    def _parse(self, item: object, ctx: FetchContext) -> RawJob | None:
        if not isinstance(item, dict):
            return None
        url = str_or_none(item.get("applicationLink")) or str_or_none(item.get("guid"))
        job_id = str_or_none(item.get("guid")) or url
        title = str_or_none(item.get("title"))
        if not (job_id and url and title):
            return None
        raw_locs = item.get("locationRestrictions")
        locs = [s for s in (str_or_none(x) for x in raw_locs) if s] if isinstance(raw_locs, list) else []
        desc = item.get("description")
        return RawJob(
            source=self.name,
            source_job_id=job_id,
            url=url,
            title=title,
            company=str_or_none(item.get("companyName")),
            location="; ".join(locs) or None,
            description=html_to_text(desc) if isinstance(desc, str) else (str_or_none(item.get("excerpt")) or ""),
            posted_at=epoch_seconds(item.get("pubDate"), ctx.now),
            remote_flag=True,
        )
