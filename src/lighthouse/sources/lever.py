from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime

import httpx

from lighthouse.sources.base import (
    BoardRef,
    FetchBatch,
    FetchContext,
    RawJob,
    clean_posted_at,
    fetch_boards,
    html_to_text,
    slug_company,
    str_or_none,
    stream_board,
)
from lighthouse.sources.http import stream_response

HOSTS = {"global": "api.lever.co", "eu": "api.eu.lever.co"}
ITEMS = "item"  # ijson prefix of the job array: the body is a top-level array


def _epoch_ms(value: object, now: datetime) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return clean_posted_at(datetime.fromtimestamp(value / 1000, tz=UTC), now)
    except (OverflowError, OSError, ValueError):
        return None


class LeverSource:
    name = "lever"

    def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]:
        return fetch_boards(ctx, self.name, self._fetch_board)

    async def _fetch_board(self, ctx: FetchContext, board: BoardRef) -> FetchBatch:
        host_key = "eu" if board.host == "eu" else "global"
        async with self._get(ctx, board, host_key) as resp:
            if not (resp.status_code == 404 and host_key == "global"):
                return await self._batch(ctx, board, resp)
        # Unknown on the global host: the board may live on the EU host. A 200 there records it (closure only
        # applies `detected_host` from complete batches, so a 200 with a broken body changes nothing).
        async with self._get(ctx, board, "eu") as resp:
            return await self._batch(ctx, board, resp, detected="eu" if resp.status_code == 200 else None)

    async def _batch(
        self, ctx: FetchContext, board: BoardRef, resp: httpx.Response, detected: str | None = None
    ) -> FetchBatch:
        return await stream_board(self.name, board, resp, ITEMS, lambda item: self._parse(item, board, ctx), detected)

    @staticmethod
    def _get(ctx: FetchContext, board: BoardRef, host_key: str) -> AbstractAsyncContextManager[httpx.Response]:
        host = HOSTS[host_key]
        return stream_response(ctx.http, host, f"https://{host}/v0/postings/{board.slug}?mode=json")

    def _parse(self, item: object, board: BoardRef, ctx: FetchContext) -> RawJob | None:
        if not isinstance(item, dict):
            return None
        job_id, title, url = (
            str_or_none(item.get("id")),
            str_or_none(item.get("text")),
            str_or_none(item.get("hostedUrl")),
        )
        if not (job_id and title and url):
            return None
        cats = item.get("categories") if isinstance(item.get("categories"), dict) else {}
        all_locs = cats.get("allLocations") if isinstance(cats.get("allLocations"), list) else []
        locs = [s for s in (str_or_none(x) for x in [cats.get("location"), *all_locs]) if s]
        location = "; ".join(dict.fromkeys(locs)) or None
        workplace = item.get("workplaceType")
        remote = workplace.lower() == "remote" if isinstance(workplace, str) and workplace else None
        return RawJob(
            source=self.name,
            source_job_id=job_id,
            url=url,
            title=title,
            company=slug_company(board.slug),
            location=location,
            description=self._description(item),
            posted_at=_epoch_ms(item.get("createdAt"), ctx.now),
            remote_flag=remote,
            ats_board_id=board.id,
        )

    @staticmethod
    def _description(item: dict) -> str:
        plain = item.get("descriptionPlain")
        if isinstance(plain, str) and plain.strip():
            parts = [plain.strip()]
        else:
            parts = [html_to_text(item["description"])] if isinstance(item.get("description"), str) else []
        for entry in item["lists"] if isinstance(item.get("lists"), list) else []:
            if not isinstance(entry, dict):
                continue
            heading = str_or_none(entry.get("text"))
            body = html_to_text(entry["content"]) if isinstance(entry.get("content"), str) else ""
            if heading or body:
                parts.append("\n".join(p for p in (heading, body) if p))
        extra = item.get("additionalPlain")
        if isinstance(extra, str) and extra.strip():
            parts.append(extra.strip())
        elif isinstance(item.get("additional"), str):
            parts.append(html_to_text(item["additional"]))
        return "\n\n".join(p for p in parts if p)
