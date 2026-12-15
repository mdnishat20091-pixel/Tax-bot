import asyncio
import re

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select, update
from telethon import errors as tle

from database import session_scope
from keyboards.kb import btn, confirm, grid, kb, nav
from middleware.auth import RequirePerm
from models import TaskSession, TelegramSession, utcnow
from services.sessions import PENDING, check_status, drop_pending, encode_api, new_client
from utils.crypto import encrypt
from utils import scope
from utils.log import audit
from utils.ui import dt, esc, head, mask_phone, show

router = Router()
router.message.middleware(RequirePerm("sessions"))
router.callback_query.middleware(RequirePerm("sessions"))

ST = {"connected": "🟢 Connected", "disconnected": "⚪ Disconnected", "expired": "🔴 Expired"}


class AddS(StatesGroup):
    api_id = State()
    api_hash = State()
    phone = State()
    code = State()
    password = State()


def _menu_kb():
    return kb(
        [btn("➕ Add Session", "ses:add"), btn("📋 Session List", "ses:list")],
        [btn("✅ Select Session", "ses:sel"), btn("📡 Session Status", "ses:st")],
        [btn("🔌 Disconnect Session", "ses:dis"), btn("🗑 Delete Session", "ses:del")],
        nav())


async def _all():
    async with session_scope() as s:
        return (await s.scalars(select(TelegramSession).where(scope.visible(TelegramSession.created_by))
                                .order_by(TelegramSession.id))).all()


def _line(i, r):
    star = " ⭐" if r.is_active else ""
    return f"{i}. {ST.get(r.status, r.status)} — <b>{esc(r.label)}</b> · {mask_phone(r.phone)}{star}"


@router.callback_query(F.data == "ses")
async def ses_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await drop_pending(cb.from_user.id)
    n = len(await _all())
    await show(cb, head("📱", "Telegram Sessions", f"{n} account(s) saved") +
               "Each account is stored separately and encrypted.", _menu_kb())


@router.callback_query(F.data == "ses:list")
async def ses_list(cb: CallbackQuery):
    rows = await _all()
    text = head("📋", "Session List")
    text += "\n".join(_line(i, r) for i, r in enumerate(rows, 1)) if rows else "No sessions yet."
    await show(cb, text, kb([btn("➕ Add Session", "ses:add")], nav("ses")))


async def _picker(cb, title, emoji, prefix, back="ses", only=None):
    rows = [r for r in await _all() if not only or r.status in only]
    if not rows:
        await show(cb, head(emoji, title) + "No sessions available.", kb(nav(back)))
        return
    buttons = [btn(f"{ST.get(r.status, '').split()[0]} {r.label} · {mask_phone(r.phone)}", f"{prefix}:{r.id}") for r in rows]
    await show(cb, head(emoji, title) + "Choose an account 👇", kb(*grid(buttons), nav(back)))


# ---------- select ----------
@router.callback_query(F.data == "ses:sel")
async def ses_sel(cb: CallbackQuery):
    await _picker(cb, "Select Session", "✅", "ses:pick")


@router.callback_query(F.data.startswith("ses:pick:"))
async def ses_pick(cb: CallbackQuery):
    sid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        r = await s.get(TelegramSession, sid)
        if not r or not scope.can(r.created_by):
            await cb.answer("⚠️ Session not found.", show_alert=True)
            return
        await s.execute(update(TelegramSession).where(TelegramSession.created_by == r.created_by).values(is_active=False))
        r.is_active = True
    await show(cb, head("✅", "Session Selected") + "This is now your <b>active session</b> ⭐", kb([btn("📋 Session List", "ses:list")], nav("ses")))


# ---------- status ----------
@router.callback_query(F.data == "ses:st")
async def ses_status(cb: CallbackQuery):
    await cb.answer("Checking sessions…")
    rows = await _all()

    async def one(r):
        if r.status == "disconnected":
            return r.status
        res = await check_status(r.session_enc, r.api_enc)
        return r.status if res == "unreachable" else res

    results = await asyncio.gather(*(one(r) for r in rows))
    async with session_scope() as s:
        for r, st in zip(rows, results):
            row = await s.get(TelegramSession, r.id)
            row.status, row.last_checked = st, utcnow()
            r.status = st
    text = head("📡", "Session Status")
    text += "\n".join(_line(i, r) for i, r in enumerate(rows, 1)) if rows else "No sessions yet."
    if any(r.status == "expired" for r in rows):
        text += "\n\n⚠️ Expired sessions must be added again with the same phone number."
    await show(cb, text, kb([btn("🔄 Re-check", "ses:st")], nav("ses")))


# ---------- disconnect / reconnect ----------
@router.callback_query(F.data == "ses:dis")
async def ses_dis(cb: CallbackQuery):
    await _picker(cb, "Disconnect / Reconnect", "🔌", "ses:dx")


@router.callback_query(F.data.startswith("ses:dx:"))
async def ses_dx(cb: CallbackQuery):
    sid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        r = await s.get(TelegramSession, sid)
        if not r or not scope.can(r.created_by):
            await cb.answer("⚠️ Session not found.", show_alert=True)
            return
        busy = await s.scalar(select(TaskSession.id).where(TaskSession.session_id == sid, TaskSession.status == "running"))
        if busy:
            await cb.answer(f"Task #{busy} is running on this session.", show_alert=True)
            return
        enc, api_enc, status = r.session_enc, r.api_enc, r.status
    if status == "disconnected":
        await cb.answer("Reconnecting…")
        st = await check_status(enc, api_enc)
        if st == "unreachable":
            await cb.answer("Internet connection error. Try again.", show_alert=True)
            return
        new = st
    else:
        new = "disconnected"
    async with session_scope() as s:
        r = await s.get(TelegramSession, sid)
        if not r or not scope.can(r.created_by):
            return
        r.status = new
    audit(cb.from_user.id, "session_status_change", f"id={sid} status={new}")
    await show(cb, head("🔌", "Session Updated") + f"Status: <b>{ST[new]}</b>", kb([btn("📋 Session List", "ses:list")], nav("ses")))


# ---------- delete ----------
@router.callback_query(F.data == "ses:del")
async def ses_del(cb: CallbackQuery):
    await _picker(cb, "Delete Session", "🗑", "ses:dl")


@router.callback_query(F.data.startswith("ses:dl:"))
async def ses_dl(cb: CallbackQuery):
    sid = cb.data.split(":")[2]
    async with session_scope() as s:
        r = await s.get(TelegramSession, int(sid))
    if not r or not scope.can(r.created_by):
        await cb.answer("⚠️ Session not found.", show_alert=True)
        return
    await show(cb, head("🗑", "Delete Session") +
               "This removes the encrypted session from the database and also <b>logs it out on Telegram</b> (safe deletion).\n\nContinue?",
               confirm(f"ses:dc:{sid}", "ses", "🗑 Yes, delete"))


@router.callback_query(F.data.startswith("ses:dc:"))
async def ses_dc(cb: CallbackQuery):
    sid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        busy = await s.scalar(select(TaskSession.id).where(TaskSession.session_id == sid, TaskSession.status == "running"))
        if busy:
            await cb.answer(f"Task #{busy} is running on this session.", show_alert=True)
            return
        r = await s.get(TelegramSession, sid)
        if r and not scope.can(r.created_by):
            await cb.answer("⚠️ Session not found.", show_alert=True)
            return
        enc = r.session_enc if r else None
        api_enc = r.api_enc if r else None
    if enc:
        try:  # best effort: terminate the authorization on Telegram
            from services.sessions import open_client
            c = await asyncio.wait_for(open_client(enc, api_enc), 25)
            await c.log_out()
        except Exception:
            pass
    async with session_scope() as s:
        r = await s.get(TelegramSession, sid)
        if r:
            r.session_enc = ""
            await s.flush()
            await s.delete(r)
    audit(cb.from_user.id, "session_delete", f"id={sid}")
    await show(cb, "✅ Session deleted safely.", kb(nav("ses")))


# ---------- add (API ID → API Hash → phone → code → optional 2FA) ----------
@router.callback_query(F.data == "ses:add")
async def ses_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(AddS.api_id)
    await show(cb, head("➕", "Add Session", "Step 1/4 · API ID") +
               "Send this account's <b>API ID</b> (numbers only).\n"
               "Get it at my.telegram.org → API development tools.\n\n"
               "🔒 Codes, passwords and the API Hash are never kept in chat.", kb([btn("✖️ Cancel", "ses")]))


@router.message(StateFilter(AddS.api_id))
async def got_api_id(m: Message, state: FSMContext):
    raw = (m.text or "").strip()
    if not re.fullmatch(r"\d{1,10}", raw):
        await m.answer("⚠️ Invalid API ID. Send numbers only, e.g. <code>1234567</code>")
        return
    await state.update_data(api_id=int(raw))
    await state.set_state(AddS.api_hash)
    await m.answer(head("🔐", "Add Session", "Step 2/4 · API Hash") +
                   "Send the <b>API Hash</b> (32 characters).\n\n"
                   "🗑 Your message is deleted right away.", reply_markup=kb([btn("✖️ Cancel", "ses")]))


@router.message(StateFilter(AddS.api_hash))
async def got_api_hash(m: Message, state: FSMContext):
    raw = (m.text or "").strip()
    try:
        await m.delete()
    except Exception:
        pass
    if not re.fullmatch(r"[0-9a-fA-F]{32}", raw):
        await m.answer("⚠️ Invalid API Hash. It must be 32 letters/numbers. Try again.")
        return
    await state.update_data(api_hash=raw.lower())
    await state.set_state(AddS.phone)
    await m.answer(head("📱", "Add Session", "Step 3/4 · Phone number") +
                   "Send the phone number with country code.\nExample: <code>+8801XXXXXXXXX</code>",
                   reply_markup=kb([btn("✖️ Cancel", "ses")]))


@router.message(StateFilter(AddS.phone))
async def got_phone(m: Message, state: FSMContext):
    phone = re.sub(r"[\s\-()]", "", m.text or "")
    if not phone.startswith("+"):
        phone = "+" + phone
    if not re.fullmatch(r"\+\d{8,15}", phone):
        await m.answer("⚠️ Invalid phone number. Example: <code>+8801XXXXXXXXX</code>")
        return
    async with session_scope() as s:
        owner_row = await s.scalar(select(TelegramSession).where(TelegramSession.phone == phone))
    if owner_row and not scope.can(owner_row.created_by):
        await state.clear()
        await m.answer("⚠️ This phone number is already added by another user.",
                       reply_markup=kb([btn("➕ Add Session", "ses:add")], nav("ses")))
        return
    await drop_pending(m.from_user.id)
    data = await state.get_data()
    client = new_client("", data["api_id"], data["api_hash"])
    try:
        await client.connect()
        sent = await client.send_code_request(phone)
    except tle.ApiIdInvalidError:
        await client.disconnect()
        await state.set_state(AddS.api_id)
        await m.answer("⚠️ Telegram says this API ID / API Hash is invalid. Send the correct <b>API ID</b> again.",
                       reply_markup=kb([btn("✖️ Cancel", "ses")]))
        return
    except tle.PhoneNumberInvalidError:
        await client.disconnect()
        await m.answer("⚠️ Telegram says this phone number is invalid.")
        return
    except tle.FloodWaitError as e:
        await client.disconnect()
        await m.answer(f"⏳ Too many attempts. Try again in {e.seconds}s.")
        return
    except (OSError, ConnectionError):
        await client.disconnect()
        await m.answer("🌐 Connection error. Please try again.")
        return
    except Exception:
        await client.disconnect()
        await m.answer("❌ Could not request a login code.")
        return
    PENDING[m.from_user.id] = client
    await state.update_data(phone=phone, hash=sent.phone_code_hash)
    await state.set_state(AddS.code)
    await m.answer(head("🔑", "Add Session", "Step 4/4 · Login code") +
                   "Telegram sent a code to that account.\n"
                   "Type it with <b>dashes between digits</b>, e.g. <code>1-2-3-4-5</code>\n"
                   "(Telegram blocks codes sent in plain digits.)\n\n"
                   "🗑 Your message is deleted right away.", reply_markup=kb([btn("✖️ Cancel", "ses")]))


async def _finish(m: Message, state: FSMContext, client, phone: str):
    string = client.session.save()
    data = await state.get_data()
    api_enc = encode_api(data["api_id"], data["api_hash"])
    me = await client.get_me()
    label = (me.username and f"@{me.username}") or me.first_name or phone
    await client.disconnect()
    PENDING.pop(m.from_user.id, None)
    async with session_scope() as s:
        row = await s.scalar(select(TelegramSession).where(TelegramSession.phone == phone))
        first = not await s.scalar(select(TelegramSession.id).where(
            TelegramSession.is_active.is_(True), TelegramSession.created_by == m.from_user.id))
        if row and not scope.can(row.created_by):
            await state.clear()
            await m.answer("⚠️ This phone number is already added by another user.")
            return
        if row:
            row.session_enc, row.status, row.label = encrypt(string), "connected", label
            row.api_enc = api_enc
        else:
            s.add(TelegramSession(phone=phone, label=label, session_enc=encrypt(string), api_enc=api_enc,
                                  status="connected", is_active=first, created_by=m.from_user.id))
    audit(m.from_user.id, "session_add", f"phone={mask_phone(phone)}")
    await state.clear()
    await m.answer(head("✅", "Session Added") + f"Account <b>{esc(label)}</b> is connected and stored encrypted.",
                   reply_markup=kb([btn("📋 Session List", "ses:list")], nav("ses")))


@router.message(StateFilter(AddS.code))
async def got_code(m: Message, state: FSMContext):
    try:
        await m.delete()
    except Exception:
        pass
    client = PENDING.get(m.from_user.id)
    data = await state.get_data()
    if not client:
        await state.clear()
        await m.answer("⚠️ Login expired. Start again.", reply_markup=kb([btn("➕ Add Session", "ses:add")], nav("ses")))
        return
    code = re.sub(r"\D", "", m.text or "")
    try:
        await client.sign_in(phone=data["phone"], code=code, phone_code_hash=data["hash"])
    except tle.SessionPasswordNeededError:
        await state.set_state(AddS.password)
        await m.answer(head("🔐", "Two-Step Verification") +
                       "Send the account's 2FA password.\n🗑 Your message is deleted right away.",
                       reply_markup=kb([btn("✖️ Cancel", "ses")]))
        return
    except tle.PhoneCodeInvalidError:
        await m.answer("⚠️ Wrong code. Try again (e.g. <code>1-2-3-4-5</code>).")
        return
    except tle.PhoneCodeExpiredError:
        await drop_pending(m.from_user.id)
        await state.clear()
        await m.answer("⌛ Code expired. Please start again.", reply_markup=kb([btn("➕ Add Session", "ses:add")], nav("ses")))
        return
    except Exception:
        await drop_pending(m.from_user.id)
        await state.clear()
        await m.answer("❌ Login failed. Please start again.", reply_markup=kb([btn("➕ Add Session", "ses:add")], nav("ses")))
        return
    await _finish(m, state, client, data["phone"])


@router.message(StateFilter(AddS.password))
async def got_password(m: Message, state: FSMContext):
    pw = m.text or ""
    try:
        await m.delete()
    except Exception:
        pass
    client = PENDING.get(m.from_user.id)
    data = await state.get_data()
    if not client:
        await state.clear()
        await m.answer("⚠️ Login expired. Start again.", reply_markup=kb(nav("ses")))
        return
    try:
        await client.sign_in(password=pw)
    except tle.PasswordHashInvalidError:
        await m.answer("⚠️ Wrong password. Try again.")
        return
    except Exception:
        await drop_pending(m.from_user.id)
        await state.clear()
        await m.answer("❌ Login failed. Please start again.", reply_markup=kb([btn("➕ Add Session", "ses:add")], nav("ses")))
        return
    await _finish(m, state, client, data["phone"])
