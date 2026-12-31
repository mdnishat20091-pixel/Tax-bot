"""Inline keyboard builders — one consistent navigation style everywhere."""
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows if r])


def grid(buttons: list, cols: int = 1) -> list[list]:
    return [buttons[i:i + cols] for i in range(0, len(buttons), cols)]


HOME = btn("🏠 Home", "menu")


def nav(back: str | None = None) -> list:
    row = []
    if back:
        row.append(btn("⬅️ Back", back))
    row.append(HOME)
    return row


def confirm(yes: str, no: str, yes_text: str = "✅ Yes, confirm", no_text: str = "✖️ Cancel"):
    return kb([btn(yes_text, yes), btn(no_text, no)])


MENU_ITEMS = [
    ("wallet", "💰 Wallet & Plans", "wl"),
    ("task", "▶️ Start Task", "tk"),
    ("task", "🧾 Tax", "tx"),
    ("upload", "📤 Upload Excel", "xl"),
    ("sessions", "📱 Telegram Sessions", "ses"),
    ("target", "🤖 Target Bot Settings", "tb"),
    ("history", "📜 Task History", "th"),
    ("admin", "👥 Allow Member", "mem"),
    ("admin", "💳 Plans & Deposits", "pa"),
    ("settings", "⚙️ Settings", "st"),
]


def main_menu(perms: set):
    buttons = [btn(t, c) for p, t, c in MENU_ITEMS if p in perms]
    return kb(*grid(buttons, 2), [btn("❓ How to use", "gd:0")])
