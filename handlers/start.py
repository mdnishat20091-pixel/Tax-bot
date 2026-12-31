from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from sqlalchemy import func, select

from database import session_scope
from keyboards.kb import main_menu
from models import Deposit, TaskSession, WalletUser
from services import wallet as wsvc
from services.sessions import drop_pending
from utils.money import money
from utils.ui import esc, head, show

router = Router()
fallback = Router()


def _home_text(user, perms: set, status: str = "") -> str:
    if "admin" in perms:
        role = "👑 Admin"
    elif "wallet" in perms:
        role = "💎 Plan user" if "task" in perms else "👤 User"
    else:
        role = "👤 Member"
    tip = "💡 Deposit and buy a plan to unlock the bot.\n\n" if "wallet" in perms and "task" not in perms else ""
    return (head("🤖", "Task Automation Bot") +
            f"👋 Welcome back, <b>{esc(user.first_name)}</b>\n"
            f"🔑 Role: <b>{role}</b>\n\n" + status + tip +
            "📌 Pick an option below to continue 👇")


async def _status(uid: int, perms: set) -> str:
    """A short live summary shown on Home."""
    lines = []
    async with session_scope() as s:
        if "admin" in perms:
            run = await s.scalar(select(func.count()).select_from(TaskSession).where(TaskSession.status == "running"))
            pend = await s.scalar(select(func.count()).select_from(Deposit).where(Deposit.status == "pending"))
            lines.append(f"📟 Running tasks: <b>{run}</b>   🕓 Pending deposits: <b>{pend}</b>")
        else:
            if "wallet" in perms:
                wu = await s.scalar(select(WalletUser).where(WalletUser.user_id == uid))
                lines.append(f"💵 Balance: <b>{money(wu.balance if wu else 0)}</b>")
                lines.append(wsvc.plan_line(wu))
            if "task" in perms:
                run = await s.scalar(select(func.count()).select_from(TaskSession).where(
                    TaskSession.created_by == uid, TaskSession.status == "running"))
                lines.append(f"📟 Your running tasks: <b>{run}</b>")
    return ("\n".join(lines) + "\n\n") if lines else ""


async def _home(ev, state: FSMContext, perms: set):
    await state.clear()
    await drop_pending(ev.from_user.id)
    status = await _status(ev.from_user.id, perms)
    await show(ev, _home_text(ev.from_user, perms, status), main_menu(perms))


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_menu(m: Message, state: FSMContext, perms: set):
    await _home(m, state, perms)


@router.message(Command("cancel"))
async def cmd_cancel(m: Message, state: FSMContext, perms: set):
    await _home(m, state, perms)


@router.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext, perms: set):
    await _home(cb, state, perms)


@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


@fallback.message(StateFilter(None))
async def any_message(m: Message, perms: set):
    await m.answer("👇 Please use the menu.", reply_markup=main_menu(perms))
