from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from keyboards.kb import main_menu
from services.sessions import drop_pending
from utils.ui import esc, head, show

router = Router()
fallback = Router()


def _home_text(user, perms: set) -> str:
    role = "👑 Admin" if "admin" in perms else "👤 Member"
    return (head("🤖", "Task Automation Bot") +
            f"👋 Welcome back, <b>{esc(user.first_name)}</b>\n"
            f"🔑 Role: <b>{role}</b>\n\n"
            "📌 Pick an option below to continue 👇")


async def _home(ev, state: FSMContext, perms: set):
    await state.clear()
    await drop_pending(ev.from_user.id)
    await show(ev, _home_text(ev.from_user, perms), main_menu(perms))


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
