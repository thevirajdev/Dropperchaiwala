"""
utils.py — Shared formatting and validation helpers.
"""

import re
import sqlite3
from datetime import datetime
from typing import Optional

from config import MENU_ITEMS, ROOM_NUMBER_PATTERN


# ── Markdown escaping ──────────────────────────────────────────────────────────

_MD_SPECIAL = re.compile(r"([_*`\[])")

def escape_md(text: str) -> str:
    """Escape MarkdownV1 special characters in user-supplied strings."""
    if not text:
        return text
    return _MD_SPECIAL.sub(r"\\\1", str(text))


# ── Room number validation ─────────────────────────────────────────────────────

def is_valid_room(room: str) -> bool:
    """Return True if the room number matches the expected pattern."""
    return bool(re.fullmatch(ROOM_NUMBER_PATTERN, room.strip(), re.IGNORECASE))


# ── Display helpers ────────────────────────────────────────────────────────────

def menu_text() -> str:
    """Return a nicely formatted menu string."""
    lines = ["📋 *DROPPER Chai Wala Menu*\n"]
    for item in MENU_ITEMS.values():
        lines.append(f"  {item['emoji']} {item['name']} — ₹{item['price']}")
    lines.append("\n_Room delivery only_ 🚪")
    return "\n".join(lines)


def order_summary_text(
    item_name: str,
    quantity: int,
    price_each: int,
    room: str,
    note: str,
) -> str:
    """Return the confirmation card shown to the user before they confirm."""
    total = quantity * price_each
    escaped_note = escape_md(note) if note else ""
    note_line = f"📝 *Special Note:* {escaped_note}" if escaped_note else "📝 *Special Note:* _(none)_"
    return (
        "🧾 *Order Confirmation*\n\n"
        f"🛍 *Item:* {item_name}\n"
        f"🔢 *Quantity:* {quantity}\n"
        f"💰 *Price:* ₹{price_each} × {quantity} = *₹{total}*\n"
        f"🏠 *Room:* {room.upper()}\n"
        f"{note_line}"
    )


def admin_order_text(order: sqlite3.Row, user: Optional[sqlite3.Row] = None) -> str:
    """Return the admin notification message for a new order."""
    first = escape_md(order["first_name"] or "")
    last  = escape_md(order["last_name"]  or "")
    full_name = f"{first} {last}".strip() or "Unknown"
    raw_username = order.get("username") or ""
    username = f"@{escape_md(raw_username)}" if raw_username else "_(no username)_"
    note = escape_md(order["special_note"]) if order["special_note"] else "_(none)_"

    return (
        "🛎 *NEW ORDER*\n\n"
        "👤 *Customer*\n"
        f"  Name: {full_name}\n"
        f"  Username: {username}\n"
        f"  Telegram ID: `{order['user_id']}`\n\n"
        "🛍 *Order Details*\n"
        f"  Item: {order['item_name']}\n"
        f"  Quantity: {order['quantity']}\n"
        f"  Total: ₹{order['total']}\n\n"
        f"🏠 *Room:* {order['room_number'].upper()}\n"
        f"📝 *Special Note:* {note}\n"
        f"🕐 *Time:* {order['created_at']}\n"
        f"🔖 *Order ID:* #{order['id']}"
    )


def order_status_emoji(status: str) -> str:
    return {
        "pending": "⏳",
        "accepted": "✅",
        "delivered": "🎉",
        "rejected": "❌",
    }.get(status, "❓")


def format_order_row(order: sqlite3.Row) -> str:
    """One-line summary of an order for the My Orders list."""
    emoji = order_status_emoji(order["status"])
    ts = order["created_at"][:16]  # "YYYY-MM-DD HH:MM"
    return (
        f"{emoji} *#{order['id']}* — {order['item_name']} ×{order['quantity']}"
        f" | ₹{order['total']} | {ts}"
        f" | _{order['status'].capitalize()}_"
    )


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
