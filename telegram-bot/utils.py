"""
utils.py — Shared formatting and validation helpers.
"""

import re
import sqlite3

from config import ROOM_NUMBER_PATTERN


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

def menu_text(menu_items: dict) -> str:
    lines = ["📋 *DROPPER Chai Wala Menu*\n"]
    for item in menu_items.values():
        lines.append(f"  {item['emoji']} {item['name']} — ₹{item['price']}")
    lines.append("\n_Room delivery only_ 🚪")
    return "\n".join(lines)


# ── Cart summary (shown to customer before confirming) ────────────────────────

def cart_summary_text(cart: list[dict], room: str, note: str,
                      extra_fees: list | None = None,
                      discount_total: int = 0, coupon_code: str = "") -> str:
    """
    cart format: [{"item_key": str, "item": {"name", "price", "emoji"}, "qty": int}]
    extra_fees  : list of sqlite3.Row/dict with "name" and "amount" (already-enabled fees)
    """
    lines = ["🧾 *Order Confirmation*\n"]
    subtotal = 0
    for entry in cart:
        item     = entry["item"]
        sub      = entry["qty"] * item["price"]
        subtotal += sub
        lines.append(
            f"  {item['emoji']} {item['name']} ×{entry['qty']} = ₹{sub}"
        )

    lines.append(f"\n💰 *Subtotal: ₹{subtotal}*")

    extra_fee_total = 0
    for fee in (extra_fees or []):
        extra_fee_total += fee["amount"]
        lines.append(f"➕ {escape_md(fee['name'])}: ₹{fee['amount']}")

    if discount_total > 0:
        code_label = f" ({escape_md(coupon_code)})" if coupon_code else ""
        lines.append(f"🎟 Coupon discount{code_label}: −₹{discount_total}")

    grand_total = max(subtotal + extra_fee_total - discount_total, 0)
    lines.append(f"\n💵 *Grand Total: ₹{grand_total}*")

    escaped_note = escape_md(note) if note else ""
    note_line    = f"📝 *Note:* {escaped_note}" if escaped_note else "📝 *Note:* _(none)_"

    lines += [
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

    money_lines = [f"💰 *Subtotal: ₹{order.get('subtotal', order['total'])}*"]
    if order.get("extra_fee_total"):
        money_lines.append(f"➕ *Extra fees: ₹{order['extra_fee_total']}*")
    if order.get("discount_total"):
        coupon = order.get("coupon_code") or ""
        label  = f" ({escape_md(coupon)})" if coupon else ""
        money_lines.append(f"🎟 *Discount{label}: −₹{order['discount_total']}*")
    money_lines.append(f"💵 *Total: ₹{order['total']}*")
    money_block = "\n".join(money_lines)

    return (
        "🛎 *NEW ORDER*\n\n"
        "👤 *Customer*\n"
        f"  Name: {full_name}\n"
        f"  Username: {username}\n"
        f"  Telegram ID: `{order['user_id']}`\n\n"
        "🛍 *Items*\n"
        f"{items_block}\n\n"
        f"{money_block}\n"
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


# ── Customer button-message tracking ────────────────────────────────────────────
# Tracks EVERY message sent to a customer for an order that carries an inline
# button (order confirmation "Chat with Admin", payment request "I've Paid" /
# "Cash on Delivery", and every admin→customer chat forward). All of them must
# be cleared once the order is delivered or the chat ends, not just the most
# recent one — otherwise stale buttons (e.g. "Chat with Admin") stay clickable
# on earlier messages in the conversation history.

from state_store import get_state, set_state, delete_state

_BUTTON_NAMESPACE = "customer_button_msgs"


def remember_customer_button_msg(order_id: int, chat_id: int, message_id: int) -> None:
    entries = get_state(_BUTTON_NAMESPACE, order_id, [])
    entries.append([chat_id, message_id])
    set_state(_BUTTON_NAMESPACE, order_id, entries)


async def clear_customer_buttons(bot, order_id: int) -> None:
    """Remove the inline keyboard from every tracked button message sent to the customer."""
    entries = get_state(_BUTTON_NAMESPACE, order_id, [])
    delete_state(_BUTTON_NAMESPACE, order_id)
    for chat_id, message_id in entries:
        try:
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)
        except Exception:
            pass
