"""Async test fixtures.

Uses a temp-file SQLite DB (not `:memory:`) because `:memory:` databases are
fragile across separate async connections — a temp file matches the production
connection pattern and lets the FK pragma path (Gotcha G1) be exercised exactly
as in `db/session.py`.
"""

import os
import tempfile

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot.db.models import Base


@pytest_asyncio.fixture
async def engine():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db_url = f"sqlite+aiosqlite:///{path}"

    test_engine = create_async_engine(db_url)

    @event.listens_for(test_engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield test_engine

    await test_engine.dispose()
    os.remove(path)


@pytest_asyncio.fixture
async def session(engine):
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as s:
        yield s
