import logging
import sys
from logging.handlers import RotatingFileHandler

import config


def setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    fh = RotatingFileHandler(config.LOG_DIR / "bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    audit_logger = logging.getLogger("audit")
    audit_logger.propagate = False
    ah = RotatingFileHandler(config.LOG_DIR / "audit.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    ah.setFormatter(fmt)
    audit_logger.addHandler(ah)
    logging.getLogger("telethon").setLevel(logging.WARNING)


def audit(user_id: int, action: str, detail: str = "") -> None:
    """Audit trail. Never pass secrets (OTP, passwords, session strings)."""
    logging.getLogger("audit").info("user=%s action=%s %s", user_id, action, detail)
