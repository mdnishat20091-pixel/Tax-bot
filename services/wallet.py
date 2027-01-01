"""Wallet, manual deposits and plans (an admin approves each deposit)."""
import asyncio
import logging
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

import config
from database import session_scope
from keyboards.kb import btn, kb, main_menu
from models import Admin, Plan, TaskSession, WalletTx, WalletUser, utcnow
from services.runner import manager
from utils import replyui
from utils.money import money
from utils.ui import dt, esc

log = logging.getLogger(__name__)
ZERO = Decimal("0")


async def admin_ids() -> set[int]:
    async with session_scope() as s:
        ids = set((await s.scalars(select(Admin.user_id))).all())
    return ids | set(config.ADMIN_IDS)


async def get_or_create(s, user_id: int, username: str = "", full_name: str = "", lock: bool = False) -> WalletUser:
    q = select(WalletUser).where(WalletUser.user_id == user_id)
    if lock:
        q = q.with_for_update()
    wu = await s.scalar(q)
    if not wu:
        wu = WalletUser(user_id=user_id, username=(username or "").lower(), full_name=full_name or "", balance=ZERO)
        s.add(wu)
        await s.flush()
    else:
        if username:
            wu.username = username.lower()
        if full_name:
            wu.full_name = full_name
    return wu


def is_active(wu) -> bool:
    return bool(wu and wu.plan_expires_at and wu.plan_expires_at > utcnow())


def left_text(wu) -> str:
    if not is_active(wu):
        return "expired"
    d = wu.plan_expires_at - utcnow()
    days, hours = d.days, d.seconds // 3600
    return f"{days}d {hours}h left" if days else f"{hours}h left"


def plan_line(wu) -> str:
    if is_active(wu):
        return f"💎 <b>{esc(wu.plan_name)}</b> · until {dt(wu.plan_expires_at)} UTC ({left_text(wu)})"
    if wu and wu.plan_expires_at:
        return f"⌛ Plan expired on {dt(wu.plan_expires_at)} UTC"
    return "🚫 No active plan"


async def credit(s, wu: WalletUser, amount: Decimal, kind: str, note: str = "") -> None:
    """Add (or, if negative, take) money and write the ledger line."""
    wu.balance = (wu.balance or ZERO) + amount
    s.add(WalletTx(user_id=wu.user_id, kind=kind, amount=amount, balance_after=wu.balance, note=note[:200]))


def extend(wu: WalletUser, days: int, name: str) -> None:
    base = wu.plan_expires_at if is_active(wu) else utcnow()
    wu.plan_expires_at = base + timedelta(days=days)
    wu.plan_name = name
    wu.notified_expiring = False
    wu.notified_expired = False


async def buy_plan(user_id: int, plan_id: int) -> tuple[bool, str]:
    """Pay for a plan from the wallet balance (extends the plan if one is active)."""
    async with session_scope() as s:
        plan = await s.get(Plan, plan_id)
        if not plan or not plan.is_active:
            return False, "⚠️ This plan is no longer available."
        wu = await get_or_create(s, user_id, lock=True)
        if (wu.balance or ZERO) < plan.price:
            return False, (f"⚠️ Not enough balance. The plan costs {money(plan.price)}, "
                           f"you have {money(wu.balance)}.")
        await credit(s, wu, -plan.price, "plan", f"{plan.name} · {plan.days} days")
        extend(wu, plan.days, plan.name)
        return True, (f"✅ <b>{esc(plan.name)}</b> is active until <b>{dt(wu.plan_expires_at)} UTC</b>.\n"
                      f"💰 Balance: <b>{money(wu.balance)}</b>")


async def grant_plan(user_id: int, plan_id: int, by: int) -> tuple[bool, str]:
    """Admin gives a plan for free."""
    async with session_scope() as s:
        plan = await s.get(Plan, plan_id)
        if not plan:
            return False, "⚠️ Plan not found."
        wu = await get_or_create(s, user_id, lock=True)
        s.add(WalletTx(user_id=user_id, kind="grant", amount=ZERO, balance_after=wu.balance or ZERO,
                       note=f"{plan.name} · {plan.days} days (by admin {by})"[:200]))
        extend(wu, plan.days, plan.name)
        return True, f"{plan.name} · {plan.days} days → until {dt(wu.plan_expires_at)} UTC"


async def revoke_plan(user_id: int) -> None:
    async with session_scope() as s:
        wu = await get_or_create(s, user_id, lock=True)
        wu.plan_expires_at = utcnow()
        wu.notified_expired = False  # the watcher tells the user and pauses their tasks


async def pause_user_tasks(user_id: int) -> None:
    async with session_scope() as s:
        tids = (await s.scalars(select(TaskSession.id).where(
            TaskSession.created_by == user_id, TaskSession.status == "running"))).all()
    for tid in tids:
        try:
            await manager.pause(tid)
        except Exception:
            log.exception("could not pause task %s", tid)


async def _notify(bot, uid: int, text: str, expired: bool = False) -> None:
    try:
        if expired:  # the plan ended: put the wallet-only menu under the chat
            await bot.send_message(uid, text, reply_markup=main_menu({"wallet"}))
        else:
            with replyui.keep_inline():
                await bot.send_message(uid, text, reply_markup=kb([btn("💰 Wallet & Plans", "wl")]))
    except Exception:
        pass  # the user blocked the bot or never opened it


async def _tick(bot) -> None:
    now = utcnow()
    soon, gone = [], []
    async with session_scope() as s:
        rows = (await s.scalars(select(WalletUser).where(
            WalletUser.plan_expires_at.is_not(None), WalletUser.plan_expires_at > now,
            WalletUser.plan_expires_at <= now + timedelta(hours=24),
            WalletUser.notified_expiring.is_(False)))).all()
        for w in rows:
            w.notified_expiring = True
            soon.append((w.user_id, w.plan_name, w.plan_expires_at))
        rows = (await s.scalars(select(WalletUser).where(
            WalletUser.plan_expires_at.is_not(None), WalletUser.plan_expires_at <= now,
            WalletUser.notified_expired.is_(False)))).all()
        for w in rows:
            w.notified_expired = True
            gone.append((w.user_id, w.plan_name))
    for uid, name, exp in soon:
        await _notify(bot, uid, f"⏰ Your plan <b>{esc(name)}</b> expires on <b>{dt(exp)} UTC</b> (in less than 24 hours). "
                                "Renew it from Wallet & Plans.")
    for uid, name in gone:
        await pause_user_tasks(uid)
        await _notify(bot, uid, f"⌛ Your plan <b>{esc(name)}</b> has expired. Running tasks were paused. "
                                "Buy a plan to continue.", expired=True)


async def plan_watcher(bot) -> None:
    """Every minute: warn users 24h before expiry, and on expiry pause their tasks."""
    while True:
        try:
            await _tick(bot)
        except Exception:
            log.exception("plan watcher failed")
        await asyncio.sleep(60)
