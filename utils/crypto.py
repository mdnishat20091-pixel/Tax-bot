"""Fernet encryption for Telegram session strings (encrypted at rest)."""
from cryptography.fernet import Fernet

import config

_fernet = Fernet(config.ENCRYPTION_KEY.encode())


def encrypt(text: str) -> str:
    return _fernet.encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet.decrypt(token.encode()).decode()
