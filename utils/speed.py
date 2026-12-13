"""Global task speed (1x–5x). 1x = the default timing; Nx divides every wait by N.

The chosen level is saved in DATA_DIR/speed.json so it survives restarts.
STEP_TIMEOUT is a maximum wait (not a delay) and is never scaled.
"""
import json
import logging

import config

log = logging.getLogger(__name__)

LEVELS = (1, 2, 3, 4, 5)
_FILE = config.DATA_DIR / "speed.json"


def _load() -> int:
    try:
        n = int(json.loads(_FILE.read_text()).get("level", 1))
        return n if n in LEVELS else 1
    except Exception:
        return 1


_level = _load()


def get() -> int:
    return _level


def set_level(n: int) -> int:
    global _level
    if n not in LEVELS:
        raise ValueError("invalid speed level")
    _level = n
    try:
        _FILE.write_text(json.dumps({"level": n}))
    except OSError:
        log.exception("could not save speed level")
    return _level


def scale(seconds: float, level: int | None = None) -> float:
    """Wait time at the current (or given) speed level."""
    return seconds / (level or _level)
