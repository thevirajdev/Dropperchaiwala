"""
chat.py — Two-way chat between admin and customer, tied to an order.

Session state is kept in memory (lost on bot restart, which is fine —
conversations are ephemeral and the bot restart is rare during service hours).

Callback naming convention (unambiguous)
─────────────────────────────────────────
  chat:start:<id>           → admin initiates from order notification
  chat:reply_to_admin:<id>  → customer presses "Reply" (sends message TO admin)
  chat:reply_to_customer:<id> → admin presses "Reply" (sends message TO customer)
  chat:stop                 → ADMIN ONLY — ends the chat and clears both sides.
                               Customers never see an "End Chat" button.
"""

import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from config import ADMIN_ID
from utils import escape_mdv2, remember_customer_button_msg, clear_customer_buttons

logger = logging.getLogger(__name__)

# ── Session store ──────────────────────────────────────────────────────────────
# { user_id: {"order_id": int, "partner_id": int, "role": "admin" | "customer"} }
_sessions: dict[int, dict] = {}


def enter_chat(user_id: int, order_id: int, partner_id: int, role: str) -> None:
    _sessions[user_id] = {
        "order_id":   order_id,
        "partner_id": partner_id,
        "role":       role,
    }


def exit_chat(user_id: int) -> None:
    _sessions.pop(user_id, None)


def exit_chat_for_order(order_id: int) -> None:
    """Clear ALL sessions linked to a given order (both sides)."""
    to_remove = [uid for uid, s in _sessions.items() if s["order_id"] == order_id]
    for uid in to_remove:
        _sessions.pop(uid, None)


def get_session(user_id: int) -> dict | None:
    return _sessions.get(user_id)


def is_in_chat(user_id: int) -> bool:
    return user_id in _sessions


# ── Reply-button helpers ───────────────────────────────────────────────────────
# "End Chat" is an admin-only action — customers never see that button, only
# a plain "Reply" button so they can keep talking until the admin ends it.

def _customer_reply_kb(order_id: int) -> InlineKeyboardMarkup:
    """Keyboard sent WITH messages that the customer receives (so they can reply to admin)."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("↩️ Reply", callback_data=f"chat:reply_to_admin:{order_id}"),
    ]])


def _admin_reply_kb(order_id: int) -> InlineKeyboardMarkup:
    """Keyboard sent WITH messages that the admin receives (so they can reply to customer)."""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("↩️ Reply",    callback_data=f"chat:reply_to_customer:{order_id}"),
        InlineKeyboardButton("🔚 End Chat", callback_data="chat:stop"),
    ]])


# ── Core: forward a text message ───────────────────────────────────────────────

async def forward_chat_message(update: Update, context) -> None:
    """
    Called by the global group-1 MessageHandler when user is in chat mode.
    Forwards the text to the partner with the correct reply keyboard.
    """
    user_id = update.effective_user.id
    session = get_session(user_id)
    if not session:
        return

    order_id   = session["order_id"]
    partner_id = session["partner_id"]
    role       = session["role"]          # "admin" or "customer"
    text       = update.message.text or ""

    # Escape ALL MarkdownV2 special chars in user text
    safe_text = escape_mdv2(text)

    if role == "admin":
        # Admin → Customer: plain Reply button only (no End Chat — admin-only action)
        header   = f"💬 *Admin* \\(Order \\#{order_id}\\):"
        reply_kb = _customer_reply_kb(order_id)
        ack_kb   = InlineKeyboardMarkup([[
            InlineKeyboardButton("↩️ Reply Again", callback_data=f"chat:reply_to_customer:{order_id}"),
            InlineKeyboardButton("🔚 End Chat",    callback_data="chat:stop"),
        ]])
    else:
        # Customer → Admin: reply button lets admin send back to customer
        header   = f"💬 *Customer* \\(Order \\#{order_id}\\):"
        reply_kb = _admin_reply_kb(order_id)
        ack_kb   = InlineKeyboardMarkup([[
            InlineKeyboardButton("↩️ Reply Again", callback_data=f"chat:reply_to_admin:{order_id}"),
        ]])

    forward_text = f"{header}\n\n_{safe_text}_"

    try:
        sent = await context.bot.send_message(
            chat_id      = partner_id,
            text         = forward_text,
            reply_markup = reply_kb,
            parse_mode   = "MarkdownV2",
        )
    except Exception as e:
        logger.error("Chat forward failed (user=%s → partner=%s): %s", user_id, partner_id, e)
        await update.message.reply_text(
            "⚠️ Could not deliver your message. "
            "The other party may need to start the bot first."
        )
        return

    if role == "admin":
        # Track this as the customer's latest button message so admin can
        # strip the Reply button when they end the chat or deliver the order.
        remember_customer_button_msg(order_id, partner_id, sent.message_id)

    await update.message.reply_text("✅ Message sent.", reply_markup=ack_kb)


# ── Callback handler ───────────────────────────────────────────────────────────

async def handle_chat_callback(update: Update, context) -> None:
    """
    Dispatches chat:* callback buttons.

    chat:start:<id>              → admin opens chat from order notification
    chat:reply_to_admin:<id>     → customer wants to reply (verify ownership)
    chat:reply_to_customer:<id>  → admin wants to reply (verify admin)
    chat:stop                    → ADMIN ONLY; clears BOTH sides for the order
    """
    query = update.callback_query
    await query.answer()
    data    = query.data
    user_id = query.from_user.id

    # ── Stop (admin only) ────────────────────────────────────────────────────────
    if data == "chat:stop":
        if user_id != ADMIN_ID:
            await query.answer("⛔ Only the admin can end this chat.", show_alert=True)
            return

        session     = get_session(user_id)
        order_id    = session["order_id"]   if session else None
        customer_id = session["partner_id"] if session else None

        if session:
            exit_chat_for_order(session["order_id"])
        else:
            exit_chat(user_id)

        await query.message.reply_text("🔚 Chat ended.")

        if order_id and customer_id:
            await clear_customer_buttons(context.bot, order_id)
            try:
                await context.bot.send_message(
                    chat_id = customer_id,
                    text    = "🔚 The admin has ended this chat.",
                )
            except Exception as e:
                logger.warning("Could not notify customer %s of chat end: %s", customer_id, e)
        return

    parts    = data.split(":")
    action   = parts[1]      # start | reply_to_admin | reply_to_customer
    order_id = int(parts[2])

    import database as db
    order = db.get_order(order_id)
    if not order:
        await query.message.reply_text("⚠️ Order not found.")
        return

    customer_id = order["user_id"]

    # ── Admin starts chat ──────────────────────────────────────────────────────
    if action == "start":
        if user_id != ADMIN_ID:
            await query.answer("⛔ Admin only.", show_alert=True)
            return
        enter_chat(ADMIN_ID, order_id, customer_id, "admin")
        await query.message.reply_text(
            f"💬 *Chat started for Order #{order_id}*\n\n"
            "Type your message and it will be delivered to the customer.\n"
            "Press *End Chat* when done.",
            parse_mode="Markdown",
        )
        return

    # ── Customer replies to admin ──────────────────────────────────────────────
    if action == "reply_to_admin":
        # Verify caller is the order's customer (not an arbitrary user)
        if user_id != customer_id:
            await query.answer("⛔ Not your order.", show_alert=True)
            return
        enter_chat(user_id, order_id, ADMIN_ID, "customer")
        await query.message.reply_text(
            f"💬 *Replying to Order #{order_id}*\n\nType your message:",
            parse_mode="Markdown",
        )
        return

    # ── Admin replies to customer ──────────────────────────────────────────────
    if action == "reply_to_customer":
        if user_id != ADMIN_ID:
            await query.answer("⛔ Admin only.", show_alert=True)
            return
        enter_chat(ADMIN_ID, order_id, customer_id, "admin")
        await query.message.reply_text(
            f"💬 *Replying to Order #{order_id}*\n\nType your message:",
            parse_mode="Markdown",
        )
        return
