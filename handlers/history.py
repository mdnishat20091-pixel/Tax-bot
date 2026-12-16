import csv
import io

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery
from sqlalchemy import select

from database import session_scope
from keyboards.kb import btn, confirm, grid, kb, nav
from middleware.auth import RequirePerm
from models import TaskHistory, TaskResult, TaskSession
from services.runner import manager
from utils import scope
from utils.log import audit
from utils.ui import STATUS, STATUS_EMOJI, dt, dur, esc, head, short, show

router = Router()
router.message.middleware(RequirePerm("history"))
router.callback_query.middleware(RequirePerm("history"))


@router.callback_query(F.data == "th")
async def th_list(cb: CallbackQuery):
    async with session_scope() as s:
        items = (await s.scalars(select(TaskHistory).where(
            scope.visible(TaskHistory.owner_id), TaskHistory.kind == "task")
                                 .order_by(TaskHistory.id.desc()).limit(20))).all()
    text = head("📜", "Task History", "Latest 20 sessions")
    text += "" if items else "No history yet. Finished tasks appear here."
    buttons = [btn(f"{STATUS_EMOJI.get(h.final_status, '•')} #{h.id} · @{h.bot_username} · {h.success_rows}/{h.total_rows}", f"th:v:{h.id}") for h in items]
    await show(cb, text, kb(*grid(buttons), nav()))


@router.callback_query(F.data == "tx:h")
async def tx_hist_list(cb: CallbackQuery):
    async with session_scope() as s:
        items = (await s.scalars(select(TaskHistory).where(
            scope.visible(TaskHistory.owner_id), TaskHistory.kind == "tax")
            .order_by(TaskHistory.id.desc()).limit(20))).all()
    text = head("📜", "Tax History", "Latest 20 sessions")
    text += "" if items else "No Tax history yet. Finished Tax tasks appear here."
    buttons = [btn(f"{STATUS_EMOJI.get(h.final_status, '•')} #{h.id} · @{h.bot_username} · {h.success_rows}/{h.total_rows}", f"th:v:{h.id}") for h in items]
    await show(cb, text, kb(*grid(buttons), nav("tx")))


async def _detail(cb: CallbackQuery, hid: int):
    async with session_scope() as s:
        h = await s.get(TaskHistory, hid)
    if h and not scope.can(h.owner_id):
        h = None
    if not h:
        await show(cb, "⚠️ History not found.", kb(nav("th")))
        return
    text = (head("🧾", f"History #{h.id}") +
            f"🆔 Task ID: <b>#{h.task_id}</b>\n🤖 Target Bot: <b>@{esc(h.bot_username)}</b>\n"
            f"📱 Session: <b>{esc(h.session_label)}</b>\n📄 Excel: <b>{esc(h.excel_name)}</b>\n"
            f"📑 Worksheet: <b>{esc(h.sheet_name)}</b>\n\n"
            f"📊 Total Rows: <b>{h.total_rows}</b>\n✅ Successful: <b>{h.success_rows}</b>\n"
            f"❌ Failed: <b>{h.failed_rows}</b>\n🔎 Manual Review: <b>{h.review_rows}</b>\n"
            f"⏭ Skipped: <b>{h.skipped_rows}</b>\n\n"
            f"🕒 Start: {dt(h.started_at)}\n🏁 End: {dt(h.ended_at)}\n⏱ Duration: <b>{dur(h.duration_seconds)}</b>\n"
            f"🔄 Final Status: <b>{STATUS.get(h.final_status, h.final_status)}</b>")
    rows = [[btn("❌ Failed Rows", f"th:f:{h.id}"), btn("📥 Export Report", f"th:x:{h.id}")]]
    if h.failed_rows + h.review_rows:
        rows.append([btn("🔁 Retry Failed Rows", f"tm:retry:{h.task_id}")])
    rows.append([btn("📟 Open Monitor", f"tm:view:{h.task_id}"), btn("🗑 Delete", f"th:d:{h.id}")])
    rows.append(nav("tx:h" if h.kind == "tax" else "th"))
    await show(cb, text, kb(*rows))


@router.callback_query(F.data.startswith("th:v:"))
async def th_view(cb: CallbackQuery):
    await _detail(cb, int(cb.data.split(":")[2]))


@router.callback_query(F.data.startswith("th:vt:"))
async def th_view_task(cb: CallbackQuery):
    tid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        hid = await s.scalar(select(TaskHistory.id).where(TaskHistory.task_id == tid))
    if not hid:
        await cb.answer("History is created when a task finishes or stops.", show_alert=True)
        return
    await _detail(cb, hid)


@router.callback_query(F.data.startswith("th:f:"))
async def th_failed(cb: CallbackQuery):
    hid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        h = await s.get(TaskHistory, hid)
        if h and not scope.can(h.owner_id):
            h = None
        rows = (await s.scalars(select(TaskResult).where(
            TaskResult.task_id == h.task_id, TaskResult.status.in_(("failed", "review")))
            .order_by(TaskResult.row_number).limit(26))).all() if h else []
    text = head("❌", "Failed / Review Rows", f"History #{hid}")
    if not rows:
        text += "🎉 No failed rows."
    else:
        text += "\n".join(f"{'🔎' if r.status == 'review' else '❌'} Row <b>{r.row_number}</b> — {esc(short(r.message, 90))}" for r in rows[:25])
        if len(rows) > 25:
            text += "\n… more rows are in the exported report."
    await show(cb, text, kb([btn("📥 Export Report", f"th:x:{hid}")], nav(f"th:v:{hid}")))


@router.callback_query(F.data.startswith("th:x:"))
async def th_export(cb: CallbackQuery):
    hid = int(cb.data.split(":")[2])
    async with session_scope() as s:
        h = await s.get(TaskHistory, hid)
        if h and not scope.can(h.owner_id):
            h = None
        rows = (await s.scalars(select(TaskResult).where(TaskResult.task_id == h.task_id)
                                .order_by(TaskResult.row_number))).all() if h else []
    if not h:
        await cb.answer("History not found.", show_alert=True)
        return
    buf = io.StringIO()
    w = csv.writer(buf)
    tax = h.kind == "tax"
    w.writerow(["Row", "Value A", "Value B"] + (["Value C"] if tax else []) +
               ["Status", "Message", "Attempts", "Processed At"])
    for r in rows:
        w.writerow([r.row_number, r.value_a, r.value_b] + ([r.value_c] if tax else []) +
                   [r.status, r.message, r.attempts, dt(r.processed_at)])
    data = buf.getvalue().encode("utf-8-sig")  # BOM so Excel shows UTF-8 correctly
    await cb.message.answer_document(
        BufferedInputFile(data, filename=f"task_{h.task_id}_report.csv"),
        caption=f"📥 Report · Task #{h.task_id} · {h.success_rows}/{h.total_rows} successful")
    await cb.answer("Report sent")


@router.callback_query(F.data.startswith("th:d:"))
async def th_del_ask(cb: CallbackQuery):
    hid = cb.data.split(":")[2]
    await show(cb, head("🗑", "Delete History") + "Delete this history <b>and its row results</b>? This cannot be undone.",
               confirm(f"th:dc:{hid}", f"th:v:{hid}", "🗑 Yes, delete"))


@router.callback_query(F.data.startswith("th:dc:"))
async def th_del(cb: CallbackQuery):
    hid = int(cb.data.split(":")[2])
    back = "th"
    async with session_scope() as s:
        h = await s.get(TaskHistory, hid)
        if h and not scope.can(h.owner_id):
            await cb.answer("⚠️ History not found.", show_alert=True)
            return
        if h:
            back = "tx:h" if h.kind == "tax" else "th"
            if h.task_id in manager.runners:
                await cb.answer("This task is still running.", show_alert=True)
                return
            t = await s.get(TaskSession, h.task_id)
            await s.delete(h)
            if t:
                await s.delete(t)   # results are removed by ON DELETE CASCADE
            audit(cb.from_user.id, "history_delete", f"history={hid}")
    await show(cb, "✅ History deleted.", kb(nav(back)))
