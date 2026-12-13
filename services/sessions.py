"""Telethon helpers. Sessions are stored encrypted; secrets are never shown or logged."""
import asyncio

from telethon import TelegramClient
from telethon import errors as tle
from telethon.sessions import StringSession

import config
from utils.crypto import decrypt

AUTH_ERRORS = (
    tle.AuthKeyUnregisteredError, tle.AuthKeyInvalidError, tle.SessionRevokedError,
    tle.SessionExpiredError, tle.UserDeactivatedError, tle.UserDeactivatedBanError,
)


class SessionExpired(Exception):
    pass


PENDING: dict[int, TelegramClient] = {}  # in-progress logins keyed by Telegram user id


def new_client(string: str = "") -> TelegramClient:
    return TelegramClient(StringSession(string), config.API_ID, config.API_HASH,
                          connection_retries=3, retry_delay=2)


async def open_client(enc: str) -> TelegramClient:
    client = new_client(decrypt(enc))
    await client.connect()
    try:
        ok = await client.is_user_authorized()
    except AUTH_ERRORS:
        ok = False
    if not ok:
        await client.disconnect()
        raise SessionExpired()
    return client


async def check_status(enc: str) -> str:
    """connected | expired | unreachable"""
    try:
        client = await asyncio.wait_for(open_client(enc), 25)
    except SessionExpired:
        return "expired"
    except (OSError, ConnectionError, asyncio.TimeoutError):
        return "unreachable"
    await client.disconnect()
    return "connected"


async def drop_pending(uid: int) -> None:
    client = PENDING.pop(uid, None)
    if client:
        try:
            await client.disconnect()
        except Exception:
            pass
