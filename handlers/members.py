from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from database import session_scope
from keyboards.kb import btn, confirm, grid, kb, nav
from middleware.auth import RequirePerm
from models import Member
from utils.log import audit
from utils.ui import dt, esc, head, show

router = Router()
router.message.middleware(RequirePerm("admin"))
router.callback_query.middleware(RequirePerm("admin"))

PERMS = {"upload": "📤 Excel", "sessions": "📱 Sessions", "task": "▶️ Tasks", "history": "📜 History"}


class AddM(StatesGroup):
    uid = State()


@router.callback_query(F.data == "mem")
async def mem_list(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        members = (await s.scalars(select(Member).order_by(Member.id))).all()
    text = head("👥", "Allow Member", f"{len(members)} member(s)")
    text += "Only authorized members can use this bot." if members else "No members yet. Add the first one 👇"
    buttons = [btn(f"{'🟢' if m.is_enabled else '🔴'} {m.name or 'Member'} · {m.user_id}", f"mem:v:{m.id}") for m in members]
    await show(cb, text, kb([btn("➕ Add Member", "mem:add")], *grid(buttons), nav()))


@router.callback_query(F.data == "mem:add")
async def mem_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(AddM.uid)
    await show(cb, head("➕", "Add Member") +
               "Send the member's <b>Telegram User ID</b> (numbers only).\n\n"
               "💡 A person who is not yet allowed sees their own ID when they open this bot.",
               kb([btn("✖️ Cancel", "mem")]))


@router.message(StateFilter(AddM.uid))
async def mem_add_got(m: Message, state: FSMContext, bot: Bot):
    raw = (m.text or "").strip()
    if not raw.isdigit():
        await m.answer("⚠️ Please send numbers only (the Telegram User ID).")
        return
    uid = int(raw)
    async with session_scope() as s:
        if await s.scalar(select(Member.id).where(Member.user_id == uid)):
            await m.answer("⚠️ This member already exists.", reply_markup=kb(nav("mem")))
            await state.clear()
            return
        name = ""
        try:
            chat = await bot.get_chat(uid)
            name = chat.full_name or chat.username or ""
        except Exception:
            pass
        mem = Member(user_id=uid, name=name, added_by=m.from_user.id)
        s.add(mem)
        await s.flush()
        mid = mem.id
    audit(m.from_user.id, "member_add", f"user_id={uid}")
    await state.clear()
    await m.answer(f"✅ Member <code>{uid}</code> added.", reply_markup=kb([btn("👤 Open Member", f"mem:v:{mid}")], nav("mem")))


async def _detail(cb: CallbackQuery, mid: int):
    async with session_scope() as s:
        m = await s.get(Member, mid)
    if not m:
        await show(cb, "⚠️ Member not found.", kb(nav("mem")))
        return
    have = set(m.permissions.split(","))
    perm_text = "\n".join(f"  {'✅' if k in have else '▫️'} {v}" for k, v in PERMS.items())
    text = (head("👤", m.name or "Member") +
            f"🆔 ID: <code>{m.user_id}</code>\n"
            f"📶 Status: <b>{'🟢 Enabled' if m.is_enabled else '🔴 Disabled'}</b>\n"
            f"📅 Added: {dt(m.created_at)}\n\n"
            f"🔐 <b>Permissions</b>\n{perm_text}\n\n"
            f"📈 <b>Activity</b>\n  Actions: {m.activity_count}\n  Last active: {dt(m.last_active_at)}")
    perm_btns = [btn(f"{'✅' if k in have else '▫️'} {v}", f"mem:p:{m.id}:{k}") for k, v in PERMS.items()]
    await show(cb, text, kb(
        [btn("🔴 Disable" if m.is_enabled else "🟢 Enable", f"mem:t:{m.id}")],
        *grid(perm_btns, 2),
        [btn("🗑 Remove Member", f"mem:d:{m.id}")],
        nav("mem")))


@router.callback_query(F.data.startswith("mem:v:"))
async def mem_view(cb: CallbackQuery):
    await _detail(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("mem:t:"))
async def mem_toggle(cb: CallbackQuery):
    mid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        m = await s.get(Member, mid)
        if m:
            m.is_enabled = not m.is_enabled
            audit(cb.from_user.id, "member_toggle", f"user_id={m.user_id} enabled={m.is_enabled}")
    await _detail(cb, mid)


@router.callback_query(F.data.startswith("mem:p:"))
async def mem_perm(cb: CallbackQuery):
    _, _, mid, perm = cb.data.split(":")
    async with session_scope() as s:
        m = await s.get(Member, int(mid))
        if m and perm in PERMS:
            have = {p for p in m.permissions.split(",") if p}
            have.symmetric_difference_update({perm})
            m.permissions = ",".join(sorted(have))
            audit(cb.from_user.id, "member_perm", f"user_id={m.user_id} perms={m.permissions}")
    await _detail(cb, int(mid))


@router.callback_query(F.data.startswith("mem:d:"))
async def mem_del_ask(cb: CallbackQuery):
    mid = cb.data.split(":")[2]
    await show(cb, head("🗑", "Remove Member") + "Remove this member? They will lose access immediately.",
               confirm(f"mem:dc:{mid}", f"mem:v:{mid}", "🗑 Yes, remove"))


@router.callback_query(F.data.startswith("mem:dc:"))
async def mem_del(cb: CallbackQuery):
    mid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        m = await s.get(Member, mid)
        if m:
            audit(cb.from_user.id, "member_remove", f"user_id={m.user_id}")
            await s.delete(m)
    await show(cb, "✅ Member removed.", kb([btn("👥 Member List", "mem")], nav()))
