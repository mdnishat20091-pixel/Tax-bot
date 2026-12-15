from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy import delete, func, select

import config
from database import session_scope
from keyboards.kb import btn, confirm, kb, nav
from middleware.auth import RequirePerm
from models import (ErrorLog, ExcelFile, Member, TargetBot, TaskSession, TelegramSession)
from utils import scope, speed
from utils.log import audit
from utils.ui import dt, esc, head, short, show

router = Router()
router.message.middleware(RequirePerm("settings"))
router.callback_query.middleware(RequirePerm("settings"))


def _errors_q(q):
    """Admins see every error; members only errors of their own tasks."""
    if scope.is_admin():
        return q
    return q.where(ErrorLog.task_id.in_(select(TaskSession.id).where(TaskSession.created_by == scope.uid())))


async def _count(s, model):
    return await s.scalar(select(func.count()).select_from(model))


@router.callback_query(F.data == "st")
async def st_menu(cb: CallbackQuery):
    adm = scope.is_admin()
    async with session_scope() as s:
        def cnt(model, col):
            return s.scalar(select(func.count()).select_from(model).where(scope.visible(col)))
        n = {"sessions": await cnt(TelegramSession, TelegramSession.created_by),
             "bots": await cnt(TargetBot, TargetBot.owner_id),
             "files": await cnt(ExcelFile, ExcelFile.uploaded_by),
             "tasks": await cnt(TaskSession, TaskSession.created_by),
             "errors": await s.scalar(_errors_q(select(func.count()).select_from(ErrorLog))),
             "members": await _count(s, Member) if adm else 0}
    db = "PostgreSQL" if config.DATABASE_URL.startswith("postgresql") else "SQLite (testing)"
    text = (head("⚙️", "Settings") +
            ("<b>📈 Overview</b>\n" if adm else "<b>📈 Your data</b>\n") +
            (f"👥 Members: {n['members']}   " if adm else "") + f"📱 Sessions: {n['sessions']}\n"
            f"🤖 Target bots: {n['bots']}   📄 Excel files: {n['files']}\n"
            f"🧾 Tasks: {n['tasks']}   🐞 Error logs: {n['errors']}\n\n"
            "<b>🛠 System</b>\n" +
            (f"🗄 Database: {db}\n" if adm else "") +
            f"📏 Max Excel size: {config.MAX_FILE_MB} MB\n"
            f"⚡ Speed: <b>{speed.get()}x</b>\n"
            f"⏸ Row pause: <b>{_fmt_pause(speed.get_pause())}</b>\n"
            f"⏱ Step timeout: {config.STEP_TIMEOUT}s\n"
            f"⏳ Step delay: {speed.scale(config.STEP_DELAY):.2f}s\n"
            f"🔁 Row delay: {speed.scale(config.ROW_DELAY):.2f}s\n\n"
            "<i>1x delays are set in the .env file. Speed and Row Pause are your own settings.</i>")
    await show(cb, text, kb([btn(f"⚡ Speed Control  ·  {speed.get()}x", "st:sp")],
                            [btn(f"⏸ Row Pause  ·  {_fmt_pause(speed.get_pause())}", "st:rp")],
                            [btn("🐞 Error Logs", "st:err")], nav()))


@router.callback_query(F.data == "st:err")
async def st_errors(cb: CallbackQuery):
    async with session_scope() as s:
        logs = (await s.scalars(_errors_q(select(ErrorLog)).order_by(ErrorLog.id.desc()).limit(10))).all()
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
        await s.execute(_errors_q(delete(ErrorLog)))
    audit(cb.from_user.id, "error_logs_clear")
    await show(cb, "✅ Error logs cleared.", kb(nav("st")))


def _speed_screen():
    cur = speed.get()
    lines = []
    for n in speed.LEVELS:
        mark = "🟢" if n == cur else "⚪"
        tag = "Normal" if n == 1 else f"{n}× faster"
        lines.append(f"{mark} <b>{n}x</b> — {tag}  <i>(step {speed.scale(config.STEP_DELAY, n):.2f}s · row {speed.scale(config.ROW_DELAY, n):.2f}s)</i>")
    text = (head("⚡", "Speed Control", "Higher speed = shorter waiting time") +
            f"Current speed: <b>{cur}x</b>\n\n" + "\n".join(lines) +
            "\n\n<i>1x is the default timing. Applies instantly, even to a running task.\n"
            "⚠️ At high speed, if the target bot replies slowly, rows may fail or go to manual review.</i>")
    row = [btn(f"✅ {n}x" if n == cur else f"{n}x", f"st:sp:{n}") for n in speed.LEVELS]
    return text, kb(row, nav("st"))


@router.callback_query(F.data == "st:sp")
async def st_speed(cb: CallbackQuery):
    text, markup = _speed_screen()
    await show(cb, text, markup)


@router.callback_query(F.data.regexp(r"^st:sp:[1-5]$"))
async def st_speed_set(cb: CallbackQuery):
    n = speed.set_level(int(cb.data.rsplit(":", 1)[1]))
    audit(cb.from_user.id, "speed_set", f"{n}x")
    text, markup = _speed_screen()
    await show(cb, text, markup)


PAUSE_PRESETS = (0, 10, 20, 30, 40, 50, 60, 90, 120)


def _fmt_pause(n: int) -> str:
    return "Off" if not n else f"{n}s"


def _pause_screen():
    cur = speed.get_pause()
    text = (head("⏸", "Row Pause", "Wait between rows") +
            f"Current: <b>{_fmt_pause(cur)}</b>\n\n"
            "After a row is finished, the bot waits this many seconds before starting the next row "
            "(<code>/start</code>).\n\n"
            "<i>Exact seconds — not changed by Speed. Stop works during the wait. "
            "No wait after the last row.</i>")
    labels = [btn(f"✅ {_fmt_pause(n)}" if n == cur else _fmt_pause(n), f"st:rp:v:{n}") for n in PAUSE_PRESETS]
    return text, kb(labels[:5], labels[5:], [btn("➖ 5s", "st:rp:a:-5"), btn("➕ 5s", "st:rp:a:5")], nav("st"))


@router.callback_query(F.data == "st:rp")
async def st_pause(cb: CallbackQuery):
    text, markup = _pause_screen()
    await show(cb, text, markup)


@router.callback_query(F.data.regexp(r"^st:rp:v:\d{1,3}$"))
async def st_pause_set(cb: CallbackQuery):
    n = speed.set_pause(int(cb.data.rsplit(":", 1)[1]))
    audit(cb.from_user.id, "row_pause_set", f"{n}s")
    text, markup = _pause_screen()
    await show(cb, text, markup)


@router.callback_query(F.data.regexp(r"^st:rp:a:-?\d{1,3}$"))
async def st_pause_adjust(cb: CallbackQuery):
    n = speed.set_pause(speed.get_pause() + int(cb.data.rsplit(":", 1)[1]))
    audit(cb.from_user.id, "row_pause_set", f"{n}s")
    text, markup = _pause_screen()
    await show(cb, text, markup)
