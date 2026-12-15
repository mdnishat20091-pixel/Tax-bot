import re

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select, update

from database import session_scope
from keyboards.kb import btn, confirm, grid, kb, nav
from middleware.auth import RequirePerm
from models import TargetBot, TaskConfiguration, TaskSession
from utils import scope
from utils.log import audit
from utils.ui import esc, head, show

router = Router()
router.message.middleware(RequirePerm("target"))
router.callback_query.middleware(RequirePerm("target"))

# (field, label, hint, default)  — default None = required
FIELDS = [
    ("name", "Task Name", "The exact text of the <b>Task Name</b> button the bot must tap.", None),
    ("menu_label", "Task Menu Label", "The menu button tapped right after /start (example: <code>Task</code>).", None),
    ("task_type_label", "Task Type", "The exact text of the <b>Task Type</b> button to tap.", None),
    ("final_option_label", "Final Option", "The option button to tap after both Excel values are sent.", None),
    ("col_a", "Input 1 Column", "Excel column for the <b>first value</b> (example: <code>A</code>).", "A"),
    ("col_b", "Input 2 Column", "Excel column for the <b>second value</b> (example: <code>B</code>).", "B"),
    ("description", "Description", "Short description.", ""),
    ("success_keywords", "Success Keywords", "Comma-separated words in the final reply that mean <b>success</b>.",
     "success,successful,submitted,done,accepted,completed"),
    ("fail_keywords", "Failure Keywords", "Comma-separated words that mean <b>failure</b>.",
     "fail,failed,error,invalid,rejected,not found,wrong"),
    ("review_keywords", "Manual-Review Keywords", "Comma-separated words that need a <b>human</b> (captcha, OTP …).",
     "captcha,otp,2fa,two-factor,verify you are human,security check"),
]
FMAP = {f[0]: f for f in FIELDS}
# The add-wizard asks only the first ASKED fields; the rest are saved with their defaults
# (they can still be changed later with the ✏️ edit buttons).
ASKED = 6


class TB(StatesGroup):
    add = State()
    edit = State()


class CFG(StatesGroup):
    step = State()
    edit = State()


async def _bot(bid: int):
    """The target bot, only if the current user may access it."""
    async with session_scope() as s:
        b = await s.get(TargetBot, bid)
    return b if b and scope.can(b.owner_id) else None


async def _cfg(cid: int):
    """(config, bot) if the current user may access it, else (None, None)."""
    async with session_scope() as s:
        c = await s.get(TaskConfiguration, cid)
        b = await s.get(TargetBot, c.target_bot_id) if c else None
    return (c, b) if c and b and scope.can(b.owner_id) else (None, None)


def _username(raw: str):
    u = (raw or "").strip().lstrip("@")
    return u if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,31}", u) and u.lower().endswith("bot") else None


def _value(field: str, raw: str):
    """Returns (value, error)."""
    raw = (raw or "").strip()
    _, label, _, default = FMAP[field]
    if raw == "-" and default is not None:
        return default, None
    if not raw:
        return None, "Value cannot be empty."
    if field in ("col_a", "col_b"):
        if not re.fullmatch(r"[A-Za-z]{1,3}", raw):
            return None, "Send a column letter such as A, B or AB."
        return raw.upper(), None
    if len(raw) > 200 and field not in ("description",):
        return None, "Too long."
    return raw, None


def _prompt(i: int, field: str) -> str:
    _, label, hint, default = FMAP[field]
    text = head("⚙️", f"New Task Configuration · {i + 1}/{ASKED}", label) + hint
    if default is None:
        text += "\n\n✍️ Send the value."
    else:
        text += f"\n\n✍️ Send the value or <code>-</code> for default:\n<code>{esc(default) or '(empty)'}</code>"
    return text


# ===================== Target bots =====================
@router.callback_query(F.data == "tb")
async def tb_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        bots = (await s.scalars(select(TargetBot).where(scope.visible(TargetBot.owner_id))
                                .order_by(TargetBot.id))).all()
    text = head("🤖", "Target Bot Settings", f"{len(bots)} bot(s)")
    text += "Bots your sessions will talk to. ⭐ = active." if bots else "No target bots yet. Add one 👇"
    buttons = [btn(f"{'⭐' if b.is_active else '🤖'} @{b.username}", f"tb:v:{b.id}") for b in bots]
    await show(cb, text, kb([btn("➕ Add Target Bot", "tb:add")], *grid(buttons), nav()))


@router.callback_query(F.data == "tb:add")
async def tb_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(TB.add)
    await show(cb, head("➕", "Add Target Bot") + "Send the bot's username.\nExample: <code>@example_bot</code>",
               kb([btn("✖️ Cancel", "tb")]))


@router.message(StateFilter(TB.add))
async def tb_add_got(m: Message, state: FSMContext):
    u = _username(m.text)
    if not u:
        await m.answer("⚠️ Invalid bot username. It must end with <code>bot</code>, e.g. <code>@example_bot</code>.")
        return
    async with session_scope() as s:
        if await s.scalar(select(TargetBot.id).where(
                TargetBot.username.ilike(u), TargetBot.owner_id == m.from_user.id)):
            await m.answer("⚠️ This bot already exists.")
            return
        first = not await s.scalar(select(TargetBot.id).where(TargetBot.owner_id == m.from_user.id).limit(1))
        b = TargetBot(username=u, is_active=first, owner_id=m.from_user.id)
        s.add(b)
        await s.flush()
        bid = b.id
    audit(m.from_user.id, "target_add", u)
    await state.clear()
    await m.answer(f"✅ <b>@{esc(u)}</b> added.", reply_markup=kb([btn("🤖 Open Bot", f"tb:v:{bid}")], nav("tb")))


async def _tb_detail(cb: CallbackQuery, bid: int):
    async with session_scope() as s:
        b = await s.get(TargetBot, bid)
        if b and not scope.can(b.owner_id):
            b = None
        cfgs = (await s.scalars(select(TaskConfiguration).where(TaskConfiguration.target_bot_id == bid)
                                .order_by(TaskConfiguration.id))).all() if b else []
    if not b:
        await show(cb, "⚠️ Bot not found.", kb(nav("tb")))
        return
    text = (head("🤖", f"@{b.username}") +
            f"📶 Active: <b>{'⭐ Yes' if b.is_active else 'No'}</b>\n"
            f"⚙️ Task configurations: <b>{len(cfgs)}</b>")
    cbtn = [btn(f"⚙️ {c.name}", f"tc:v:{c.id}") for c in cfgs]
    await show(cb, text, kb(
        [btn("➕ Add Task Configuration", f"tc:add:{bid}")], *grid(cbtn),
        [btn("⭐ Select Active", f"tb:sel:{bid}"), btn("✏️ Edit Username", f"tb:ed:{bid}")],
        [btn("🗑 Delete Bot", f"tb:d:{bid}")], nav("tb")))


@router.callback_query(F.data.startswith("tb:v:"))
async def tb_view(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _tb_detail(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("tb:sel:"))
async def tb_sel(cb: CallbackQuery):
    bid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        b = await s.get(TargetBot, bid)
        if b and scope.can(b.owner_id):
            await s.execute(update(TargetBot).where(TargetBot.owner_id == b.owner_id).values(is_active=False))
            b.is_active = True
    await _tb_detail(cb, bid)


@router.callback_query(F.data.startswith("tb:ed:"))
async def tb_edit(cb: CallbackQuery, state: FSMContext):
    bid = int(cb.data.split(":")[2])
    if not await _bot(bid):
        await cb.answer("⚠️ Bot not found.", show_alert=True)
        return
    await state.set_state(TB.edit)
    await state.update_data(bid=bid)
    await show(cb, head("✏️", "Edit Username") + "Send the new username.", kb([btn("✖️ Cancel", f"tb:v:{bid}")]))


@router.message(StateFilter(TB.edit))
async def tb_edit_got(m: Message, state: FSMContext):
    u = _username(m.text)
    if not u:
        await m.answer("⚠️ Invalid bot username (must end with <code>bot</code>).")
        return
    bid = (await state.get_data())["bid"]
    async with session_scope() as s:
        b = await s.get(TargetBot, bid)
        if not b or not scope.can(b.owner_id):
            await state.clear()
            await m.answer("⚠️ Bot not found.")
            return
        dup = await s.scalar(select(TargetBot.id).where(
            TargetBot.username.ilike(u), TargetBot.id != bid, TargetBot.owner_id == b.owner_id))
        if dup:
            await m.answer("⚠️ Another bot already uses this username.")
            return
        b.username = u
    audit(m.from_user.id, "target_edit", u)
    await state.clear()
    await m.answer(f"✅ Username updated to <b>@{esc(u)}</b>.", reply_markup=kb([btn("🤖 Open Bot", f"tb:v:{bid}")], nav("tb")))


@router.callback_query(F.data.startswith("tb:d:"))
async def tb_del_ask(cb: CallbackQuery):
    bid = cb.data.split(":")[2]
    if not await _bot(int(bid)):
        await cb.answer("⚠️ Bot not found.", show_alert=True)
        return
    await show(cb, head("🗑", "Delete Target Bot") + "Delete this bot and all of its task configurations?",
               confirm(f"tb:dc:{bid}", f"tb:v:{bid}", "🗑 Yes, delete"))


@router.callback_query(F.data.startswith("tb:dc:"))
async def tb_del(cb: CallbackQuery):
    bid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        busy = await s.scalar(select(TaskSession.id).where(
            TaskSession.target_bot_id == bid, TaskSession.status.in_(("running", "paused"))))
        if busy:
            await cb.answer(f"Task #{busy} is still active for this bot.", show_alert=True)
            return
        b = await s.get(TargetBot, bid)
        if b and not scope.can(b.owner_id):
            await cb.answer("⚠️ Bot not found.", show_alert=True)
            return
        if b:
            audit(cb.from_user.id, "target_delete", b.username)
            await s.delete(b)
    await show(cb, "✅ Target bot deleted.", kb(nav("tb")))


# ===================== Task configurations =====================
@router.callback_query(F.data.startswith("tc:add:"))
async def tc_add(cb: CallbackQuery, state: FSMContext):
    bid = int(cb.data.split(":")[2])
    if not await _bot(bid):
        await cb.answer("⚠️ Bot not found.", show_alert=True)
        return
    await state.set_state(CFG.step)
    await state.update_data(bid=bid, i=0, vals={})
    await show(cb, _prompt(0, FIELDS[0][0]), kb([btn("✖️ Cancel", f"tb:v:{bid}")]))


@router.message(StateFilter(CFG.step))
async def tc_step(m: Message, state: FSMContext):
    data = await state.get_data()
    i, vals, bid = data["i"], data["vals"], data["bid"]
    field = FIELDS[i][0]
    value, err = _value(field, m.text)
    if err:
        await m.answer(f"⚠️ {err}")
        return
    vals[field] = value
    i += 1
    if i < ASKED:
        await state.update_data(i=i, vals=vals)
        await m.answer(_prompt(i, FIELDS[i][0]), reply_markup=kb([btn("✖️ Cancel", f"tb:v:{bid}")]))
        return
    for f, _l, _h, d in FIELDS[ASKED:]:
        vals[f] = d
    if not await _bot(bid):
        await state.clear()
        await m.answer("⚠️ Bot not found.")
        return
    async with session_scope() as s:
        c = TaskConfiguration(target_bot_id=bid, **vals)
        s.add(c)
        await s.flush()
        cid = c.id
    audit(m.from_user.id, "config_add", vals["name"])
    await state.clear()
    await m.answer(f"✅ Task configuration <b>{esc(vals['name'])}</b> saved.",
                   reply_markup=kb([btn("⚙️ Open", f"tc:v:{cid}")], nav(f"tb:v:{bid}")))


async def _cfg_detail(cb: CallbackQuery, cid: int):
    c, _b = await _cfg(cid)
    if not c:
        await show(cb, "⚠️ Configuration not found.", kb(nav("tb")))
        return
    text = (head("⚙️", c.name) +
            f"📝 Description: {esc(c.description) or '—'}\n\n"
            f"<b>Flow</b>\n"
            f"1️⃣ /start\n2️⃣ Tap <b>{esc(c.menu_label)}</b>\n3️⃣ Tap <b>{esc(c.name)}</b>\n"
            f"4️⃣ Tap <b>{esc(c.task_type_label)}</b>\n"
            f"5️⃣ Send column <b>{c.col_a}</b>\n6️⃣ Send column <b>{c.col_b}</b>\n"
            f"7️⃣ Tap <b>{esc(c.final_option_label)}</b>\n\n"
            f"✅ Success: <code>{esc(c.success_keywords)}</code>\n"
            f"❌ Failure: <code>{esc(c.fail_keywords)}</code>\n"
            f"🔎 Review: <code>{esc(c.review_keywords)}</code>")
    edits = [btn(f"✏️ {FMAP[f][1]}", f"tc:e:{c.id}:{f}") for f, *_ in FIELDS]
    await show(cb, text, kb(*grid(edits, 2), [btn("🗑 Delete", f"tc:d:{c.id}")], nav(f"tb:v:{c.target_bot_id}")))


@router.callback_query(F.data.startswith("tc:v:"))
async def tc_view(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _cfg_detail(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("tc:e:"))
async def tc_edit(cb: CallbackQuery, state: FSMContext):
    _, _, cid, field = cb.data.split(":")
    if not (await _cfg(int(cid)))[0]:
        await cb.answer("⚠️ Configuration not found.", show_alert=True)
        return
    await state.set_state(CFG.edit)
    await state.update_data(cid=int(cid), field=field)
    _, label, hint, default = FMAP[field]
    text = head("✏️", f"Edit · {label}") + hint
    if default is not None:
        text += f"\n\nSend the new value or <code>-</code> for default."
    await show(cb, text, kb([btn("✖️ Cancel", f"tc:v:{cid}")]))


@router.message(StateFilter(CFG.edit))
async def tc_edit_got(m: Message, state: FSMContext):
    data = await state.get_data()
    value, err = _value(data["field"], m.text)
    if err:
        await m.answer(f"⚠️ {err}")
        return
    if not (await _cfg(data["cid"]))[0]:
        await state.clear()
        await m.answer("⚠️ Configuration not found.")
        return
    async with session_scope() as s:
        c = await s.get(TaskConfiguration, data["cid"])
        setattr(c, data["field"], value)
    audit(m.from_user.id, "config_edit", data["field"])
    await state.clear()
    await m.answer("✅ Saved.", reply_markup=kb([btn("⚙️ Open", f"tc:v:{data['cid']}")], nav()))


@router.callback_query(F.data.startswith("tc:d:"))
async def tc_del_ask(cb: CallbackQuery):
    cid = cb.data.split(":")[2]
    if not (await _cfg(int(cid)))[0]:
        await cb.answer("⚠️ Configuration not found.", show_alert=True)
        return
    await show(cb, head("🗑", "Delete Configuration") + "Delete this task configuration?",
               confirm(f"tc:dc:{cid}", f"tc:v:{cid}", "🗑 Yes, delete"))


@router.callback_query(F.data.startswith("tc:dc:"))
async def tc_del(cb: CallbackQuery):
    cid = int(cb.data.split(":")[2])
    if not (await _cfg(cid))[0]:
        await cb.answer("⚠️ Configuration not found.", show_alert=True)
        return
    async with session_scope() as s:
        busy = await s.scalar(select(TaskSession.id).where(
            TaskSession.config_id == cid, TaskSession.status.in_(("running", "paused"))))
        if busy:
            await cb.answer(f"Task #{busy} is still active.", show_alert=True)
            return
        c = await s.get(TaskConfiguration, cid)
        bid = c.target_bot_id if c else None
        if c:
            audit(cb.from_user.id, "config_delete", c.name)
            await s.delete(c)
    await show(cb, "✅ Configuration deleted.", kb(nav(f"tb:v:{bid}" if bid else "tb")))
