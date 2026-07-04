"""Async SQLAlchemy engine + session factory, with SQLite foreign-key enforcement.

SQLite ignores foreign keys (and thus `ON DELETE CASCADE`) unless
`PRAGMA foreign_keys=ON` is executed on EVERY new connection. The async engine
doesn't expose connect events directly, so the listener is attached to the
`.sync_engine` facade instead (Gotcha G1). Without this, cascade deletes defined
in `db/models.py` are silent no-ops at the database level.
"""

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import settings

engine = create_async_engine(settings.DATABASE_URL)


@event.listens_for(engine.sync_engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
