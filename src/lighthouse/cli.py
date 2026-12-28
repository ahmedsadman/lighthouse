import argparse
import asyncio
import getpass
import sys

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine

from lighthouse import clock
from lighthouse.api.schemas import MIN_PASSWORD_LENGTH
from lighthouse.auth.passwords import hash_password
from lighthouse.db import make_engine, make_session_factory
from lighthouse.models import Session, User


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
    for name, help_ in (("create-admin", "create an approved admin user"), ("reset-password", "reset a user's password")):
        p = sub.add_parser(name, help=help_)
        p.add_argument("email")
        p.add_argument("--password", help="non-interactive; omit to be prompted")
    return parser


async def run(argv: list[str], engine: AsyncEngine) -> None:
    args = _parser().parse_args(argv)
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
