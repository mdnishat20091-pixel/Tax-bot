"""Global timing controls, saved in DATA_DIR/speed.json (survives restarts).

Speed 1x–5x: 1x = the default timing; Nx divides every wait by N.
Row pause: an exact number of seconds the bot waits after a row finishes,
before the next row starts. It is NOT changed by the speed level.
STEP_TIMEOUT is a maximum wait (not a delay) and is never scaled.
"""
import json
import logging

import config

log = logging.getLogger(__name__)

LEVELS = (1, 2, 3, 4, 5)
PAUSE_MAX = 600
_FILE = config.DATA_DIR / "speed.json"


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
_level = _d.get("level") if _d.get("level") in LEVELS else 1
_pause = _clamp_pause(_d.get("row_pause", 0))


def _save() -> None:
    try:
        _FILE.write_text(json.dumps({"level": _level, "row_pause": _pause}))
    except OSError:
        log.exception("could not save timing settings")


def get() -> int:
    return _level


def set_level(n: int) -> int:
    global _level
    if n not in LEVELS:
        raise ValueError("invalid speed level")
    _level = n
    _save()
    return _level


def scale(seconds: float, level: int | None = None) -> float:
    """Wait time at the current (or given) speed level."""
    return seconds / (level or _level)


def get_pause() -> int:
    return _pause


def set_pause(n: int) -> int:
    global _pause
    _pause = _clamp_pause(n)
    _save()
    return _pause
