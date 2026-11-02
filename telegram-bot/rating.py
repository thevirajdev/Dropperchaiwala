"""
rating.py — Post-delivery star rating + optional comment.

Flow
────
  1. Right after an order is marked "Delivered", `send_rating_request()` sends
     the customer a message with 5 star buttons (1★ … 5★).
  2. Tapping a star saves it immediately (`db.add_rating`) and edits the
     message to ask for an optional text comment, with a "Skip" button.
  3. If the customer types a comment next, `handle_rating_comment_text()`
     (dispatched only when the customer has a pending rating step — see
     `has_pending_comment`) saves it and thanks them.
  4. Tapping "Skip" just closes out the flow.

This mirrors the admin_state.py pending-step pattern, but scoped to any
customer (not just the admin), so it's a separate tiny in-memory store.
"""

import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import database as db
from utils import escape_md

logger = logging.getLogger(__name__)

# user_id -> order_id currently awaiting a free-text comment
from state_store import get_state, set_state, delete_state

_PENDING_NAMESPACE = "rating_pending"


def has_pending_comment(user_id: int) -> bool:
    return get_state(_PENDING_NAMESPACE, user_id) is not None


def _stars_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("⭐" * n, callback_data=f"rate:star:{order_id}:{n}")
        for n in range(1, 6)
    ]])


async def send_rating_request(context: ContextTypes.DEFAULT_TYPE, customer_id: int, order_id: int) -> None:
    try:
        await context.bot.send_message(
            chat_id      = customer_id,
            text         = f"🌟 *How was your order #{order_id}?*\n\nTap a rating below:",
            reply_markup = _stars_kb(order_id),
            parse_mode   = "Markdown",
        )
    except Exception as e:
        logger.warning("Could not send rating request to %s: %s", customer_id, e)


async def handle_rating_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles:
        rate:star:<order_id>:<1-5>
        rate:skip:<order_id>
    """
    query   = update.callback_query
    user_id = query.from_user.id
    data    = query.data
    parts   = data.split(":")

    order = db.get_order(int(parts[2]))
    if not order or order["user_id"] != user_id:
        await query.answer("⚠️ Not your order.", show_alert=True)
        return

    order_id = order["id"]

    if parts[1] == "star":
        stars = int(parts[3])
        db.add_rating(order_id, user_id, stars)
        set_state(_PENDING_NAMESPACE, user_id, order_id)
        await query.answer("Thanks for rating! 🙏")
        await query.edit_message_text(
            f"{'⭐' * stars} — thanks for rating order #{order_id}!\n\n"
            "Want to add a comment? Just type it below, or tap Skip.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⏭ Skip", callback_data=f"rate:skip:{order_id}"),
            ]]),
        )
        return

    if parts[1] == "skip":
        get_state(_PENDING_NAMESPACE, user_id) and delete_state(_PENDING_NAMESPACE, user_id)
        await query.answer()
        await query.edit_message_text(query.message.text + "\n\n✅ Done — thanks again!")
        return


async def handle_rating_comment_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Registered only for users with a pending rating comment step (see bot.py)."""
    user_id = update.effective_user.id
    order_id = get_state(_PENDING_NAMESPACE, user_id)
    if order_id is not None:
        delete_state(_PENDING_NAMESPACE, user_id)
    if order_id is None:
        return
    comment = (update.message.text or "").strip()
    db.set_rating_comment(order_id, comment)
    await update.message.reply_text(
        f"📝 Comment saved for order #{order_id}. Thank you! ❤️"
    )
    # Let the admin see feedback too
    try:
        from config import ADMIN_ID
        rating = db.get_rating(order_id)
        stars  = rating["stars"] if rating else 0
        await context.bot.send_message(
            chat_id    = ADMIN_ID,
            text       = (
                f"🌟 *New feedback — Order #{order_id}*\n"
                f"{'⭐' * stars}\n"
                f"💬 {escape_md(comment)}"
            ),
            parse_mode = "Markdown",
        )
    except Exception as e:
        logger.warning("Could not forward rating comment to admin: %s", e)
