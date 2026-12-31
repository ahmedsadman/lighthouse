import html
from collections.abc import AsyncIterator

from lighthouse.sources.base import (
    BoardRef,
    FetchBatch,
    FetchContext,
    RawJob,
    fetch_boards,
    html_to_text,
    parse_iso,
    slug_company,
    str_or_none,
    stream_board,
)
from lighthouse.sources.http import stream_response

HOST = "boards-api.greenhouse.io"
ITEMS = "jobs.item"  # ijson prefix of the job array: {"jobs": [...]}


class GreenhouseSource:
    name = "greenhouse"

    def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        return fetch_boards(ctx, self.name, self._fetch_board)

    async def _fetch_board(self, ctx: FetchContext, board: BoardRef) -> FetchBatch:
        url = f"https://{HOST}/v1/boards/{board.slug}/jobs?content=true"
        async with stream_response(ctx.http, HOST, url) as resp:
            return await stream_board(self.name, board, resp, ITEMS, lambda item: self._parse(item, board, ctx))

    def _parse(self, item: object, board: BoardRef, ctx: FetchContext) -> RawJob | None:
        if not isinstance(item, dict):
            return None
        job_id, title, url = str_or_none(item.get("id")), str_or_none(item.get("title")), str_or_none(item.get("absolute_url"))
        if not (job_id and title and url):
            return None
        loc = item.get("location")
        location = str_or_none(loc.get("name")) if isinstance(loc, dict) else None
        raw_date = item.get("first_published") or item.get("updated_at")
        content = item.get("content")
        description = html_to_text(html.unescape(content)) if isinstance(content, str) else ""
        return RawJob(
            source=self.name,
            source_job_id=job_id,
            url=url,
            title=title,
            company=str_or_none(item.get("company_name")) or slug_company(board.slug),
            location=location,
            description=description,
            posted_at=parse_iso(raw_date, ctx.now),
            remote_flag=True if location and "remote" in location.lower() else None,
            ats_board_id=board.id,
        )
