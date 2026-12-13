"""Async database engine, session scope (transactions) and seeding."""
from contextlib import asynccontextmanager

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import config
from models import Admin, Base

engine = create_async_engine(config.DATABASE_URL, pool_pre_ping=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)

if config.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_fk(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


@asynccontextmanager
async def session_scope():
    """One transaction: commit on success, rollback on error."""
    async with SessionFactory() as s:
        try:
            yield s
            await s.commit()
        except Exception:
            await s.rollback()
            raise


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def seed_admins() -> None:
    async with session_scope() as s:
        for uid in config.ADMIN_IDS:
            if not await s.scalar(select(Admin.id).where(Admin.user_id == uid)):
                s.add(Admin(user_id=uid))
