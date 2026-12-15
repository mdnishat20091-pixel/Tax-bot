"""Timing controls, saved per user in DATA_DIR/speed.json (survives restarts).

Speed 1x–5x: 1x = the default timing; Nx divides every wait by N.
Row pause: an exact number of seconds the bot waits after a row finishes,
before the next row starts. It is NOT changed by the speed level.
Each user has their own values. Admins who never changed them start from the values
saved before per-user settings existed (top-level "level"/"row_pause" in the file);
everyone else starts at 1x with no row pause. STEP_TIMEOUT is never scaled.
"""
import json
import logging
from contextvars import ContextVar

import config
from utils import scope

log = logging.getLogger(__name__)

LEVELS = (1, 2, 3, 4, 5)
PAUSE_MAX = 600
_FILE = config.DATA_DIR / "speed.json"
_owner: ContextVar[int | None] = ContextVar("speed_owner", default=None)


def _read() -> dict:
    try:
        d = json.loads(_FILE.read_text())
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _clamp_pause(n) -> int:
    try:
        return max(0, min(PAUSE_MAX, int(n)))
    except (TypeError, ValueError):
        return 0


_d = _read()
_default = {"level": _d.get("level") if _d.get("level") in LEVELS else 1,
            "row_pause": _clamp_pause(_d.get("row_pause", 0))}
_FRESH = {"level": 1, "row_pause": 0}
_users: dict[str, dict] = {}
for _k, _v in (_d.get("users") or {}).items():
    if isinstance(_v, dict):
        _users[str(_k)] = {"level": _v.get("level") if _v.get("level") in LEVELS else 1,
                           "row_pause": _clamp_pause(_v.get("row_pause", 0))}


def bind(uid: int | None) -> None:
    """Used by a running task: from now on this context uses the task owner's settings."""
    _owner.set(uid or 0)


def _uid(uid: int | None = None) -> int:
    if uid is not None:
        return uid
    o = _owner.get()
    return scope.uid() if o is None else o


def _fallback(uid: int) -> dict:
    return _default if uid in config.ADMIN_IDS else _FRESH


def _mine(uid: int | None = None) -> dict:
    u = _uid(uid)
    return _users.get(str(u)) or _fallback(u)


def _save() -> None:
    try:
        _FILE.write_text(json.dumps({**_default, "users": _users}))
    except OSError:
        log.exception("could not save timing settings")


def _own(uid: int | None) -> dict:
    u = _uid(uid)
    return _users.setdefault(str(u), dict(_fallback(u)))


def get(uid: int | None = None) -> int:
    return _mine(uid)["level"]


def set_level(n: int, uid: int | None = None) -> int:
    if n not in LEVELS:
        raise ValueError("invalid speed level")
    _own(uid)["level"] = n
    _save()
    return n


def scale(seconds: float, level: int | None = None, uid: int | None = None) -> float:
    """Wait time at the given speed level (default: this user's level)."""
    return seconds / (level or get(uid))


def get_pause(uid: int | None = None) -> int:
    return _mine(uid)["row_pause"]


def set_pause(n: int, uid: int | None = None) -> int:
    v = _clamp_pause(n)
    _own(uid)["row_pause"] = v
    _save()
    return v
