"""Shared UI helpers: consistent look & feel for every screen."""
import html

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery

import config

HR = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬"

STATUS = {
    "pending": "🕓 Pending", "running": "🟢 Running", "paused": "⏸ Paused",
    "stopped": "⏹ Stopped", "completed": "✅ Completed", "failed": "❌ Failed",
}
STATUS_EMOJI = {"pending": "🕓", "running": "🟢", "paused": "⏸", "stopped": "⏹",
                "completed": "✅", "failed": "❌"}


def esc(v) -> str:
    return html.escape("" if v is None else str(v))


def head(emoji: str, title: str, sub: str = "") -> str:
    text = f"{emoji}  <b>{esc(title)}</b>\n{HR}\n"
    if sub:
        text += f"<i>{esc(sub)}</i>\n"
    return text


def bar(done: int, total: int, width: int = 10) -> str:
    pct = int(done * 100 / total) if total else 0
    filled = round(width * pct / 100)
    return "▰" * filled + "▱" * (width - filled) + f" {pct}%"


def dt(v) -> str:
    return v.strftime("%Y-%m-%d %H:%M:%S") if v else "—"


def dur(sec) -> str:
    h, r = divmod(int(sec or 0), 3600)
    m, s = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def mask_phone(p: str) -> str:
    return p[:4] + "•••" + p[-2:] if len(p) > 6 else p


def short(v, n: int = 22) -> str:
    v = str(v).replace("\n", " ")
    return v if len(v) <= n else v[: n - 1] + "…"


async def show(ev, text: str, markup=None):
    """Show a screen and return the message that holds it.

    Reply-keyboard mode: always a new message (its buttons become the keyboard under the chat).
    Inline mode: edit the current message in place (callback) or send a new one (message).
    """
    if config.REPLY_UI:
        if isinstance(ev, CallbackQuery):
            if hasattr(ev.message, "answer"):
                msg = await ev.message.answer(text, reply_markup=markup)
            else:  # a very old message the bot can no longer access
                msg = await ev.bot.send_message(ev.from_user.id, text, reply_markup=markup)
            await ev.answer()
            return msg
        return await ev.answer(text, reply_markup=markup)
    if isinstance(ev, CallbackQuery):
        msg = ev.message
        try:
            await ev.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" not in str(e).lower():
                msg = await ev.message.answer(text, reply_markup=markup)
        await ev.answer()
        return msg
    return await ev.answer(text, reply_markup=markup)
