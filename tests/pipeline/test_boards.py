"""Company-board list upkeep: automatic dataset import, discovery from other sources, health stats."""

import hashlib
from datetime import timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from lighthouse.models import AppState, AtsBoard
from lighthouse.pipeline import boards
from lighthouse.pipeline.boards import add_discovered, board_stats, discover, refresh_dataset
from lighthouse.sources.ats_import import import_ats

URL = "https://example.com/boards.csv"
CSV = b"ats,slug,company_name,open_jobs\ngreenhouse,stripe,Stripe,512\nashby,openai,OpenAI,90\nworkable,acme,Acme,3\n"
CSV2 = CSV + b"lever,palantir,Palantir,9\n"


async def _boards(session):
    session.expire_all()
    return {(b.ats, b.slug): b for b in (await session.execute(select(AtsBoard))).scalars()}


async def _state(session):
    session.expire_all()
    return {s.key: s.value for s in (await session.execute(select(AppState))).scalars()}


# ─── Automatic dataset import ───────────────────────────────────────────


async def test_first_run_imports_dataset_and_records_state(session, fixed_now):
    with respx.mock() as mock:
        mock.get(URL).respond(200, content=CSV)
        result = await refresh_dataset(session, URL, 30, fixed_now.now)
    assert result == {"dataset": "imported 2 new"}
    boards_ = await _boards(session)
    assert set(boards_) == {("greenhouse", "stripe"), ("ashby", "openai")}
    assert all(b.origin == "dataset" for b in boards_.values())
    state = await _state(session)
    assert state["ats_dataset_hash"] == hashlib.sha256(CSV).hexdigest()
    assert state["ats_dataset_checked_at"] == state["ats_dataset_changed_at"] == fixed_now.now.isoformat()


async def test_fresh_dataset_is_not_downloaded(session, fixed_now):
    with respx.mock() as mock:
        route = mock.get(URL).respond(200, content=CSV)
        await refresh_dataset(session, URL, 30, fixed_now.now)
        fixed_now.advance(days=29)
        assert await refresh_dataset(session, URL, 30, fixed_now.now) == {"dataset": "skipped (fresh)"}
    assert route.call_count == 1


async def test_stale_check_downloads_again_and_unchanged_file_keeps_changed_at(session, fixed_now):
    first = fixed_now.now
    with respx.mock() as mock:
        route = mock.get(URL).respond(200, content=CSV)
        await refresh_dataset(session, URL, 30, first)
        fixed_now.advance(days=31)
        assert await refresh_dataset(session, URL, 30, fixed_now.now) == {"dataset": "unchanged"}
    assert route.call_count == 2
    state = await _state(session)
    assert state["ats_dataset_checked_at"] == fixed_now.now.isoformat()
    assert state["ats_dataset_changed_at"] == first.isoformat()


async def test_changed_file_imports_new_rows_and_moves_changed_at(session, fixed_now):
    with respx.mock() as mock:
        mock.get(URL).respond(200, content=CSV)
        await refresh_dataset(session, URL, 30, fixed_now.now)
        fixed_now.advance(days=31)
        mock.get(URL).respond(200, content=CSV2)
        assert await refresh_dataset(session, URL, 30, fixed_now.now) == {"dataset": "imported 1 new"}
    assert ("lever", "palantir") in await _boards(session)
    state = await _state(session)
    assert state["ats_dataset_changed_at"] == fixed_now.now.isoformat()
    assert state["ats_dataset_hash"] == hashlib.sha256(CSV2).hexdigest()


async def test_recent_check_but_no_dataset_boards_downloads(session, fixed_now):
    """A recorded check does not count as fresh while there are no dataset boards (e.g. only manual ones)."""
    session.add(AppState(key="ats_dataset_checked_at", value=fixed_now.now.isoformat(), updated_at=fixed_now.now))
    session.add(AtsBoard(ats="ashby", slug="mine", origin="manual"))
    await session.commit()
    with respx.mock() as mock:
        route = mock.get(URL).respond(200, content=CSV)
        assert await refresh_dataset(session, URL, 30, fixed_now.now) == {"dataset": "imported 2 new"}
    assert route.call_count == 1


async def test_empty_url_disables_import(session, fixed_now):
    with respx.mock() as mock:  # any request would fail as unmocked
        assert await refresh_dataset(session, "", 30, fixed_now.now) == {"dataset": "disabled"}
        assert await refresh_dataset(session, "   ", 30, fixed_now.now) == {"dataset": "disabled"}
    assert not mock.calls
    assert await _boards(session) == {}


@pytest.mark.parametrize(
    "response, needle",
    [
        (httpx.Response(404), "HTTP 404"),
        (httpx.Response(200, content=b"<html>not a csv</html>"), "ats"),
        (httpx.Response(200, content=b""), "ats"),
        (httpx.Response(200, content=b"\xff\xfe\xfa bad utf8"), "decode"),
    ],
)
async def test_failed_download_is_recorded_and_keeps_the_list(session, fixed_now, response, needle):
    session.add(AtsBoard(ats="greenhouse", slug="kept", origin="dataset"))
    await session.commit()
    with respx.mock() as mock:
        mock.get(URL).mock(return_value=response)
        result = await refresh_dataset(session, URL, 30, fixed_now.now)
    assert result["dataset"] == "error" and needle in result["dataset_error"]
    assert set(await _boards(session)) == {("greenhouse", "kept")}
    assert "ats_dataset_checked_at" not in await _state(session)  # retried next run


async def test_network_error_is_recorded(session, fixed_now):
    with respx.mock() as mock:
        mock.get(URL).mock(side_effect=httpx.ConnectError("boom"))
        result = await refresh_dataset(session, URL, 30, fixed_now.now)
    assert result == {"dataset": "error", "dataset_error": "ConnectError: boom"}


async def test_database_error_during_import_is_recorded_not_raised(session, fixed_now, monkeypatch):
    from sqlalchemy.exc import OperationalError

    session.add(AtsBoard(ats="greenhouse", slug="kept", origin="dataset"))
    await session.commit()

    async def locked(db, rows):
        raise OperationalError("INSERT INTO ats_boards ...", {}, Exception("database is locked"))

    monkeypatch.setattr(boards, "import_ats", locked)
    with respx.mock() as mock:
        mock.get(URL).respond(200, content=CSV)
        result = await refresh_dataset(session, URL, 30, fixed_now.now)
    assert result["dataset"] == "error" and "OperationalError" in result["dataset_error"]
    assert "database is locked" in result["dataset_error"]
    assert set(await _boards(session)) == {("greenhouse", "kept")}  # session rolled back and still usable
    assert "ats_dataset_checked_at" not in await _state(session)  # retried next run


async def test_failing_rollback_after_a_database_error_is_logged_not_raised(session, fixed_now, monkeypatch, caplog):
    from sqlalchemy.exc import OperationalError

    async def locked(db, rows):
        raise OperationalError("INSERT INTO ats_boards ...", {}, Exception("database is locked"))

    async def broken_rollback():
        raise OperationalError("ROLLBACK", {}, Exception("disk I/O error"))

    monkeypatch.setattr(boards, "import_ats", locked)
    monkeypatch.setattr(session, "rollback", broken_rollback)
    with respx.mock() as mock:
        mock.get(URL).respond(200, content=CSV)
        result = await refresh_dataset(session, URL, 30, fixed_now.now)
    assert result["dataset"] == "error" and "database is locked" in result["dataset_error"]
    assert "disk I/O error" in caplog.text


async def test_merge_never_touches_manual_discovered_or_deactivated_rows(session, fixed_now):
    session.add_all(
        [
            AtsBoard(ats="greenhouse", slug="stripe", origin="manual", host="eu", active=False),
            AtsBoard(ats="ashby", slug="openai", origin="discovered", consecutive_failures=2),
            AtsBoard(ats="lever", slug="palantir", origin="dataset", active=False),
        ]
    )
    await session.commit()
    with respx.mock() as mock:
        mock.get(URL).respond(200, content=CSV2)
        assert await refresh_dataset(session, URL, 30, fixed_now.now) == {"dataset": "imported 0 new"}
    b = await _boards(session)
    assert len(b) == 3
    assert (
        b[("greenhouse", "stripe")].origin,
        b[("greenhouse", "stripe")].host,
        b[("greenhouse", "stripe")].active,
    ) == ("manual", "eu", False)
    assert (b[("ashby", "openai")].origin, b[("ashby", "openai")].consecutive_failures) == ("discovered", 2)
    assert b[("lever", "palantir")].active is False  # never reactivated


async def test_import_matches_existing_slugs_case_insensitively(session):
    session.add(AtsBoard(ats="ashby", slug="openai", origin="discovered"))
    await session.commit()
    assert await import_ats(session, [{"ats": "ashby", "slug": "OpenAI"}]) == 0


# ─── Discovery ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Apply: https://boards.greenhouse.io/Acme/jobs/123", {("greenhouse", "acme", "global")}),
        ("https://job-boards.greenhouse.io/acme-labs/jobs/9?gh_src=x", {("greenhouse", "acme-labs", "global")}),
        ("api https://boards-api.greenhouse.io/v1/boards/kestrel/jobs", {("greenhouse", "kestrel", "global")}),
        ("<https://boards.greenhouse.io/embed/job_app?for=Vanta&token=5>", {("greenhouse", "vanta", "global")}),
        ("https://boards.greenhouse.io/embed/job_app?token=5&for=vanta", {("greenhouse", "vanta", "global")}),
        ("https://jobs.ashbyhq.com/ramp/4f1c-uuid", {("ashby", "ramp", "global")}),
        ("(see jobs.lever.co/palantir/abc-123/apply)", {("lever", "palantir", "global")}),
        ("https://jobs.eu.lever.co/n26/xyz", {("lever", "n26", "eu")}),
        ("https://jobs.lever.co/AcmeCo/123", {("lever", "AcmeCo", "global")}),  # Lever slugs keep their case
        ("jobs.lever.co/AcmeCo/1 and jobs.lever.co/acmeco/2", {("lever", "AcmeCo", "global")}),  # first seen wins
        ("jobs.ashbyhq.com/Ramp/1 and jobs.ashbyhq.com/ramp/2", {("ashby", "ramp", "global")}),
        ("Read more at boards.greenhouse.io/acme.", {("greenhouse", "acme", "global")}),
        ("job: jobs.ashbyhq.com/my.co_x-1 and jobs.ashbyhq.com/my.co_x-1/2", {("ashby", "my.co_x-1", "global")}),
    ],
)
def test_discover_finds_board_links(text, expected):
    assert discover(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "https://boards.greenhouse.io/embed/job_app?token=5",  # embed path without for=
        "https://jobs.ashbyhq.com/Acme%20Labs/1",  # encoded space: invalid slug, not truncated to 'acme'
        "https://jobs.ashbyhq.com/-acme",  # must start alphanumeric
        "https://jobs.lever.co/" + "a" * 101,  # too long
        "https://notjobs.lever.co/acme and https://evilboards.greenhouse.io/acme",
        "https://www.greenhouse.io/blog and https://lever.co/careers",
        "https://notgreenhouse.io/embed/job_app?for=acme and https://evil-greenhouse.io/embed/job_app?for=acme",
        "https://jobs.ashbyhq.com/café",
        "",
    ],
)
def test_discover_rejects_invalid_or_foreign_links(text):
    assert discover(text) == set()


async def test_add_discovered_matches_case_insensitively_and_keeps_lever_case(session):
    session.add(AtsBoard(ats="lever", slug="known", origin="dataset"))
    await session.commit()
    found = {("lever", "Known", "global"), ("lever", "AcmeCo", "global"), ("lever", "acmeco", "global")}
    assert await add_discovered(session, found) == 1
    assert {s for a, s in await _boards(session) if a == "lever"} == {"known", "AcmeCo"}


async def test_add_discovered_inserts_only_unknown_boards(session):
    session.add_all(
        [
            AtsBoard(ats="greenhouse", slug="Stripe", origin="dataset"),
            AtsBoard(ats="lever", slug="gone", origin="dataset", active=False),
        ]
    )
    await session.commit()
    found = {
        ("greenhouse", "stripe", "global"),
        ("lever", "gone", "global"),
        ("lever", "n26", "eu"),
        ("ashby", "ramp", "global"),
    }
    assert await add_discovered(session, found) == 2
    assert await add_discovered(session, found) == 0
    b = await _boards(session)
    assert len(b) == 4
    assert (b[("lever", "n26")].origin, b[("lever", "n26")].host, b[("lever", "n26")].active) == (
        "discovered",
        "eu",
        True,
    )
    assert b[("ashby", "ramp")].origin == "discovered"
    assert b[("lever", "gone")].active is False and b[("lever", "gone")].origin == "dataset"


# ─── Stats ──────────────────────────────────────────────────────────────


async def test_board_stats_counts_and_dates(session, fixed_now):
    session.add_all(
        [
            AtsBoard(ats="greenhouse", slug="a", origin="dataset"),
            AtsBoard(ats="greenhouse", slug="b", origin="dataset", active=False),
            AtsBoard(ats="ashby", slug="c", origin="manual"),
            AtsBoard(ats="lever", slug="d", origin="discovered"),
            AtsBoard(ats="lever", slug="e", origin="discovered"),
        ]
    )
    await session.commit()
    changed = fixed_now.now - timedelta(days=10)
    await boards.set_state(
        session, {boards.KEY_CHECKED: fixed_now.now.isoformat(), boards.KEY_CHANGED: changed.isoformat()}, fixed_now.now
    )
    await session.commit()
    stats = await board_stats(session, fixed_now.now, URL)
    assert stats == {
        "active": 4,
        "total": 5,
        "by_origin": {"dataset": 2, "manual": 1, "discovered": 2},
        "dataset_checked_at": fixed_now.now,
        "dataset_changed_at": changed,
        "dataset_stale": False,
    }


async def test_board_stats_stale_rules(session, fixed_now):
    empty = await board_stats(session, fixed_now.now, URL)
    assert empty["by_origin"] == {"dataset": 0, "manual": 0, "discovered": 0} and empty["active"] == 0
    assert empty["dataset_changed_at"] is None and empty["dataset_stale"] is True  # never imported, URL set
    assert (await board_stats(session, fixed_now.now, ""))["dataset_stale"] is False  # disabled
    await boards.set_state(
        session, {boards.KEY_CHANGED: (fixed_now.now - timedelta(days=90)).isoformat()}, fixed_now.now
    )
    await session.commit()
    assert (await board_stats(session, fixed_now.now, URL))["dataset_stale"] is False
    fixed_now.advance(seconds=1)
    assert (await board_stats(session, fixed_now.now, URL))["dataset_stale"] is True
    assert (await board_stats(session, fixed_now.now, ""))["dataset_stale"] is True
