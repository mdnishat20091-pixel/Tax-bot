"""A tap on a keyboard button arrives as a text message; run the button press it stands for."""
from aiogram import Bot, Router
from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message, Update

import config
from utils import replyui

try:
    from aiogram.dispatcher.event.bases import UNHANDLED
except Exception:  # pragma: no cover
    UNHANDLED = object()

router = Router()


class TapCallback(CallbackQuery):
    """A button press that came from the bottom keyboard. There is no popup to answer, so alerts become messages."""

    async def answer(self, text=None, show_alert=None, **kwargs):
        if text and show_alert and self.message is not None:
            await self.message.answer(text)
        return True


class IsTap(BaseFilter):
    async def __call__(self, m: Message):
        if not (config.REPLY_UI and m.text and m.from_user):
            return False
        data = replyui.lookup(m.chat.id, m.text)
        return {"tap_data": data} if data else False


def _make(model, **kw):
    """Build an aiogram object; if strict validation refuses it, build it without validation."""
    try:
        return model(**kw)
    except Exception:
        return model.model_construct(**kw)


@router.message(IsTap())
async def on_tap(m: Message, bot: Bot, tap_data: str):
    cb = _make(TapCallback, id=f"tap{m.chat.id}_{m.message_id}", from_user=m.from_user,
               chat_instance="reply-ui", message=m, data=tap_data).as_(bot)
    update = _make(Update, update_id=m.message_id, callback_query=cb)
    try:
        result = await replyui.DP.feed_update(bot, update)
    finally:
        try:
            await m.delete()  # keep the chat tidy: the tap itself is not needed any more
        except Exception:
            pass
    if result is UNHANDLED:
        await m.answer("⚠️ That button is no longer available. Tap 🏠 Home.")
