"""Reply-keyboard UI.

Every screen in this bot is written with inline buttons. This module shows those same buttons as the
permanent keyboard under the chat instead, and turns a tap on such a button back into the original
button press, so all handlers keep working unchanged:

  * ReplyUIMiddleware (bot session): inline keyboards in outgoing messages become reply keyboards;
    "edit this message + new keyboard" becomes "send a new message".
  * lookup(): which callback data a tapped button label stands for (per chat, current screen only).
  * keep_inline(): send a message with real inline buttons (notifications that must not replace the keyboard).
"""
import logging
from contextlib import contextmanager
from contextvars import ContextVar

from aiogram.methods import DeleteMessage, EditMessageText, SendMessage
from aiogram.types import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

log = logging.getLogger(__name__)

MAX_BUTTONS = 96  # Telegram allows 100 buttons in one keyboard
PLACEHOLDER = "Choose an option…"
DP = None  # the Dispatcher; set by main.py, receives the button presses from taps.py

_MAP: dict[int, dict[str, str]] = {}  # chat id -> {button label: callback data} of the current screen
_keep: ContextVar[bool] = ContextVar("keep_inline", default=False)


@contextmanager
def keep_inline():
    """Messages sent inside this block keep their inline buttons and leave the bottom keyboard alone."""
    token = _keep.set(True)
    try:
        yield
    finally:
        _keep.reset(token)


def layout(rows: list[list[tuple[str, str]]]) -> tuple[list[list[str]], dict[str, str]]:
    """[[(text, data), ...]] -> label rows and {label: data}; drops page-indicator buttons, makes labels unique."""
    seen: dict[str, int] = {}
    out: list[list[tuple[str, str]]] = []
    for row in rows:
        cur = []
        for text, data in row:
            if not data or data == "noop":
                continue
            n = seen.get(text, 0) + 1
            seen[text] = n
            cur.append((text if n == 1 else f"{text} ·{n}", data))
        if cur:
            out.append(cur)
    if sum(len(r) for r in out) > MAX_BUTTONS:  # keep the last two rows (Back / Home) and cut the list
        tail, body, budget, kept = out[-2:], out[:-2], MAX_BUTTONS - sum(len(r) for r in out[-2:]), []
        for r in body:
            if len(r) > budget:
                break
            kept.append(r)
            budget -= len(r)
        out = kept + tail
    mapping = {label: data for r in out for label, data in r}
    return [[label for label, _ in r] for r in out], mapping


def to_reply_markup(markup: InlineKeyboardMarkup, chat_id: int):
    rows = [[(b.text, b.callback_data) for b in row if b.callback_data] for row in markup.inline_keyboard]
    labels, mapping = layout(rows)
    _MAP[chat_id] = mapping
    if not labels:
        return None
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=t) for t in r] for r in labels],
                               resize_keyboard=True, is_persistent=True, input_field_placeholder=PLACEHOLDER)


def lookup(chat_id: int, text: str) -> str | None:
    """The callback data behind a tapped label (None = it was just typed text)."""
    data = _MAP.get(chat_id, {}).get(text)
    if data:
        return data
    from keyboards.kb import MENU_ITEMS  # main menu keeps working after a restart
    static = {t: c for _, t, c in MENU_ITEMS}
    static.update({"❓ How to use": "gd:0", "🏠 Home": "menu"})
    return static.get(text)


class ReplyUIMiddleware:
    """Bot-session middleware: see the module docstring."""

    async def __call__(self, make_request, bot, method):
        after = None
        if not _keep.get():
            try:
                method, after = self._convert(method)
            except Exception:
                log.exception("reply keyboard conversion failed; sending the message as it was")
        result = await make_request(bot, method)
        if after is not None:
            try:
                await make_request(bot, after)
            except Exception:
                pass  # the old status message could not be removed; harmless
        return result

    @staticmethod
    def _convert(method):
        markup = getattr(method, "reply_markup", None)
        if not isinstance(markup, InlineKeyboardMarkup):
            return method, None
        if isinstance(method, EditMessageText):
            if method.chat_id is None or method.message_id is None:
                return method, None
            chat_id = int(method.chat_id)
            send = SendMessage(chat_id=method.chat_id, text=method.text, parse_mode=method.parse_mode,
                               entities=method.entities, link_preview_options=method.link_preview_options,
                               reply_markup=to_reply_markup(markup, chat_id))
            return send, DeleteMessage(chat_id=method.chat_id, message_id=method.message_id)
        if type(method).__name__.startswith("Send") and getattr(method, "chat_id", None) is not None:
            chat_id = int(method.chat_id)
            return method.model_copy(update={"reply_markup": to_reply_markup(markup, chat_id)}), None
        return method, None
