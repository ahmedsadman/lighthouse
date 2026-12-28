import os

from alembic import context
from sqlalchemy import create_engine

import lighthouse.models  # noqa: F401
from lighthouse.db import Base

target_metadata = Base.metadata


def _url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        from lighthouse.config import Settings

        url = Settings(_env_file=".env").database_url if os.path.exists(".env") else "sqlite+aiosqlite:///data/lighthouse.db"
    return url.replace("+aiosqlite", "")  # migrations run with the sync driver


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _url()
    if url.startswith("sqlite:///") and ":memory:" not in url:
        os.makedirs(os.path.dirname(os.path.abspath(url[len("sqlite:///"):])), exist_ok=True)
    engine = create_engine(url)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
