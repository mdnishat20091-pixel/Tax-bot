"""Step-by-step "How to use" guide, available to everyone from Home or /help."""
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from keyboards.kb import btn, kb, nav
from utils.guide_pages import build_pages
from utils.ui import head, show

router = Router()


def _page(n: int, perms: set):
    pages = build_pages(perms)
    n = max(0, min(n, len(pages) - 1))
    title, body = pages[n]
    row = []
    if n > 0:
        row.append(btn("⬅️ Prev", f"gd:{n - 1}"))
    row.append(btn(f"{n + 1}/{len(pages)}", "noop"))
    if n < len(pages) - 1:
        row.append(btn("Next ➡️", f"gd:{n + 1}"))
    return head("❓", "How to use", f"Step {n + 1}/{len(pages)} · {title}") + body, kb(row, nav())


@router.callback_query(F.data.startswith("gd:"))
async def gd_page(cb: CallbackQuery, state: FSMContext, perms: set):
    await state.clear()
    await show(cb, *_page(int(cb.data.split(":")[1]), perms))


@router.message(Command("help"))
async def cmd_help(m: Message, state: FSMContext, perms: set):
    await state.clear()
    await show(m, *_page(0, perms))
