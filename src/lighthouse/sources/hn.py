import logging
import re
from collections.abc import AsyncIterator
from datetime import datetime

from lighthouse.sources.base import FetchBatch, FetchContext, RawJob, html_to_text, parse_iso, str_or_none
from lighthouse.sources.http import get_json

log = logging.getLogger(__name__)

HOST = "hn.algolia.com"
SEARCH_URL = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=30"
ITEM_URL = "https://hn.algolia.com/api/v1/items/{}"
_P_TAG = re.compile(r"<p\b[^>]*>", re.IGNORECASE)
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _month_labels(now: datetime) -> list[str]:
    prev_year, prev_month = (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
    return [f"{MONTHS[now.month - 1]} {now.year}", f"{MONTHS[prev_month - 1]} {prev_year}"]


class HNSource:
    name = "hn"

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        try:
            status, body = await get_json(ctx.http, HOST, SEARCH_URL)
            hits = body.get("hits") if isinstance(body, dict) else None
            if not isinstance(hits, list):
                yield FetchBatch(
                    self.name, status=status, error=f"HTTP {status}" if body is None else "unexpected response shape"
                )
                return
            story_ids = self._story_ids(hits, ctx.now)
        except Exception as exc:
            log.warning("hn search failed: %r", exc)
            yield FetchBatch(self.name, error=f"{type(exc).__name__}: {exc}")
            return
        for story_id in story_ids:
            try:
                yield await self._story(ctx, story_id)
            except Exception as exc:
                log.warning("hn story %s failed: %r", story_id, exc)
                yield FetchBatch(self.name, error=f"{type(exc).__name__}: {exc}")

    @staticmethod
    def _story_ids(hits: list, now: datetime) -> list[str]:
        ids = []
        for label in _month_labels(now):
            for hit in hits:
                title = hit.get("title") if isinstance(hit, dict) else None
                if isinstance(title, str) and "who is hiring" in title.lower() and label in title:
                    story_id = str_or_none(hit.get("objectID"))
                    if story_id:
                        ids.append(story_id)
                        break
        return ids

    async def _story(self, ctx: FetchContext, story_id: str) -> FetchBatch:
        status, body = await get_json(ctx.http, HOST, ITEM_URL.format(story_id))
        children = body.get("children") if isinstance(body, dict) else None
        if not isinstance(children, list):
            return FetchBatch(
                self.name, status=status, error=f"HTTP {status}" if body is None else "unexpected response shape"
            )
        jobs: dict[str, RawJob] = {}
        for child in children:
            try:
                job = self._parse(child, ctx)
            except Exception as exc:
                log.debug("hn: skipping unparseable comment: %r", exc)
                continue
            if job is not None:
                jobs.setdefault(job.source_job_id, job)
        return FetchBatch(self.name, list(jobs.values()), status=status)

    def _parse(self, item: object, ctx: FetchContext) -> RawJob | None:
        if not isinstance(item, dict) or item.get("deleted") or item.get("dead"):
            return None
        comment_id, raw = str_or_none(item.get("id")), item.get("text")
        if not comment_id or not isinstance(raw, str):
            return None
        text = html_to_text(_P_TAG.sub("<br>", raw))  # HN separates paragraphs with unclosed <p>
        if not text:
            return None
        return RawJob(
            source=self.name,
            source_job_id=comment_id,
            url=f"https://news.ycombinator.com/item?id={comment_id}",
            title=text.splitlines()[0],
            company=None,
            location=None,
            description=text,
            posted_at=parse_iso(item.get("created_at"), ctx.now),
            remote_flag=None,
        )
