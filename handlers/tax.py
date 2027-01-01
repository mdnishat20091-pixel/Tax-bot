import asyncio
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import delete, select

from database import session_scope
from keyboards.kb import btn, grid, kb, nav
from middleware.auth import RequirePerm
from models import (ExcelFile, ExcelRow, TargetBot, TaskConfiguration, TaskResult,
                    TaskSession, TelegramSession)
from services.monitor import render
from services.runner import manager
from utils import scope
from utils.excel import read_rows3
from utils.log import audit
from utils.ui import STATUS_EMOJI, esc, head, mask_phone, short, show

router = Router()
router.message.middleware(RequirePerm("task"))
router.callback_query.middleware(RequirePerm("task"))

TOTAL = 7


class TW(StatesGroup):
    row = State()


def _h(n: int, title: str) -> str:
    return head("🧾", f"Start Tax · Step {n}/{TOTAL}", title)


@router.callback_query(F.data == "tx")
async def tx_menu(cb: CallbackQuery, state: FSMContext, perms: set):
    await state.clear()
    rows = [[btn("🚀 New Tax Task", "tx:new")], [btn("📟 Active Tax Tasks", "tx:act")]]
    if "history" in perms:
        rows.append([btn("📜 Tax History", "tx:h")])
    rows.append([btn("⚙️ Tax Configurations", "tx:cfg")])
    await show(cb, head("🧾", "Tax") + "Works like Start Task, but every row sends three values "
               "(Excel columns A, B and C).", kb(*rows, nav()))


# ---------- Step 1: session ----------
@router.callback_query(F.data == "tx:new")
async def step1(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        rows = (await s.scalars(select(TelegramSession).where(
            TelegramSession.status == "connected", scope.visible(TelegramSession.created_by))
                                .order_by(TelegramSession.is_active.desc(), TelegramSession.id))).all()
    if not rows:
        await show(cb, _h(1, "Select Telegram Session") + "⚠️ No connected session. Add one first.",
                   kb([btn("📱 Telegram Sessions", "ses")], nav("tx")))
        return
    buttons = [btn(f"{'⭐ ' if r.is_active else ''}📱 {r.label} · {mask_phone(r.phone)}", f"tx:s:{r.id}") for r in rows]
    await show(cb, _h(1, "Select Telegram Session"), kb(*grid(buttons), nav("tx")))


# ---------- Step 2: bot ----------
@router.callback_query(F.data.startswith("tx:s:"))
async def step2(cb: CallbackQuery, state: FSMContext):
    await state.update_data(sid=int(cb.data.split(":")[2]))
    async with session_scope() as s:
        bots = (await s.scalars(select(TargetBot).where(scope.visible(TargetBot.owner_id))
                                .order_by(TargetBot.is_active.desc(), TargetBot.id))).all()
    if not bots:
        await show(cb, _h(2, "Select Target Bot") + "⚠️ No target bots yet.", kb(nav("tx:new")))
        return
    buttons = [btn(f"{'⭐ ' if b.is_active else ''}🤖 @{b.username}", f"tx:b:{b.id}") for b in bots]
    await show(cb, _h(2, "Select Target Bot"), kb(*grid(buttons), nav("tx:new")))


# ---------- Step 3: excel ----------
@router.callback_query(F.data.startswith("tx:b:"))
async def step3(cb: CallbackQuery, state: FSMContext):
    await state.update_data(bid=int(cb.data.split(":")[2]))
    async with session_scope() as s:
        files = (await s.scalars(select(ExcelFile).where(scope.visible(ExcelFile.uploaded_by))
                                 .order_by(ExcelFile.is_active.desc(), ExcelFile.id.desc()))).all()
    if not files:
        await show(cb, _h(3, "Select Excel File") + "⚠️ No Excel files uploaded.",
                   kb([btn("📤 Upload Excel", "xl")], nav("tx:new")))
        return
    buttons = [btn(f"{'✅ ' if f.is_active else '📄 '}{short(f.filename, 28)}", f"tx:x:{f.id}") for f in files]
    await show(cb, _h(3, "Select Excel File"), kb(*grid(buttons), nav("tx:new")))


# ---------- Step 4: sheet ----------
@router.callback_query(F.data.startswith("tx:x:"))
async def step4(cb: CallbackQuery, state: FSMContext):
    xid = int(cb.data.split(":")[2])
    await state.update_data(xid=xid)
    async with session_scope() as s:
        f = await s.get(ExcelFile, xid)
    if not f or not scope.can(f.uploaded_by):
        await show(cb, "⚠️ Excel file not found.", kb(nav("tx:new")))
        return
    names = f.sheets.split("\n")
    buttons = [btn(f"📑 {short(n, 26)}{' (default)' if i == 0 else ''}", f"tx:w:{i}") for i, n in enumerate(names)]
    await show(cb, _h(4, "Select Worksheet"), kb(*grid(buttons), nav("tx:new")))


# ---------- Step 5: config ----------
@router.callback_query(F.data.startswith("tx:w:"))
async def step5(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    idx = int(cb.data.split(":")[2])
    async with session_scope() as s:
        f = await s.get(ExcelFile, data["xid"])
        b = await s.get(TargetBot, data["bid"])
        if not f or not b or not (scope.can(f.uploaded_by) and scope.can(b.owner_id)):
            await show(cb, "⚠️ Selection not found. Please start again.", kb(nav("tx:new")))
            return
        cfgs = (await s.scalars(select(TaskConfiguration).where(
            TaskConfiguration.target_bot_id == data["bid"], TaskConfiguration.kind == "tax")
            .order_by(TaskConfiguration.id))).all()
    await state.update_data(sheet=f.sheets.split("\n")[idx])
    if not cfgs:
        await show(cb, _h(5, "Select Tax Configuration") + "⚠️ This bot has no Tax configuration yet.",
                   kb([btn("⚙️ Tax Configurations", "tx:cfg")], nav("tx:new")))
        return
    buttons = [btn(f"⚙️ {c.name}", f"tx:c:{c.id}") for c in cfgs]
    await show(cb, _h(5, "Select Tax Configuration"), kb(*grid(buttons), nav("tx:new")))


# ---------- Step 6: start row ----------
@router.callback_query(F.data.startswith("tx:c:"))
async def step6(cb: CallbackQuery, state: FSMContext):
    await state.update_data(cid=int(cb.data.split(":")[2]))
    await state.set_state(TW.row)
    await show(cb, _h(6, "Select Starting Row") + "Send the <b>row number</b> to start from, or tap below.",
               kb([btn("1️⃣ Start from Row 1", "tx:r:1")], nav("tx:new")))


@router.callback_query(F.data.startswith("tx:r:"))
async def step6_btn(cb: CallbackQuery, state: FSMContext):
    await _confirm(cb, state, int(cb.data.split(":")[2]))


@router.message(StateFilter(TW.row))
async def step6_text(m: Message, state: FSMContext):
    raw = (m.text or "").strip()
    if not raw.isdigit() or int(raw) < 1:
        await m.answer("⚠️ Send a row number (1 or higher).")
        return
    await _confirm(m, state, int(raw))


# ---------- validation ----------
async def _prepare(data: dict) -> dict:
    problems, out = [], {}
    async with session_scope() as s:
        sess = await s.get(TelegramSession, data.get("sid"))
        bot = await s.get(TargetBot, data.get("bid"))
        xf = await s.get(ExcelFile, data.get("xid"))
        cfg = await s.get(TaskConfiguration, data.get("cid"))
        busy = await s.scalar(select(TaskSession.id).where(
            TaskSession.session_id == data.get("sid"), TaskSession.status == "running"))
    if sess and not scope.can(sess.created_by):
        sess = None
    if bot and not scope.can(bot.owner_id):
        bot = None
    if xf and not scope.can(xf.uploaded_by):
        xf = None
    if cfg and (not bot or cfg.target_bot_id != bot.id or cfg.kind != "tax"):
        cfg = None
    if not sess or sess.status != "connected":
        problems.append("Telegram session is missing or not connected.")
    if not bot:
        problems.append("Target bot no longer exists.")
    if not cfg:
        problems.append("Tax configuration no longer exists.")
    if not xf or not Path(xf.stored_path).exists():
        problems.append("Excel file is missing.")
    if busy:
        problems.append(f"Task #{busy} is already running on this session.")
    rows, stats = [], {}
    if xf and cfg and not problems:
        if data["sheet"] not in xf.sheets.split("\n"):
            problems.append("Worksheet not found.")
        else:
            try:
                rows, stats = await asyncio.to_thread(read_rows3, xf.stored_path, data["sheet"],
                                                      cfg.col_a, cfg.col_b, cfg.col_c, data["start"])
            except Exception:
                problems.append("Invalid Excel File — cannot read the worksheet.")
    valid = sum(1 for r in rows if not r[4])
    if not problems and valid == 0:
        problems.append("No valid data rows from the selected starting row.")
    out.update(problems=problems, sess=sess, bot=bot, xf=xf, cfg=cfg, rows=rows, stats=stats,
               valid=valid, invalid=len(rows) - valid)
    return out


async def _confirm(ev, state: FSMContext, start: int):
    await state.update_data(start=start)
    await state.set_state(None)
    data = await state.get_data()
    p = await _prepare(data)
    if p["problems"]:
        text = _h(7, "Confirm Tax Settings") + "❌ <b>Cannot start:</b>\n" + "\n".join(f"  • {esc(x)}" for x in p["problems"])
        await show(ev, text, kb(nav("tx:new")))
        return
    text = (_h(7, "Confirm Tax Settings") +
            f"📱 Session: <b>{esc(p['sess'].label)}</b>\n🤖 Target Bot: <b>@{esc(p['bot'].username)}</b>\n"
            f"📄 Excel: <b>{esc(p['xf'].filename)}</b> › {esc(data['sheet'])}\n"
            f"⚙️ Tax config: <b>{esc(p['cfg'].name)}</b>\n"
            f"🔤 Columns: <b>{p['cfg'].col_a}, {p['cfg'].col_b}, {p['cfg'].col_c}</b>\n"
            f"📍 Starting Row: <b>{start}</b>\n\n"
            f"📊 Data rows: <b>{len(p['rows'])}</b>\n✅ Ready to process: <b>{p['valid']}</b>\n"
            f"⏭ Will be skipped (invalid/duplicate): <b>{p['invalid']}</b>")
    if p["stats"].get("numeric"):
        text += f"\n\n🔢 {p['stats']['numeric']} numeric cell(s): leading zeros may already be lost in the file."
    await show(ev, text, kb([btn("🚀 Start Tax", "tx:go")], nav("tx:new")))


@router.callback_query(F.data == "tx:go")
async def go(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    if "start" not in data:
        await show(cb, "⚠️ Settings expired. Please start again.", kb([btn("🚀 New Tax Task", "tx:new")], nav("tx")))
        return
    p = await _prepare(data)
    if p["problems"]:
        await show(cb, "❌ " + "\n".join(esc(x) for x in p["problems"]), kb(nav("tx:new")))
        return
    xf, cfg, sheet = p["xf"], p["cfg"], data["sheet"]
    async with session_scope() as s:
        t = TaskSession(session_id=p["sess"].id, target_bot_id=p["bot"].id, config_id=cfg.id,
                        excel_file_id=xf.id, session_label=p["sess"].label, bot_username=p["bot"].username,
                        config_name=cfg.name, excel_name=xf.filename, sheet_name=sheet, kind="tax",
                        start_row=data["start"], total=len(p["rows"]), status="pending",
                        created_by=cb.from_user.id)
        s.add(t)
        await s.flush()
        await s.execute(delete(ExcelRow).where(ExcelRow.excel_file_id == xf.id, ExcelRow.sheet_name == sheet))
        seen = set()
        for no, a, b, c3, err in p["rows"]:
            status, msg = "pending", ""
            if err:
                status, msg = "skipped", err
            elif (a, b, c3) in seen:
                status, msg = "skipped", "Duplicate row"
            else:
                seen.add((a, b, c3))
            s.add(TaskResult(task_id=t.id, row_number=no, value_a=a, value_b=b, value_c=c3,
                             status=status, message=msg))
            s.add(ExcelRow(excel_file_id=xf.id, sheet_name=sheet, row_number=no, value_a=a, value_b=b,
                           value_c=c3, is_valid=not err, error=err or ""))
        tid = t.id
    await state.clear()
    audit(cb.from_user.id, "tax_start", f"task={tid} rows={len(p['rows'])}")
    err = await manager.start(tid, cb.message.chat.id, None)  # live updates attach to the monitor below
    if err:
        await show(cb, f"❌ {esc(err)}", kb(nav("tx")))
        return
    text, markup = await render(tid, 0)
    msg = await show(cb, text, markup)
    manager.attach(tid, msg.chat.id, msg.message_id)


# ---------- active tasks ----------
@router.callback_query(F.data == "tx:act")
async def tx_active(cb: CallbackQuery):
    async with session_scope() as s:
        tasks = (await s.scalars(select(TaskSession).where(
            TaskSession.status.in_(("running", "paused", "stopped", "failed")),
            TaskSession.kind == "tax", scope.visible(TaskSession.created_by))
            .order_by(TaskSession.id.desc()).limit(10))).all()
    text = head("📟", "Active Tax Tasks", "Running, paused or unfinished")
    if not tasks:
        text += "Nothing here right now."
    buttons = [btn(f"{STATUS_EMOJI.get(t.status, '')} #{t.id} · @{t.bot_username} · {short(t.excel_name, 14)}", f"tm:view:{t.id}") for t in tasks]
    await show(cb, text, kb(*grid(buttons), nav("tx")))
