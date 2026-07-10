"""
utils.py — Shared formatting and validation helpers.
"""

import re
import sqlite3

from config import MENU_ITEMS, ROOM_NUMBER_PATTERN


# ── Markdown escaping ──────────────────────────────────────────────────────────

_MD_SPECIAL = re.compile(r"([_*`\[])")

def escape_md(text: str) -> str:
    """Escape MarkdownV1 special characters in user-supplied strings."""
    if not text:
        return text
    return _MD_SPECIAL.sub(r"\\\1", str(text))


# MarkdownV2 requires escaping: _ * [ ] ( ) ~ ` > # + - = | { } . ! \
_MDV2_SPECIAL = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")

def escape_mdv2(text: str) -> str:
    """Escape ALL MarkdownV2 special characters in user-supplied strings."""
    if not text:
        return text
    return _MDV2_SPECIAL.sub(r"\\\1", str(text))


# ── Room number validation ─────────────────────────────────────────────────────

def is_valid_room(room: str) -> bool:
    return bool(re.fullmatch(ROOM_NUMBER_PATTERN, room.strip(), re.IGNORECASE))


# ── Menu text ──────────────────────────────────────────────────────────────────

def menu_text() -> str:
    lines = ["📋 *DROPPER Chai Wala Menu*\n"]
    for item in MENU_ITEMS.values():
        lines.append(f"  {item['emoji']} {item['name']} — ₹{item['price']}")
    lines.append("\n_Room delivery only_ 🚪")
    return "\n".join(lines)


# ── Cart summary (shown to customer before confirming) ────────────────────────

def cart_summary_text(cart: list[dict], room: str, note: str) -> str:
    """
    cart format: [{"item_key": str, "item": {"name", "price", "emoji"}, "qty": int}]
    """
    lines = ["🧾 *Order Confirmation*\n"]
    total = 0
    for entry in cart:
        item     = entry["item"]
        subtotal = entry["qty"] * item["price"]
        total   += subtotal
        lines.append(
            f"  {item['emoji']} {item['name']} ×{entry['qty']} = ₹{subtotal}"
        )

    escaped_note = escape_md(note) if note else ""
    note_line    = f"📝 *Note:* {escaped_note}" if escaped_note else "📝 *Note:* _(none)_"

    lines += [
        f"\n💰 *Total: ₹{total}*",
        f"🏠 *Room:* {escape_md(room.upper())}",
        note_line,
    ]
    return "\n".join(lines)


# ── Admin order notification ───────────────────────────────────────────────────

def admin_order_text(order, order_items: list) -> str:
    """
    order      : dict-like with user_id, username, first_name, last_name,
                 room_number, special_note, total, created_at, id
    order_items: list of sqlite3.Row / dict with item_name, quantity,
                 price_each, subtotal
    """
    first     = escape_md(order["first_name"] or "")
    last      = escape_md(order["last_name"]  or "")
    full_name = f"{first} {last}".strip() or "Unknown"
    raw_uname = order.get("username") or ""
    username  = f"@{escape_md(raw_uname)}" if raw_uname else "_(no username)_"
    note      = escape_md(order["special_note"]) if order["special_note"] else "_(none)_"

    # Build items block
    items_lines = []
    for row in order_items:
        items_lines.append(
            f"  • {row['item_name']} ×{row['quantity']}"
            f" = ₹{row['subtotal']}"
        )
    items_block = "\n".join(items_lines) if items_lines else "  (details unavailable)"

    return (
        "🛎 *NEW ORDER*\n\n"
        "👤 *Customer*\n"
        f"  Name: {full_name}\n"
        f"  Username: {username}\n"
        f"  Telegram ID: `{order['user_id']}`\n\n"
        "🛍 *Items*\n"
        f"{items_block}\n\n"
        f"💰 *Total: ₹{order['total']}*\n"
        f"🏠 *Room:* {escape_md(order['room_number'].upper())}\n"
        f"📝 *Note:* {note}\n"
        f"🕐 *Time:* {order['created_at']}\n"
        f"🔖 *Order ID:* #{order['id']}"
    )


# ── My Orders list row ─────────────────────────────────────────────────────────

def order_status_emoji(status: str) -> str:
    return {"pending": "⏳", "accepted": "✅", "delivered": "🎉", "rejected": "❌"}.get(status, "❓")


def format_order_row(order) -> str:
    emoji = order_status_emoji(order["status"])
    ts    = order["created_at"][:16]
    return (
        f"{emoji} *#{order['id']}* — {order['item_name']} ×{order['quantity']}"
        f" | ₹{order['total']} | {ts} | _{order['status'].capitalize()}_"
    )
