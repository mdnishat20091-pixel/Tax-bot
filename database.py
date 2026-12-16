"""Async database engine, session scope (transactions) and seeding."""
from contextlib import asynccontextmanager

from sqlalchemy import event, inspect, select, text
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


def _add_missing_columns(conn) -> None:
    """create_all never alters existing tables, so newer columns/indexes are added here."""
    insp = inspect(conn)

    def cols(table):
        return {c["name"] for c in insp.get_columns(table)}

    if "api_enc" not in cols("telegram_sessions"):
        conn.execute(text("ALTER TABLE telegram_sessions ADD COLUMN api_enc TEXT"))
    if "owner_id" not in cols("target_bots"):
        conn.execute(text("ALTER TABLE target_bots ADD COLUMN owner_id BIGINT"))
    if "owner_id" not in cols("task_history"):
        conn.execute(text("ALTER TABLE task_history ADD COLUMN owner_id BIGINT"))
    for table, col, ddl in (
            ("task_configurations", "kind", "VARCHAR(10) NOT NULL DEFAULT 'task'"),
            ("task_configurations", "col_c", "VARCHAR(3) NOT NULL DEFAULT 'C'"),
            ("task_sessions", "kind", "VARCHAR(10) NOT NULL DEFAULT 'task'"),
            ("task_history", "kind", "VARCHAR(10) NOT NULL DEFAULT 'task'"),
            ("task_results", "value_c", "TEXT NOT NULL DEFAULT ''"),
            ("excel_rows", "value_c", "TEXT NOT NULL DEFAULT ''")):
        if col not in cols(table):
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))
    conn.execute(text(
        "UPDATE task_history SET owner_id = (SELECT created_by FROM task_sessions "
        "WHERE task_sessions.id = task_history.task_id) WHERE owner_id IS NULL"))
    # a target bot username must be unique per owner, not across all users
    if conn.dialect.name == "postgresql":
        conn.execute(text("ALTER TABLE target_bots DROP CONSTRAINT IF EXISTS target_bots_username_key"))
    conn.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_target_bot_owner_username ON target_bots (owner_id, username)"))


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)


async def seed_admins() -> None:
    async with session_scope() as s:
        for uid in config.ADMIN_IDS:
            if not await s.scalar(select(Admin.id).where(Admin.user_id == uid)):
                s.add(Admin(user_id=uid))
