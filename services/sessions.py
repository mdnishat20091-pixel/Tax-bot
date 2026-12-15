"""Telethon helpers. Sessions are stored encrypted; secrets are never shown or logged."""
import asyncio

from telethon import TelegramClient
from telethon import errors as tle
from telethon.sessions import StringSession

import config
from utils.crypto import decrypt, encrypt

AUTH_ERRORS = (
    tle.AuthKeyUnregisteredError, tle.AuthKeyInvalidError, tle.SessionRevokedError,
    tle.SessionExpiredError, tle.UserDeactivatedError, tle.UserDeactivatedBanError,
)


class SessionExpired(Exception):
    pass


PENDING: dict[int, TelegramClient] = {}  # in-progress logins keyed by Telegram user id


def encode_api(api_id: int, api_hash: str) -> str:
    return encrypt(f"{api_id}:{api_hash}")


def _creds(api_enc: str | None) -> tuple[int, str]:
    """This session's own API ID/Hash, or the .env values for older sessions."""
    if api_enc:
        api_id, api_hash = decrypt(api_enc).split(":", 1)
        return int(api_id), api_hash
    return config.API_ID, config.API_HASH


def new_client(string: str = "", api_id: int | None = None, api_hash: str | None = None) -> TelegramClient:
    return TelegramClient(StringSession(string), api_id or config.API_ID, api_hash or config.API_HASH,
                          connection_retries=3, retry_delay=2)


async def open_client(enc: str, api_enc: str | None = None) -> TelegramClient:
    client = new_client(decrypt(enc), *_creds(api_enc))
    await client.connect()
    try:
        ok = await client.is_user_authorized()
    except AUTH_ERRORS:
        ok = False
    if not ok:
        await client.disconnect()
        raise SessionExpired()
    return client


async def check_status(enc: str, api_enc: str | None = None) -> str:
    """connected | expired | unreachable"""
    try:
        client = await asyncio.wait_for(open_client(enc, api_enc), 25)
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
