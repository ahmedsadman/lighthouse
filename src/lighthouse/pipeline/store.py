"""Job storage helpers: identity/hash lookups, touch and upsert. Each write helper commits (short transactions)."""

import hashlib
import zlib
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import Job, PurgedJob
from lighthouse.pipeline.dedup import dedup_key
from lighthouse.sources.base import RawJob

CHUNK = 500

Key = tuple[str, str]

# Classification facts (copied from an original onto its cross-source duplicates).
CLS_FACTS = (
    "relocation_support",
    "visa_sponsorship",
    "work_auth_requirements",
    "work_mode",
    "employment_type",
    "remote_scope_type",
    "remote_scope_values",
    "locations",
    "titles",
    "company",
    "requirements",
    "yoe_min",
    "yoe_max",
    "evidence",
)
# Classification output, wiped when a job's content changes.
_CLS_COLUMNS = (*CLS_FACTS, "classified_at", "cls_error", "cls_content_hash")


def content_hash(job: RawJob) -> str:
    if job.description is None:  # never hash a missing description as "": it would look like a content change
        raise ValueError(f"deferred job {job.source}/{job.source_job_id} has no description yet")
    parts = (job.title, job.company or "", job.location or "", job.description)
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def _by_source(keys: list[Key]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for source, sid in dict.fromkeys(keys):
        grouped[source].append(sid)
    return grouped


async def lookup_known(db: AsyncSession, keys: list[Key]) -> dict[Key, tuple[int, str]]:
    """(source, source_job_id) -> (job_id, content_hash) for stored jobs."""
    found: dict[Key, tuple[int, str]] = {}
    for source, sids in _by_source(keys).items():
        for i in range(0, len(sids), CHUNK):
            rows = await db.execute(
                select(Job.source_job_id, Job.id, Job.content_hash).where(
                    Job.source == source, Job.source_job_id.in_(sids[i : i + CHUNK])
                )
            )
            found.update({(source, sid): (jid, h) for sid, jid, h in rows})
    return found


async def purged_keys(db: AsyncSession, keys: list[Key]) -> set[Key]:
    """Keys that were purged earlier (must not be re-ingested)."""
    found: set[Key] = set()
    for source, sids in _by_source(keys).items():
        for i in range(0, len(sids), CHUNK):
            rows = await db.execute(
                select(PurgedJob.source_job_id).where(
                    PurgedJob.source == source, PurgedJob.source_job_id.in_(sids[i : i + CHUNK])
                )
            )
            found.update((source, sid) for (sid,) in rows)
    return found


async def listing_hashes(db: AsyncSession, job_ids: list[int]) -> dict[int, str | None]:
    """job_id -> stored listing fingerprint (None for jobs stored from a full listing or before fingerprints)."""
    found: dict[int, str | None] = {}
    for i in range(0, len(job_ids), CHUNK):
        rows = await db.execute(select(Job.id, Job.listing_hash).where(Job.id.in_(job_ids[i : i + CHUNK])))
        found.update({job_id: h for job_id, h in rows})
    return found


async def touch_seen(
    db: AsyncSession, job_ids: list[int], now: datetime, listings: Mapping[int, str] | None = None
) -> None:
    """Mark jobs as still listed (and open). `listings` stores new listing fingerprints by job id."""
    for i in range(0, len(job_ids), CHUNK):
        await db.execute(update(Job).where(Job.id.in_(job_ids[i : i + CHUNK])).values(last_seen_at=now, closed_at=None))
    if listings:
        await db.execute(update(Job), [{"id": job_id, "listing_hash": h} for job_id, h in listings.items()])
    await db.commit()


def _content_values(job: RawJob, chash: str) -> dict:
    return {
        "ats_board_id": job.ats_board_id,
        "url": job.url,
        "title_raw": job.title,
        "company_raw": job.company,
        "location_raw": job.location,
        "description_z": zlib.compress(job.description.encode()),
        "content_hash": chash,
        "source_remote_flag": job.remote_flag,
        "source_tags": list(job.tags),
        "posted_at": job.posted_at,
        "posted_at_approx": job.posted_at is None,
        "dedup_key": dedup_key(job.company, job.title, job.location),
        "listing_hash": job.listing_hash,  # set for described deferred jobs, NULL for full listings
    }


async def upsert_jobs(
    db: AsyncSession, jobs: list[RawJob], now: datetime, hashes: Mapping[Key, str] | None = None
) -> dict[Key, int]:
    """Insert new jobs; refresh changed ones (clearing classification); touch unchanged ones.

    Returns (source, source_job_id) -> job id for every given job. Duplicate keys keep the first occurrence.
    `hashes` may carry already computed content hashes by key.
    """
    unique: dict[Key, RawJob] = {}
    for j in jobs:
        unique.setdefault((j.source, j.source_job_id), j)
    known = await lookup_known(db, list(unique))
    ids: dict[Key, int] = {}
    unchanged: list[int] = []
    new_rows: list[tuple[Key, Job]] = []
    for key, job in unique.items():
        chash = hashes[key] if hashes is not None and key in hashes else content_hash(job)
        if key in known:
            job_id, old_hash = known[key]
            ids[key] = job_id
            if old_hash == chash:
                unchanged.append(job_id)
                continue
            values = (
                _content_values(job, chash)
                | dict.fromkeys(_CLS_COLUMNS)
                | {
                    "cls_attempts": 0,
                    "gate_status": "pending",
                    "gate_paths": [],
                    "cls_status": "pending",
                    "last_seen_at": now,
                    "closed_at": None,
                }
            )
            await db.execute(update(Job).where(Job.id == job_id).values(**values))
        else:
            row = Job(
                source=job.source,
                source_job_id=job.source_job_id,
                first_seen_at=now,
                last_seen_at=now,
                **_content_values(job, chash),
            )
            new_rows.append((key, row))
    db.add_all(row for _, row in new_rows)
    await db.flush()
    ids.update({key: row.id for key, row in new_rows})
    for i in range(0, len(unchanged), CHUNK):
        await db.execute(
            update(Job).where(Job.id.in_(unchanged[i : i + CHUNK])).values(last_seen_at=now, closed_at=None)
        )
    await db.commit()
    return ids
