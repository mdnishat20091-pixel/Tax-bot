"""
Configurable workflow engine (runs for ONE Excel row):

  1. send /start to the Target Bot
  2. tap the Task menu button            (config.menu_label)
  3. tap the Task Name button            (config.name)
  4. tap the Task Type button            (config.task_type_label)
  5. send value from column A (exact)
  6. send value from column B (exact)
     (Tax only) send value from column C (exact)
  7. tap the final option button         (config.final_option_label)
  8. classify the reply: success / failed / manual review

Security prompts (captcha / OTP / 2FA ...) are NEVER bypassed — the row is
marked "review" so a human can handle it.
"""
import asyncio
import re

from telethon import errors as tle

import config
from utils import speed


class StopRequested(Exception):
    pass


class StepError(Exception):
    """A step could not be completed (button missing, timeout ...)."""


class StepTimeout(StepError):
    pass


class BotUnavailable(Exception):
    pass


class RowOutcome(Exception):
    def __init__(self, status: str, message: str, text: str = ""):
        super().__init__(message)
        self.status, self.message, self.text = status, message, text


_EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200d]")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().casefold()


def _core(s: str) -> str:
    return _norm(_EMOJI.sub("", s or ""))


def _kw(s: str) -> list[str]:
    return [k.strip().casefold() for k in (s or "").split(",") if k.strip()]


class Workflow:
    def __init__(self, client, username: str, cfg, ctl):
        self.client, self.username, self.cfg, self.ctl = client, username, cfg, ctl
        self.entity = None
        self.submitted = False
        self.last_text = ""
        self.ok, self.fail, self.review = _kw(cfg.success_keywords), _kw(cfg.fail_keywords), _kw(cfg.review_keywords)

    # ---------- infrastructure ----------
    async def prepare(self) -> None:
        try:
            self.entity = await self.client.get_entity(self.username)
        except (ValueError, tle.UsernameNotOccupiedError, tle.UsernameInvalidError):
            raise BotUnavailable(f"@{self.username} was not found")
        if not getattr(self.entity, "bot", False):
            raise BotUnavailable(f"@{self.username} is not a bot")

    def _check(self) -> None:
        if self.ctl.stop:
            raise StopRequested()

    async def _call(self, fn):
        for attempt in (1, 2):
            try:
                return await fn()
            except tle.FloodWaitError as e:
                if e.seconds > 120 or attempt == 2:
                    raise
                await asyncio.sleep(e.seconds + 1)
            except tle.YouBlockedUserError:
                raise BotUnavailable("You have blocked this bot with this account")

    @staticmethod
    def _sig(m):
        if not m:
            return None
        btns = tuple(b.text for row in (m.buttons or []) for b in row)
        return (m.id, m.edit_date, m.raw_text, btns)

    async def _latest_in(self):
        msgs = await self._call(lambda: self.client.get_messages(self.entity, limit=1))
        m = msgs[0] if msgs else None
        return m if (m and not m.out) else None

    async def _wait_change(self, before, what: str, settle: float = 1.5):
        loop = asyncio.get_running_loop()
        settle = speed.scale(settle)
        end = loop.time() + config.STEP_TIMEOUT
        cur = None
        while loop.time() < end:
            self._check()
            m = await self._latest_in()
            if m and self._sig(m) != before:
                cur = m
                break
            await asyncio.sleep(speed.scale(1.0))
        if cur is None:
            raise StepTimeout(f"No response after {what}")
        last, stable_until = self._sig(cur), loop.time() + settle
        while loop.time() < stable_until:  # wait until the bot stops sending
            await asyncio.sleep(speed.scale(0.8))
            self._check()
            m = await self._latest_in()
            if m and self._sig(m) != last:
                cur, last, stable_until = m, self._sig(m), loop.time() + settle
        self.last_text = cur.raw_text or ""
        return cur

    # ---------- actions ----------
    async def _send(self, text: str, what: str, settle: float = 1.5):
        self._check()
        before = self._sig(await self._latest_in())
        await self._call(lambda: self.client.send_message(self.entity, text, parse_mode=None))
        await asyncio.sleep(speed.scale(config.STEP_DELAY))
        return await self._wait_change(before, what, settle)

    async def _find_button(self, label: str):
        msgs = await self._call(lambda: self.client.get_messages(self.entity, limit=8))
        passes = (lambda t: _norm(t) == _norm(label),
                  lambda t: _core(t) == _core(label),
                  lambda t: _core(label) and _core(label) in _core(t))
        newest_buttons = []
        for m in msgs:
            if m.out or not m.buttons:
                continue
            flat = [b for row in m.buttons for b in row]
            if not newest_buttons:
                newest_buttons = [b.text for b in flat]
            for match in passes:
                for b in flat:
                    if match(b.text):
                        return b, newest_buttons
        return None, newest_buttons

    async def _tap(self, label: str, settle: float = 1.5):
        self._check()
        button, available = await self._find_button(label)
        if not button:
            raise StepError(f"Button not found: “{label}”. Available: {', '.join(available) or 'none'}")
        before = self._sig(await self._latest_in())
        try:
            res = await self._call(button.click)
            if isinstance(res, str):
                raise StepError(f"“{label}” is a link button and cannot be tapped")
        except (tle.BotResponseTimeoutError, asyncio.TimeoutError):
            pass  # bot did not answer the callback; the chat may still change
        await asyncio.sleep(speed.scale(config.STEP_DELAY))
        return await self._wait_change(before, f"tapping “{label}”", settle)

    # ---------- response checks ----------
    def _inspect(self, m, check_fail: bool = False) -> None:
        text = (m.raw_text or "")
        low = text.casefold()
        for k in self.review:
            if k in low:
                raise RowOutcome("review", f"Manual review required (matched “{k}”)", text)
        if check_fail:
            for k in self.fail:
                if k in low:
                    raise RowOutcome("failed", f"Target bot rejected the input (matched “{k}”)", text)

    # ---------- one row ----------
    async def run_row(self, a: str, b: str, c3: str | None = None):
        """Returns (status, message, last_response_text)."""
        self.submitted = False
        c = self.cfg
        try:
            m = await self._send("/start", "/start"); self._inspect(m)
            m = await self._tap(c.menu_label); self._inspect(m)
            m = await self._tap(c.name); self._inspect(m)
            m = await self._tap(c.task_type_label); self._inspect(m)
            m = await self._send(a, "sending the first value"); self._inspect(m, True)
            m = await self._send(b, "sending the second value"); self._inspect(m, True)
            if c3 is not None:  # Tax: third value
                m = await self._send(c3, "sending the third value"); self._inspect(m, True)
            self.submitted = True  # from here on a re-run could duplicate a submission
            m = await self._tap(c.final_option_label, settle=3.0)
            self._inspect(m, True)
            low = (m.raw_text or "").casefold()
            if any(k in low for k in self.ok):
                return "success", "Success", m.raw_text or ""
            return "review", "Unexpected response — manual review needed", m.raw_text or ""
        except RowOutcome as o:
            return o.status, o.message, o.text
