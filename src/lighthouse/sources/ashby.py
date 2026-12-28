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
)
from lighthouse.sources.http import get_json

HOST = "api.ashbyhq.com"


class AshbySource:
    name = "ashby"

    def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        return fetch_boards(ctx, self.name, self._fetch_board)

    async def _fetch_board(self, ctx: FetchContext, board: BoardRef) -> FetchBatch:
        url = f"https://{HOST}/posting-api/job-board/{board.slug}?includeCompensation=true"
        status, body = await get_json(ctx.http, HOST, url)
        if body is None:
            return FetchBatch(self.name, board_id=board.id, status=status, error=f"HTTP {status}")
        if not isinstance(body, dict) or not isinstance(body.get("jobs"), list):
            return FetchBatch(self.name, board_id=board.id, status=status, error="unexpected response shape")
        jobs: dict[str, RawJob] = {}
        for item in body["jobs"]:
            job = self._parse(item, board, ctx)
            if job is not None:
                jobs.setdefault(job.source_job_id, job)
        return FetchBatch(self.name, list(jobs.values()), board_id=board.id, complete=True, status=200)

    def _parse(self, item: object, board: BoardRef, ctx: FetchContext) -> RawJob | None:
        if not isinstance(item, dict):
            return None
        job_id, title = str_or_none(item.get("id")), str_or_none(item.get("title"))
        url = str_or_none(item.get("jobUrl")) or str_or_none(item.get("applyUrl"))
        if not (job_id and title and url):
            return None
        description = item.get("descriptionPlain")
        if not (isinstance(description, str) and description.strip()):
            html_desc = item.get("descriptionHtml")
            description = html_to_text(html_desc) if isinstance(html_desc, str) else ""
        workplace = item.get("workplaceType")
        if isinstance(workplace, str) and workplace:
            remote: bool | None = workplace.lower() == "remote"
        else:
            remote = item.get("isRemote") if isinstance(item.get("isRemote"), bool) else None
        return RawJob(
            source=self.name,
            source_job_id=job_id,
            url=url,
            title=title,
            company=slug_company(board.slug),
            location=str_or_none(item.get("location")),
            description=description.strip(),
            posted_at=parse_iso(item.get("publishedAt"), ctx.now),
            remote_flag=remote,
            ats_board_id=board.id,
        )
