"""Entry point: python main.py"""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent
from sqlalchemy import update

import config
from database import init_db, seed_admins, session_scope
from handlers import (excel, guide, history, members, plans_admin, sessions, settings, start, taps,
                      target, task, tax, wallet)
from middleware.auth import AuthMiddleware
from models import ErrorLog, TaskResult, TaskSession
from services.runner import manager
from services.wallet import plan_watcher
from utils import replyui
from utils.log import setup_logging

log = logging.getLogger("main")


async def on_error(event: ErrorEvent) -> bool:
    log.exception("Unhandled error", exc_info=event.exception)
    try:
        async with session_scope() as s:
            s.add(ErrorLog(kind="handler_error", message=f"{type(event.exception).__name__}: {event.exception}"[:1000]))
    except Exception:
        pass
    upd = event.update
    try:
        if upd.callback_query:
            await upd.callback_query.answer("⚠️ Something went wrong. Please try again.", show_alert=True)
        elif upd.message:
            await upd.message.answer("⚠️ Something went wrong. Please try again.")
    except Exception:
        pass
    return True


async def recover_tasks() -> None:
    """After a restart no runner is alive: running → paused, in-flight rows → manual review."""
    async with session_scope() as s:
        await s.execute(update(TaskSession).where(TaskSession.status == "running").values(status="paused"))
        await s.execute(update(TaskResult).where(TaskResult.status == "processing").values(
            status="review", message="Interrupted by restart — verify manually"))


async def main() -> None:
    setup_logging()
    await init_db()
    await seed_admins()
    await recover_tasks()

    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    manager.bot = bot
    if config.REPLY_UI:  # every inline keyboard the bot sends becomes the keyboard under the chat
        bot.session.middleware(replyui.ReplyUIMiddleware())
    dp = Dispatcher(storage=MemoryStorage())
    replyui.DP = dp
    dp.message.outer_middleware(AuthMiddleware())
    dp.callback_query.outer_middleware(AuthMiddleware())
    dp.errors.register(on_error)

    for r in (taps.router, start.router, guide.router, members.router, sessions.router, target.router, excel.router,
              task.router, tax.router, history.router, settings.router, wallet.router, plans_admin.router,
              start.fallback):
        dp.include_router(r)

    await bot.set_my_commands([
        BotCommand(command="start", description="Open main menu"),
        BotCommand(command="menu", description="Open main menu"),
        BotCommand(command="help", description="How to use the bot"),
        BotCommand(command="cancel", description="Cancel current action"),
    ])
    watcher = asyncio.create_task(plan_watcher(bot))  # plan expiry notices / pausing
    log.info("Bot started")
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
