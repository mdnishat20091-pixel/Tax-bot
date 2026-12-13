"""Live Task Monitor rendering."""
from database import session_scope
from keyboards.kb import btn, kb, nav
from models import TaskSession
from services import history as hist
from utils.ui import STATUS, bar, dt, dur, esc, head, short


async def render(task_id: int, live_seconds: float | None = None):
    async with session_scope() as s:
        t = await s.get(TaskSession, task_id)
        if not t:
            return None
        c = await hist.counts(s, task_id)
    secs = live_seconds if live_seconds is not None else (t.run_seconds or 0)
    done = c["success"] + c["failed"] + c["review"] + c["skipped"]
    text = head("📟", "Live Task Monitor")
    text += (
        f"🆔 Task ID: <b>#{t.id}</b>\n"
        f"📱 Session: <b>{esc(t.session_label)}</b>\n"
        f"🤖 Target Bot: <b>@{esc(t.bot_username)}</b>\n"
        f"📄 Excel: <b>{esc(t.excel_name)}</b> › {esc(t.sheet_name)}\n"
        f"⚙️ Task: <b>{esc(t.config_name)}</b>\n\n"
        f"{bar(done, t.total)}\n\n"
        f"📍 Current Row: <b>{t.current_row or '—'}</b>\n"
        f"📊 Total Rows: <b>{t.total}</b>   ✔️ Completed: <b>{done}</b>\n"
        f"✅ Successful: <b>{c['success']}</b>   ❌ Failed: <b>{c['failed']}</b>\n"
        f"🔎 Manual Review: <b>{c['review']}</b>   ⏭ Skipped: <b>{c['skipped']}</b>\n"
        f"⏳ Pending: <b>{c['pending']}</b>\n\n"
        f"🔄 Status: <b>{STATUS.get(t.status, t.status)}</b>\n"
        f"💬 Last Response: <i>{esc(short(t.last_response or '—', 120))}</i>\n"
        f"🕒 Started: {dt(t.started_at)}\n"
        f"⏱ Running Duration: <b>{dur(secs)}</b>"
    )
    return text, monitor_kb(t, c)


def monitor_kb(t, c):
    rows = []
    if t.status == "running":
        rows.append([btn("⏸ Pause Task", f"tm:pause:{t.id}"), btn("⏹ Stop Task", f"tm:stop:{t.id}")])
    elif t.status == "paused":
        rows.append([btn("▶️ Resume Task", f"tm:resume:{t.id}"), btn("⏹ Stop Task", f"tm:stop:{t.id}")])
    elif t.status in ("stopped", "failed") and c["pending"]:
        rows.append([btn("▶️ Resume Task", f"tm:resume:{t.id}")])
    if t.status not in ("running", "paused") and (c["failed"] + c["review"]) > 0:
        rows.append([btn("🔁 Retry Failed Rows", f"tm:retry:{t.id}")])
    rows.append([btn("🔄 Refresh", f"tm:view:{t.id}"), btn("📜 History", f"th:vt:{t.id}")])
    rows.append(nav("tk"))
    return kb(*rows)
