import asyncio
import os
from pathlib import Path
from uuid import uuid4

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select, update

import config
from database import session_scope
from keyboards.kb import btn, confirm, grid, kb, nav
from middleware.auth import RequirePerm
from models import ExcelFile, TaskConfiguration, TargetBot, TaskSession
from utils import scope
from utils.excel import inspect, read_rows
from utils.log import audit
from utils.ui import dt, esc, head, short, show

router = Router()
router.message.middleware(RequirePerm("upload"))
router.callback_query.middleware(RequirePerm("upload"))


class Up(StatesGroup):
    file = State()


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:.2f} MB"


@router.callback_query(F.data == "xl")
async def xl_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    async with session_scope() as s:
        files = (await s.scalars(select(ExcelFile).where(scope.visible(ExcelFile.uploaded_by))
                                 .order_by(ExcelFile.id.desc()))).all()
    text = head("📤", "Excel Manager", f"{len(files)} file(s)")
    text += "✅ = active file. Your original files are never modified." if files else "No files yet. Upload your first one 👇"
    buttons = [btn(f"{'✅' if f.is_active else '📄'} {short(f.filename, 28)}", f"xl:v:{f.id}") for f in files]
    await show(cb, text, kb([btn("⬆️ Upload New Excel", "xl:up")], *grid(buttons),
                            [btn("🧭 Column Mapping", "xl:map")], nav()))


# ---------- upload / replace ----------
@router.callback_query(F.data == "xl:up")
async def xl_up(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Up.file)
    await state.update_data(replace=None)
    await show(cb, head("⬆️", "Upload Excel") +
               f"Send your <b>.xlsx</b> file as a document.\n📏 Max size: <b>{config.MAX_FILE_MB} MB</b>",
               kb([btn("✖️ Cancel", "xl")]))


@router.callback_query(F.data.startswith("xl:rp:"))
async def xl_replace(cb: CallbackQuery, state: FSMContext):
    fid = int(cb.data.split(":")[2])
    if not await _get(fid):
        await cb.answer("⚠️ File not found.", show_alert=True)
        return
    await state.set_state(Up.file)
    await state.update_data(replace=fid)
    await show(cb, head("🔄", "Replace Excel") + "Send the new <b>.xlsx</b> file. It replaces the current one.",
               kb([btn("✖️ Cancel", f"xl:v:{fid}")]))


@router.message(StateFilter(Up.file), F.document)
async def xl_got(m: Message, state: FSMContext, bot: Bot):
    d = m.document
    name = d.file_name or "file.xlsx"
    if not name.lower().endswith(".xlsx"):
        await m.answer("⚠️ Only <b>.xlsx</b> files are supported.")
        return
    if d.file_size and d.file_size > config.MAX_FILE_MB * 1024 * 1024:
        await m.answer(f"⚠️ File too large (max {config.MAX_FILE_MB} MB).")
        return
    rid = (await state.get_data()).get("replace")
    path: Path = config.EXCEL_DIR / f"{uuid4().hex}.xlsx"
    note = await m.answer("⏳ Validating file…")
    try:
        await bot.download(d, destination=str(path))
        info = await asyncio.to_thread(inspect, path)
        if not info:
            raise ValueError("no sheets")
    except Exception:
        path.unlink(missing_ok=True)
        await note.edit_text("❌ <b>Invalid Excel File.</b> Please send a valid .xlsx file.")
        return
    sheets = "\n".join(n for n, _ in info)
    old = None
    async with session_scope() as s:
        f = await s.get(ExcelFile, rid) if rid else None
        if rid and (not f or not scope.can(f.uploaded_by)):
            path.unlink(missing_ok=True)
            await note.edit_text("⚠️ File not found.")
            await state.clear()
            return
        if rid:
            old = f.stored_path
            f.filename, f.stored_path, f.size_bytes, f.sheets = name, str(path), path.stat().st_size, sheets
            f.uploaded_by = f.uploaded_by or m.from_user.id
        else:
            first = not await s.scalar(select(ExcelFile.id).where(ExcelFile.uploaded_by == m.from_user.id).limit(1))
            f = ExcelFile(filename=name, stored_path=str(path), size_bytes=path.stat().st_size,
                          sheets=sheets, is_active=first, uploaded_by=m.from_user.id)
            s.add(f)
            await s.flush()
        fid = f.id
    if old:
        Path(old).unlink(missing_ok=True)
    audit(m.from_user.id, "excel_replace" if rid else "excel_upload", name)
    await state.clear()
    lines = "\n".join(f"  • {esc(n)} — {c} rows" for n, c in info)
    await note.edit_text(head("✅", "Excel Saved") + f"📄 <b>{esc(name)}</b>\n\n{lines}",
                         reply_markup=kb([btn("📄 Open File", f"xl:v:{fid}")], nav("xl")))


@router.message(StateFilter(Up.file))
async def xl_not_file(m: Message):
    await m.answer("⚠️ Please send the Excel as a <b>document</b> (.xlsx).")


# ---------- detail ----------
async def _get(fid: int):
    async with session_scope() as s:
        f = await s.get(ExcelFile, fid)
    return f if f and scope.can(f.uploaded_by) else None


async def _detail(cb: CallbackQuery, fid: int):
    f = await _get(fid)
    if not f:
        await show(cb, "⚠️ File not found.", kb(nav("xl")))
        return
    try:
        info = await asyncio.to_thread(inspect, f.stored_path)
        sheets = "\n".join(f"  {i}. {esc(n)} — <b>{c}</b> rows" for i, (n, c) in enumerate(info, 1))
    except Exception:
        sheets = "  ❌ Cannot read this file"
    text = (head("📄", f.filename) +
            f"📏 Size: {_mb(f.size_bytes)}\n📅 Uploaded: {dt(f.created_at)}\n"
            f"📶 Active: <b>{'✅ Yes' if f.is_active else 'No'}</b>\n\n📑 <b>Worksheets</b>\n{sheets}")
    await show(cb, text, kb(
        [btn("✅ Set Active", f"xl:act:{fid}"), btn("👁 Preview", f"xl:pv:{fid}:0")],
        [btn("🧪 Validate", f"xl:val:{fid}:0"), btn("🔄 Replace", f"xl:rp:{fid}")],
        [btn("🗑 Delete", f"xl:d:{fid}")], nav("xl")))


@router.callback_query(F.data.startswith("xl:v:"))
async def xl_view(cb: CallbackQuery):
    await _detail(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("xl:act:"))
async def xl_active(cb: CallbackQuery):
    fid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        f = await s.get(ExcelFile, fid)
        if f and scope.can(f.uploaded_by):
            await s.execute(update(ExcelFile).where(ExcelFile.uploaded_by == f.uploaded_by).values(is_active=False))
            f.is_active = True
    await _detail(cb, fid)


def _sheet_row(f, idx, prefix):
    names = f.sheets.split("\n")
    if len(names) < 2:
        return []
    return [grid_btn for grid_btn in (btn(f"{'▪️' if i == idx else '▫️'} {short(n, 14)}", f"{prefix}:{f.id}:{i}")
                                       for i, n in enumerate(names[:6]))]


@router.callback_query(F.data.startswith("xl:pv:"))
async def xl_preview(cb: CallbackQuery):
    _, _, fid, idx = cb.data.split(":")
    f = await _get(int(fid))
    if not f:
        await show(cb, "⚠️ File not found.", kb(nav("xl")))
        return
    idx = int(idx)
    names = f.sheets.split("\n")
    sheet = names[idx] if idx < len(names) else names[0]
    try:
        rows, stats = await asyncio.to_thread(read_rows, f.stored_path, sheet, "A", "B", 1, 10)
    except Exception:
        await show(cb, "❌ Cannot read this sheet.", kb(nav(f"xl:v:{fid}")))
        return
    body = "\n".join(f"{no:>3} │ {short(a, 18)} │ {short(b, 18)}" for no, a, b, _ in rows) or "(no data)"
    text = (head("👁", "Preview", f"{f.filename} › {sheet}") +
            f"<pre>Row │ A                  │ B\n{esc(body)}</pre>\nShowing the first {len(rows)} data rows (columns A and B).")
    await show(cb, text, kb(_sheet_row(f, idx, "xl:pv"), nav(f"xl:v:{fid}")))


@router.callback_query(F.data.startswith("xl:val:"))
async def xl_validate(cb: CallbackQuery):
    _, _, fid, idx = cb.data.split(":")
    f = await _get(int(fid))
    if not f:
        await show(cb, "⚠️ File not found.", kb(nav("xl")))
        return
    idx = int(idx)
    names = f.sheets.split("\n")
    sheet = names[idx] if idx < len(names) else names[0]
    try:
        rows, stats = await asyncio.to_thread(read_rows, f.stored_path, sheet, "A", "B", 1, None)
    except Exception:
        await show(cb, "❌ Cannot read this sheet.", kb(nav(f"xl:v:{fid}")))
        return
    bad = [r for r in rows if r[3]]
    seen, dups = set(), 0
    for _, a, b, e in rows:
        if not e:
            if (a, b) in seen:
                dups += 1
            seen.add((a, b))
    text = (head("🧪", "Validation (columns A, B)", f"{f.filename} › {sheet}") +
            f"📊 Data rows: <b>{len(rows)}</b>\n✅ Valid: <b>{len(rows) - len(bad)}</b>\n"
            f"⚠️ Empty cells: <b>{len(bad)}</b>\n🔁 Duplicates: <b>{dups}</b>\n⬜ Blank rows ignored: {stats['blank']}")
    if bad:
        text += "\n\n<b>First problems</b>\n" + "\n".join(f"  Row {r[0]}: {esc(r[3])}" for r in bad[:10])
    if stats["numeric"]:
        text += (f"\n\n🔢 {stats['numeric']} cell(s) are stored as <b>numbers</b>; leading zeros cannot be recovered. "
                 "Format those columns as Text in Excel.")
    await show(cb, text, kb(_sheet_row(f, idx, "xl:val"), nav(f"xl:v:{fid}")))


@router.callback_query(F.data.startswith("xl:d:"))
async def xl_del_ask(cb: CallbackQuery):
    fid = cb.data.split(":")[2]
    if not await _get(int(fid)):
        await cb.answer("⚠️ File not found.", show_alert=True)
        return
    await show(cb, head("🗑", "Delete Excel") + "Delete this Excel file? Task history is kept.",
               confirm(f"xl:dc:{fid}", f"xl:v:{fid}", "🗑 Yes, delete"))


@router.callback_query(F.data.startswith("xl:dc:"))
async def xl_del(cb: CallbackQuery):
    fid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        busy = await s.scalar(select(TaskSession.id).where(
            TaskSession.excel_file_id == fid, TaskSession.status.in_(("running", "paused"))))
        if busy:
            await cb.answer(f"Task #{busy} is still using this file.", show_alert=True)
            return
        f = await s.get(ExcelFile, fid)
        if f and not scope.can(f.uploaded_by):
            await cb.answer("⚠️ File not found.", show_alert=True)
            return
        path = f.stored_path if f else None
        if f:
            audit(cb.from_user.id, "excel_delete", f.filename)
            await s.delete(f)
    if path:
        Path(path).unlink(missing_ok=True)
    await show(cb, "✅ Excel file deleted.", kb(nav("xl")))


def _cols_text(c) -> str:
    t = f"1st value → column <b>{c.col_a}</b> · 2nd value → column <b>{c.col_b}</b>"
    return t + (f" · 3rd value → column <b>{c.col_c}</b>" if c.kind == "tax" else "")


@router.callback_query(F.data == "xl:map")
async def xl_map(cb: CallbackQuery, perms: set):
    async with session_scope() as s:
        rows = (await s.execute(select(TaskConfiguration, TargetBot).join(
            TargetBot, TargetBot.id == TaskConfiguration.target_bot_id).where(
            scope.visible(TargetBot.owner_id)).order_by(TaskConfiguration.id))).all()
    text = head("🧭", "Column Mapping", "Which Excel column feeds which input")
    if rows:
        text += "\n".join(f"⚙️ <b>{esc(c.name)}</b> (@{esc(b.username)}){' 🧾 Tax' if c.kind == 'tax' else ''}\n   {_cols_text(c)}" for c, b in rows)
    else:
        text += "No task configurations yet."
    buttons = [btn(f"✏️ {short(c.name, 24)}", f"tc:v:{c.id}") for c, _ in rows] if "target" in perms else []
    await show(cb, text, kb(*grid(buttons), nav("xl")))
