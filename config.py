"""Central configuration. All secrets come from environment variables."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _req(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


BOT_TOKEN = _req("BOT_TOKEN")
API_ID = int(_req("API_ID"))
API_HASH = _req("API_HASH")
ENCRYPTION_KEY = _req("ENCRYPTION_KEY")
_db = _req("DATABASE_URL")
# Railway / Heroku style URLs use postgres:// or postgresql:// — SQLAlchemy async needs the asyncpg driver.
if _db.startswith("postgres://"):
    _db = "postgresql+asyncpg://" + _db[len("postgres://"):]
elif _db.startswith("postgresql://"):
    _db = "postgresql+asyncpg://" + _db[len("postgresql://"):]
DATABASE_URL = _db

ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x
}

# 1 = every button is the keyboard under the chat; set REPLY_UI=0 to go back to buttons under messages
REPLY_UI = os.getenv("REPLY_UI", "1") != "0"
MAX_FILE_MB = int(os.getenv("MAX_FILE_MB", "5"))
STEP_TIMEOUT = int(os.getenv("STEP_TIMEOUT", "30"))
STEP_DELAY = float(os.getenv("STEP_DELAY", "1.0"))
ROW_DELAY = float(os.getenv("ROW_DELAY", "2.0"))

DATA_DIR = Path(os.getenv("DATA_DIR", "data"))
EXCEL_DIR = DATA_DIR / "excels"
LOG_DIR = DATA_DIR / "logs"
for _d in (DATA_DIR, EXCEL_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)
