import argparse
import asyncio
import getpass
import sys
from pathlib import Path

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine

from lighthouse import clock
from lighthouse.api.schemas import MIN_PASSWORD_LENGTH
from lighthouse.auth.passwords import hash_password
from lighthouse.db import make_engine, make_session_factory
from lighthouse.models import Session, User
from lighthouse.pipeline.boards import apply_dataset
from lighthouse.sources.ats_import import SUPPORTED_ATS, add_manual_board
from lighthouse.sources.http import make_client


def _password(args) -> str:
    password = args.password
    if password is None:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            sys.exit("Passwords do not match")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    return password


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lighthouse.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_ in (
        ("create-admin", "create an approved admin user"),
        ("reset-password", "reset a user's password"),
    ):
        p = sub.add_parser(name, help=help_)
        p.add_argument("email")
        p.add_argument("--password", help="non-interactive; omit to be prompted")
    p = sub.add_parser("import-ats", help="import the ATS company list (boards.csv) from a file path or URL")
    p.add_argument("source", metavar="PATH_OR_URL")
    p = sub.add_parser("add-board", help="add an ATS board manually")
    p.add_argument("ats", choices=SUPPORTED_ATS)
    p.add_argument("slug")
    return parser


async def _read_dataset(source: str) -> bytes:
    if source.startswith(("http://", "https://")):
        async with make_client() as client:
            resp = await client.get(source)
            resp.raise_for_status()
            return resp.content
    return Path(source).read_bytes()


async def _board_command(args, engine: AsyncEngine) -> None:
    async with make_session_factory(engine)() as db:
        if args.command == "import-ats":
            try:
                data = await _read_dataset(args.source)
            except (httpx.HTTPError, OSError) as exc:
                sys.exit(f"Could not read {args.source}: {exc}")
            try:  # the same merge the worker runs automatically; also records the check for it
                result = await apply_dataset(db, data, clock.utcnow())
            except ValueError as exc:
                sys.exit(f"import-ats: {args.source}: {exc}")
            print(f"import-ats: {result.added} new boards ({result.rows} rows read)")
        else:
            try:
                await add_manual_board(db, args.ats, args.slug)
            except ValueError as exc:
                sys.exit(f"add-board: {exc}")
            print(f"add-board: {args.ats}/{args.slug} done")


async def run(argv: list[str], engine: AsyncEngine) -> None:
    args = _parser().parse_args(argv)
    if args.command in ("import-ats", "add-board"):
        return await _board_command(args, engine)
    email = args.email.strip().lower()
    password = _password(args)
    async with make_session_factory(engine)() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if args.command == "create-admin":
            if user is not None:
                sys.exit(f"User {email} already exists")
            db.add(
                User(
                    email=email,
                    password_hash=hash_password(password),
                    is_admin=True,
                    status="approved",
                    approved_at=clock.utcnow(),
                )
            )
        else:
            if user is None:
                sys.exit(f"No such user: {email}")
            user.password_hash = hash_password(password)
            await db.execute(delete(Session).where(Session.user_id == user.id))  # force re-login
        await db.commit()
    print(f"{args.command}: {email} done")


def main() -> None:
    from lighthouse.config import get_settings

    async def _go() -> None:
        engine = make_engine(get_settings().database_url)
        try:
            await run(sys.argv[1:], engine)
        finally:
            await engine.dispose()

    asyncio.run(_go())


if __name__ == "__main__":
    main()
