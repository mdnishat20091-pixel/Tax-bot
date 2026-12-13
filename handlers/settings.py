from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy import delete, func, select

import config
from database import session_scope
from keyboards.kb import btn, confirm, kb, nav
from middleware.auth import RequirePerm
from models import (ErrorLog, ExcelFile, Member, TargetBot, TaskSession, TelegramSession)
from utils.log import audit
from utils.ui import dt, esc, head, short, show

router = Router()
router.message.middleware(RequirePerm("admin"))
router.callback_query.middleware(RequirePerm("admin"))


async def _count(s, model):
    return await s.scalar(select(func.count()).select_from(model))


@router.callback_query(F.data == "st")
async def st_menu(cb: CallbackQuery):
    async with session_scope() as s:
        n = {k: await _count(s, m) for k, m in
             {"members": Member, "sessions": TelegramSession, "bots": TargetBot,
              "files": ExcelFile, "tasks": TaskSession, "errors": ErrorLog}.items()}
    db = "PostgreSQL" if config.DATABASE_URL.startswith("postgresql") else "SQLite (testing)"
    text = (head("⚙️", "Settings") +
            "<b>📈 Overview</b>\n"
            f"👥 Members: {n['members']}   📱 Sessions: {n['sessions']}\n"
            f"🤖 Target bots: {n['bots']}   📄 Excel files: {n['files']}\n"
            f"🧾 Tasks: {n['tasks']}   🐞 Error logs: {n['errors']}\n\n"
            "<b>🛠 System</b>\n"
            f"🗄 Database: {db}\n📏 Max Excel size: {config.MAX_FILE_MB} MB\n"
            f"⏱ Step timeout: {config.STEP_TIMEOUT}s\n⏳ Step delay: {config.STEP_DELAY}s\n"
            f"🔁 Row delay: {config.ROW_DELAY}s\n\n"
            "<i>Timing values are set in the .env file.</i>")
    await show(cb, text, kb([btn("🐞 Error Logs", "st:err")], nav()))


@router.callback_query(F.data == "st:err")
async def st_errors(cb: CallbackQuery):
    async with session_scope() as s:
        logs = (await s.scalars(select(ErrorLog).order_by(ErrorLog.id.desc()).limit(10))).all()
    text = head("🐞", "Error Logs", "Latest 10")
    if not logs:
        text += "No errors recorded 🎉"
    else:
        text += "\n\n".join(f"<b>{esc(l.kind)}</b>" + (f" · Task #{l.task_id}" if l.task_id else "") +
                            f"\n{esc(short(l.message, 140))}\n<i>{dt(l.created_at)}</i>" for l in logs)
    await show(cb, text, kb([btn("🧹 Clear Logs", "st:clr")], nav("st")))


@router.callback_query(F.data == "st:clr")
async def st_clear_ask(cb: CallbackQuery):
    await show(cb, head("🧹", "Clear Error Logs") + "Delete all error logs?", confirm("st:clrc", "st:err"))


@router.callback_query(F.data == "st:clrc")
async def st_clear(cb: CallbackQuery):
    async with session_scope() as s:
        await s.execute(delete(ErrorLog))
    audit(cb.from_user.id, "error_logs_clear")
    await show(cb, "✅ Error logs cleared.", kb(nav("st")))
