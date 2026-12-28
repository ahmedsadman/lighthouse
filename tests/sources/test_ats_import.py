import pytest
import respx
from sqlalchemy import select

from lighthouse import cli
from lighthouse.db import make_session_factory
from lighthouse.models import AtsBoard
from lighthouse.sources.ats_import import import_ats


async def _boards(session):
    return {(b.ats, b.slug): b for b in (await session.execute(select(AtsBoard))).scalars()}


async def test_import_upserts_dataset_rows(session):
    rows = [
        {"ats": "greenhouse", "slug": "stripe"},
        {"ats": "Ashby", "slug": " openai "},
        {"ats": "lever", "slug": "palantir", "host": "eu"},
        {"ats": "workable", "slug": "skipped"},
        {"ats": "greenhouse", "slug": ""},
        {"ats": "greenhouse", "slug": "stripe"},
    ]
    assert await import_ats(session, rows) == 3
    assert await import_ats(session, rows) == 0  # idempotent
    boards = await _boards(session)
    assert set(boards) == {("greenhouse", "stripe"), ("ashby", "openai"), ("lever", "palantir")}
    assert all(b.origin == "dataset" for b in boards.values())
    assert boards[("lever", "palantir")].host == "eu"


async def test_import_preserves_manual_rows(session):
    session.add(AtsBoard(ats="greenhouse", slug="stripe", origin="manual", host="eu", active=False))
    await session.commit()
    assert await import_ats(session, [{"ats": "greenhouse", "slug": "stripe"}]) == 0
    b = (await _boards(session))[("greenhouse", "stripe")]
    assert (b.origin, b.host, b.active) == ("manual", "eu", False)


async def test_cli_import_ats_reads_boards_csv(engine, tmp_path):
    csv_path = tmp_path / "boards.csv"
    csv_path.write_text(
        "ats,slug,company_name,open_jobs,board_url,api_url\n"
        "greenhouse,stripe,Stripe,512,u,a\nworkable,acme,Acme,3,u,a\nlever,palantir,,9,u,a\n"
    )
    await cli.run(["import-ats", str(csv_path)], engine)
    async with make_session_factory(engine)() as s:
        assert set(await _boards(s)) == {("greenhouse", "stripe"), ("lever", "palantir")}


async def test_cli_import_ats_forces_a_refresh_and_records_state(engine, tmp_path, fixed_now):
    from lighthouse.models import AppState

    csv_path = tmp_path / "boards.csv"
    csv_path.write_text("ats,slug\ngreenhouse,stripe\n")
    async with make_session_factory(engine)() as s:
        s.add(AtsBoard(ats="ashby", slug="mine", origin="discovered"))
        await s.commit()
    await cli.run(["import-ats", str(csv_path)], engine)
    async with make_session_factory(engine)() as s:
        state = {a.key: a.value for a in (await s.execute(select(AppState))).scalars()}
        boards = await _boards(s)
    assert state["ats_dataset_checked_at"] == state["ats_dataset_changed_at"] == fixed_now.now.isoformat()
    assert len(state["ats_dataset_hash"]) == 64
    assert boards[("ashby", "mine")].origin == "discovered" and ("greenhouse", "stripe") in boards


async def test_cli_import_ats_rejects_a_file_that_is_not_a_boards_csv(engine, tmp_path):
    bad = tmp_path / "boards.csv"
    bad.write_text("name,url\nacme,https://acme.example\n")
    with pytest.raises(SystemExit) as exc:
        await cli.run(["import-ats", str(bad)], engine)
    assert "ats and slug" in str(exc.value)


async def test_cli_add_board_is_manual_and_promotes_dataset_rows(engine):
    async with make_session_factory(engine)() as s:
        await import_ats(s, [{"ats": "ashby", "slug": "acme"}])
    await cli.run(["add-board", "ashby", "acme"], engine)
    await cli.run(["add-board", "lever", "beta"], engine)
    async with make_session_factory(engine)() as s:
        boards = await _boards(s)
    assert boards[("ashby", "acme")].origin == "manual"
    assert boards[("lever", "beta")].origin == "manual"


async def test_cli_add_board_blank_slug_exits_cleanly(engine):
    with pytest.raises(SystemExit) as exc:
        await cli.run(["add-board", "ashby", "   "], engine)
    assert "slug" in str(exc.value)


async def test_cli_import_ats_unreadable_source_exits_cleanly(engine, tmp_path):
    with pytest.raises(SystemExit) as exc:
        await cli.run(["import-ats", str(tmp_path / "missing.csv")], engine)
    assert "Could not read" in str(exc.value)
    with respx.mock() as mock:
        mock.get("https://example.com/boards.csv").respond(404)
        with pytest.raises(SystemExit) as exc:
            await cli.run(["import-ats", "https://example.com/boards.csv"], engine)
    assert "Could not read" in str(exc.value)
