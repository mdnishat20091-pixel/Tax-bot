"""Access control. Only authorized users (admins / enabled members) can use the bot."""
from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

import config
from database import session_scope
from models import Admin, Member, WalletUser, utcnow
from utils import scope

ALL_PERMS = {"admin", "upload", "sessions", "task", "history", "target", "settings"}


class AuthMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)
        perms: set = set()
        async with session_scope() as s:
            is_admin = user.id in config.ADMIN_IDS or bool(
                await s.scalar(select(Admin.id).where(Admin.user_id == user.id)))
            if is_admin:
                perms = set(ALL_PERMS)
            else:
                m = await s.scalar(select(Member).where(Member.user_id == user.id))
                if m and m.is_enabled:
                    perms = ALL_PERMS - {"admin"}  # every enabled member gets every feature except Allow Member
                    m.last_active_at = utcnow()
                    m.activity_count = (m.activity_count or 0) + 1
                else:
                    # everyone else: wallet only, plus every feature while a plan is active
                    perms = {"wallet"}
                    wu = await s.scalar(select(WalletUser).where(WalletUser.user_id == user.id))
                    if wu and wu.plan_expires_at and wu.plan_expires_at > utcnow():
                        perms |= ALL_PERMS - {"admin"}
        if not perms:
            text = f"⛔ <b>Access denied</b>\nYou are not authorized to use this bot.\nYour ID: <code>{user.id}</code>"
            if isinstance(event, CallbackQuery):
                await event.answer("⛔ Access denied", show_alert=True)
            elif isinstance(event, Message):
                await event.answer(text)
            return None
        scope.set_scope(user.id, "admin" in perms)
        data["perms"] = perms
        return await handler(event, data)


class RequirePerm(BaseMiddleware):
    """Router-level permission gate."""

    def __init__(self, perm: str):
        self.perm = perm

    async def __call__(self, handler, event, data):
        if self.perm in data.get("perms", set()):
            return await handler(event, data)
        text = "⛔ You don't have permission for this."
        if config.REPLY_UI:  # the keyboard may be out of date (e.g. a plan ended): send the current menu
            from keyboards.kb import main_menu
            target = event.message if isinstance(event, CallbackQuery) else event
            if target is not None:
                await target.answer(text, reply_markup=main_menu(data.get("perms", set())))
            if isinstance(event, CallbackQuery):
                await event.answer()
        elif isinstance(event, CallbackQuery):
            await event.answer(text, show_alert=True)
        elif isinstance(event, Message):
            await event.answer(text)
        return None
