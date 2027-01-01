import html
import logging
from collections.abc import AsyncIterator
from urllib.parse import quote

from lighthouse.sources.base import (
    BoardRef,
    FetchBatch,
    FetchContext,
    RawJob,
    fetch_boards,
    html_to_text,
    listing_fingerprint,
    parse_iso,
    slug_company,
    str_or_none,
    stream_board,
)
from lighthouse.sources.http import get_json, stream_response

log = logging.getLogger(__name__)

HOST = "boards-api.greenhouse.io"
ITEMS = "jobs.item"  # ijson prefix of the job array: {"jobs": [...]}


class GreenhouseSource:
    """Lists each board without descriptions (`?content=true` costs ~15x the bytes) and fetches a job's
    description with `describe` only when the pipeline needs it (wanted and new or changed)."""

    name = "greenhouse"

    def __init__(self) -> None:
        self._slugs: dict[int, str] = {}
        self._slugs_of: list[BoardRef] | None = None  # the ctx.boards list `_slugs` was built from

    def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        return fetch_boards(ctx, self.name, self._fetch_board)

    async def _fetch_board(self, ctx: FetchContext, board: BoardRef) -> FetchBatch:
        url = f"https://{HOST}/v1/boards/{board.slug}/jobs"
        async with stream_response(ctx.http, HOST, url) as resp:
            return await stream_board(self.name, board, resp, ITEMS, lambda item: self._parse(item, board, ctx))

    def _parse(self, item: object, board: BoardRef, ctx: FetchContext) -> RawJob | None:
        if not isinstance(item, dict):
            return None
        job_id, title, url = (
            str_or_none(item.get("id")),
            str_or_none(item.get("title")),
            str_or_none(item.get("absolute_url")),
        )
        if not (job_id and title and url):
            return None
        loc = item.get("location")
        location = str_or_none(loc.get("name")) if isinstance(loc, dict) else None
        raw_date = item.get("first_published") or item.get("updated_at")
        return RawJob(
            source=self.name,
            source_job_id=job_id,
            url=url,
            title=title,
            company=str_or_none(item.get("company_name")) or slug_company(board.slug),
            location=location,
            description=None,  # deferred: see `describe`
            posted_at=parse_iso(raw_date, ctx.now),
            remote_flag=True if location and "remote" in location.lower() else None,
            ats_board_id=board.id,
            listing_hash=listing_fingerprint(title, location, item.get("updated_at"), item.get("first_published"), url),
        )

    async def describe(self, ctx: FetchContext, job: RawJob) -> str | None:
        """The job's plain-text description from `/v1/boards/{slug}/jobs/{id}` (same paced client as the
        listing). None on a non-200 answer, a body without `content`, invalid JSON or a transport error."""
        slug = self._slug(ctx, job.ats_board_id)
        if slug is None:
            return None
        url = f"https://{HOST}/v1/boards/{slug}/jobs/{quote(job.source_job_id, safe='')}"
        try:
            status, body = await get_json(ctx.http, HOST, url)
            content = body.get("content") if isinstance(body, dict) else None
            if not isinstance(content, str):
                log.debug("greenhouse %s job %s: no description (HTTP %d)", slug, job.source_job_id, status)
                return None
            return html_to_text(html.unescape(content))
        except Exception as exc:  # transport error, invalid JSON, ...: the job is retried next run
            log.debug("greenhouse %s job %s: describe failed: %r", slug, job.source_job_id, exc)
            return None

    def _slug(self, ctx: FetchContext, board_id: int | None) -> str | None:
        if self._slugs_of is not ctx.boards:
            self._slugs = {b.id: b.slug for b in ctx.boards if b.ats == self.name}
            self._slugs_of = ctx.boards
        return self._slugs.get(board_id) if board_id is not None else None
