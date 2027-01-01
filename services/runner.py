"""Task runner: sequential row processing with pause / resume / stop / retry."""
import asyncio
import logging
import time

from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from sqlalchemy import select, update
from telethon import errors as tle

import config
from database import session_scope
from keyboards.kb import btn, kb, nav
from models import (ErrorLog, TargetBot, TaskConfiguration, TaskResult,
                    TaskSession, TelegramSession, utcnow)
from services import history as hist
from services.monitor import render
from services.sessions import AUTH_ERRORS, SessionExpired, open_client
from services.workflow import (BotUnavailable, StepError, StepTimeout,
                               StopRequested, Workflow)
from utils import speed
from utils.ui import STATUS, dur, esc

log = logging.getLogger(__name__)
MAX_CONSEC_FAIL = 5


class Control:
    def __init__(self, base: float = 0.0):
        self.paused = False
        self.stop = False
        self.acc = base
        self.t0 = time.monotonic()

    def elapsed(self) -> float:
        return self.acc + (0 if self.paused else time.monotonic() - self.t0)

    def pause(self):
        if not self.paused:
            self.acc += time.monotonic() - self.t0
            self.paused = True

    def resume(self):
        if self.paused:
            self.t0 = time.monotonic()
            self.paused = False


class TaskRunner:
    def __init__(self, mgr, tid: int, chat_id, message_id):
        self.mgr, self.tid, self.chat_id, self.message_id = mgr, tid, chat_id, message_id
        self.ctl = Control()
        self.reason = ""
        self.session_id = None

    # ---------- main ----------
    async def run(self) -> None:
        final, client, mon = "failed", None, None
        try:
            async with session_scope() as s:
                t = await s.get(TaskSession, self.tid)
                sess = await s.get(TelegramSession, t.session_id) if t.session_id else None
                bot = await s.get(TargetBot, t.target_bot_id) if t.target_bot_id else None
                cfg = await s.get(TaskConfiguration, t.config_id) if t.config_id else None
                if not (sess and bot and cfg):
                    raise BotUnavailable("Session, Target Bot or Task Configuration no longer exists")
                t.status = "running"
                t.started_at = t.started_at or utcnow()
                self.ctl = Control(t.run_seconds or 0.0)
                speed.bind(t.created_by)
                self.session_id, enc, api_enc, uname = sess.id, sess.session_enc, sess.api_enc, bot.username
                # rows interrupted by a crash may already have been submitted
                await s.execute(update(TaskResult).where(
                    TaskResult.task_id == self.tid, TaskResult.status == "processing"
                ).values(status="review", message="Interrupted — verify manually"))
            mon = asyncio.create_task(self._monitor())
            client = await open_client(enc, api_enc)
            final = await self._loop(client, uname, cfg)
        except (SessionExpired,) + AUTH_ERRORS:
            final, self.reason = "failed", "Telegram Session Expired — add the session again (same phone), then Resume."
            await self._mark_session_expired()
            await self._log("session_expired", self.reason)
        except BotUnavailable as e:
            final, self.reason = "failed", f"Target Bot Unavailable: {e}"
            await self._log("bot_unavailable", self.reason)
        except tle.FloodWaitError as e:
            final, self.reason = "paused", f"Telegram flood-wait ({e.seconds}s). Resume later."
            await self._log("flood_wait", self.reason)
        except (ConnectionError, OSError):
            final, self.reason = "paused", "Internet connection error — task paused. Press Resume to retry."
            await self._log("network", self.reason)
        except Exception as e:  # noqa: BLE001
            log.exception("Task %s crashed", self.tid)
            final, self.reason = "failed", f"Unexpected error: {type(e).__name__}"
            await self._log("unexpected", f"{type(e).__name__}: {e}")
        finally:
            if mon:
                mon.cancel()
            if client:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            await self._finish(final)
            self.mgr.runners.pop(self.tid, None)
            await self._notify(final)

    async def _loop(self, client, uname: str, cfg) -> str:
        wf = Workflow(client, uname, cfg, self.ctl)
        await wf.prepare()
        consec = 0
        while True:
            if self.ctl.paused and not self.ctl.stop:
                await self._set_status("paused")
                while self.ctl.paused and not self.ctl.stop:
                    await asyncio.sleep(0.5)
                await self._set_status("running")
            if self.ctl.stop:
                return "stopped"
            async with session_scope() as s:
                res = await s.scalar(select(TaskResult).where(
                    TaskResult.task_id == self.tid, TaskResult.status == "pending"
                ).order_by(TaskResult.row_number).limit(1))
                if not res:
                    return "completed"
                res.status = "processing"        # saved BEFORE work → no duplicate processing
                res_id, row_no, a, b = res.id, res.row_number, res.value_a, res.value_b
                c3 = res.value_c if cfg.kind == "tax" else None
                t = await s.get(TaskSession, self.tid)
                t.current_row = row_no
            kind = None
            try:
                status, msg, last = await wf.run_row(a, b, c3)
            except StopRequested:
                await self._release(res_id, wf.submitted)
                return "stopped"
            except StepError as e:
                kind = "timeout" if isinstance(e, StepTimeout) else "step_error"
                status, msg, last = "failed", str(e), ""
            except Exception:
                await self._release(res_id, wf.submitted)
                raise
            async with session_scope() as s:
                res = await s.get(TaskResult, res_id)
                res.status, res.message = status, (msg or "")[:500]
                res.attempts = (res.attempts or 0) + 1
                res.processed_at = utcnow()
                t = await s.get(TaskSession, self.tid)
                t.last_response = (last or msg or "")[:500]
                t.run_seconds = self.ctl.elapsed()
            if kind:
                await self._log(kind, f"Row {row_no}: {msg}")
            elif status == "review":
                await self._log("manual_review", f"Row {row_no}: {msg}")
            consec = consec + 1 if kind else 0
            if consec >= MAX_CONSEC_FAIL:
                self.reason = f"{MAX_CONSEC_FAIL} consecutive step failures — check the Task Configuration, then Resume."
                self.ctl.pause()
                return "paused"
            if speed.get_pause():
                async with session_scope() as s:
                    more = await s.scalar(select(TaskResult.id).where(
                        TaskResult.task_id == self.tid, TaskResult.status == "pending").limit(1))
                if more:
                    await self._row_pause()
            await asyncio.sleep(speed.scale(config.ROW_DELAY))

    # ---------- helpers ----------
    async def _row_pause(self) -> None:
        """Wait the exact Row Pause seconds between rows; Stop interrupts it."""
        end = time.monotonic() + speed.get_pause()
        while time.monotonic() < end and not self.ctl.stop:
            await asyncio.sleep(0.5)

    async def _release(self, res_id: int, submitted: bool) -> None:
        async with session_scope() as s:
            r = await s.get(TaskResult, res_id)
            if submitted:
                r.status, r.message = "review", "Interrupted after submission — verify manually"
            else:
                r.status, r.message = "pending", ""

    async def _set_status(self, status: str) -> None:
        async with session_scope() as s:
            t = await s.get(TaskSession, self.tid)
            t.status = status

    async def _mark_session_expired(self) -> None:
        if self.session_id:
            async with session_scope() as s:
                ts = await s.get(TelegramSession, self.session_id)
                if ts:
                    ts.status = "expired"

    async def _log(self, kind: str, message: str) -> None:
        try:
            async with session_scope() as s:
                s.add(ErrorLog(task_id=self.tid, kind=kind, message=message[:1000]))
        except Exception:
            log.exception("could not write error log")

    async def _finish(self, final: str) -> None:
        if final == "paused":
            self.ctl.pause()
        async with session_scope() as s:
            t = await s.get(TaskSession, self.tid)
            t.status = final
            t.run_seconds = self.ctl.elapsed()
            if self.reason:
                t.last_response = self.reason
            if final in ("completed", "stopped", "failed"):
                t.finished_at = utcnow()
                await hist.upsert(s, t)

    async def _edit(self, text: str, markup) -> None:
        if self.message_id is None:
            return
        # reply-keyboard mode: the controls are in the keyboard under the chat, so this stays a plain edit
        await self.mgr.bot.edit_message_text(text, chat_id=self.chat_id, message_id=self.message_id,
                                             reply_markup=None if config.REPLY_UI else markup)

    async def _monitor(self) -> None:
        last = None
        while True:
            try:
                r = await render(self.tid, self.ctl.elapsed())
                if r and r[0] != last:
                    await self._edit(*r)
                    last = r[0]
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
            except TelegramBadRequest:
                pass
            except Exception:
                log.exception("monitor update failed")
            await asyncio.sleep(3)

    async def _notify(self, final: str) -> None:
        try:
            r = await render(self.tid)
            if r:
                try:
                    await self._edit(*r)
                except TelegramBadRequest:
                    pass
            async with session_scope() as s:
                t = await s.get(TaskSession, self.tid)
                c = await hist.counts(s, self.tid)
            text = (f"🏁 <b>Task #{self.tid}</b> — {STATUS.get(final, final)}\n"
                    f"✅ {c['success']}  ❌ {c['failed']}  🔎 {c['review']}  ⏭ {c['skipped']}  ⏳ {c['pending']}\n"
                    f"⏱ {dur(t.run_seconds)}")
            if self.reason:
                text += f"\n⚠️ {esc(self.reason)}"
            await self.mgr.bot.send_message(
                self.chat_id, text,
                reply_markup=kb([btn("📟 Open Monitor", f"tm:view:{self.tid}"), btn("📜 History", f"th:vt:{self.tid}")], nav()))
        except Exception:
            log.exception("notify failed")


class TaskManager:
    def __init__(self):
        self.bot = None
        self.runners: dict[int, TaskRunner] = {}

    def elapsed(self, tid: int):
        r = self.runners.get(tid)
        return r.ctl.elapsed() if r else None

    def attach(self, tid: int, chat_id, message_id) -> None:
        r = self.runners.get(tid)
        if r:
            r.chat_id, r.message_id = chat_id, message_id

    async def start(self, tid: int, chat_id, message_id) -> str | None:
        """Start (or restart) a runner. Returns an error text or None."""
        if tid in self.runners:
            return None
        async with session_scope() as s:
            t = await s.get(TaskSession, tid)
            if not t or not t.session_id:
                return "The Telegram session of this task no longer exists."
            busy = await s.scalar(select(TaskSession.id).where(
                TaskSession.session_id == t.session_id, TaskSession.id != tid,
                TaskSession.status == "running"))
            if busy:
                return f"Task #{busy} is already running on this session."
            t.status = "running"
        runner = TaskRunner(self, tid, chat_id, message_id)
        self.runners[tid] = runner
        asyncio.create_task(runner.run())
        return None

    async def pause(self, tid: int) -> None:
        r = self.runners.get(tid)
        if r:
            r.ctl.pause()
            await r._set_status("paused")

    async def resume(self, tid: int, chat_id, message_id) -> str | None:
        r = self.runners.get(tid)
        if r:
            r.ctl.resume()
            await r._set_status("running")
            return None
        return await self.start(tid, chat_id, message_id)

    async def stop(self, tid: int) -> None:
        r = self.runners.get(tid)
        if r:
            r.ctl.stop = True
            return
        async with session_scope() as s:   # not live (e.g. after a restart)
            t = await s.get(TaskSession, tid)
            if t:
                t.status, t.finished_at = "stopped", utcnow()
                await hist.upsert(s, t)

    async def retry_failed(self, tid: int, chat_id, message_id) -> str | None:
        if tid in self.runners:
            return "Task is currently running."
        async with session_scope() as s:
            await s.execute(update(TaskResult).where(
                TaskResult.task_id == tid, TaskResult.status.in_(("failed", "review"))
            ).values(status="pending", message=""))
        return await self.start(tid, chat_id, message_id)


manager = TaskManager()
