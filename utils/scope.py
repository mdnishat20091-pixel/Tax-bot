"""Per-request data scope: members only see their own data, admins see everything.

AuthMiddleware calls set_scope() for every update. Because handlers run in the same
asyncio context, any query can use visible(<owner column>) without extra arguments.
"""
from contextvars import ContextVar

from sqlalchemy import true

_cur: ContextVar[tuple[int, bool]] = ContextVar("data_scope", default=(0, False))


def set_scope(uid: int, admin: bool) -> None:
    _cur.set((uid, admin))


def uid() -> int:
    return _cur.get()[0]


def is_admin() -> bool:
    return _cur.get()[1]


def visible(col):
    """SQL condition: everything for admins, only own rows for members."""
    return true() if is_admin() else (col == uid())


def can(owner) -> bool:
    """May the current user open/change a row owned by `owner`?"""
    return is_admin() or (owner is not None and owner == uid())
