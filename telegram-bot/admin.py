"""
admin.py — Admin commands, dashboard, and order management callbacks.

Only ADMIN_ID can use these features.

Order notification keyboard lifecycle
──────────────────────────────────────
  NEW (pending)  → [✅ Accept | ❌ Reject]  [💬 Chat with Customer]
  After accept   → [🚚 Delivered | 🗑 Cancel Order]  [💬 Chat with Customer]
  After deliver  → (terminal — no buttons)
  After reject   → (terminal — no buttons)
  After cancel   → (terminal — no buttons)
"""

import logging
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
)
from telegram.ext import (
    ContextTypes, CommandHandler, CallbackQueryHandler,
)
from telegram.constants import ParseMode

import database as db
from config import ADMIN_ID
from utils import format_order_row, admin_order_text

logger = logging.getLogger(__name__)


# ── Guard ──────────────────────────────────────────────────────────────────────

def _is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


# ── Keyboard builders ──────────────────────────────────────────────────────────

def _pending_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Accept",         callback_data=f"admin:accept:{order_id}"),
            InlineKeyboardButton("❌ Reject",         callback_data=f"admin:reject:{order_id}"),
        ],
        [InlineKeyboardButton("💬 Chat with Customer", callback_data=f"chat:start:{order_id}")],
    ])


def _accepted_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🚚 Delivered",       callback_data=f"admin:deliver:{order_id}"),
            InlineKeyboardButton("🗑 Cancel Order",    callback_data=f"admin:cancel:{order_id}"),
        ],
        [InlineKeyboardButton("💬 Chat with Customer", callback_data=f"chat:start:{order_id}")],
    ])


# ── /admin dashboard ───────────────────────────────────────────────────────────

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Unauthorised.")
        return

    stats          = db.get_today_stats()
    kitchen_status = "🟢 OPEN" if db.is_kitchen_open() else "🔴 CLOSED"
    toggle_label   = "🔴 Close Kitchen" if db.is_kitchen_open() else "🟢 Open Kitchen"

    text = (
        "🎛 *Admin Dashboard*\n\n"
        f"Kitchen: {kitchen_status}\n\n"
        "📊 *Today's Summary*\n"
        f"  Total Orders   : {stats['total']}\n"
        f"  Revenue        : ₹{stats['revenue']}\n"
        f"  ⏳ Pending      : {stats['pending']}\n"
        f"  ✅ Completed    : {stats['completed']}\n"
        f"  ❌ Rejected     : {stats['rejected']}\n"
        f"  🏆 Top Item     : {stats['top_item']} ({stats['top_qty']} sold)"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏳ View Pending",       callback_data="admin:view:pending")],
        [InlineKeyboardButton("📋 Today's Orders",     callback_data="admin:view:today")],
        [InlineKeyboardButton("📈 Sales Report",       callback_data="admin:report")],
        [InlineKeyboardButton(toggle_label,            callback_data="admin:toggle_kitchen")],
    ])

    await update.message.reply_text(text, reply_markup=keyboard, parse_mode=ParseMode.MARKDOWN)


# ── Dashboard callbacks ────────────────────────────────────────────────────────

async def admin_dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Not authorised.", show_alert=True)
        return

    await query.answer()
    data = query.data

    if data == "admin:view:pending":
        orders = db.get_pending_orders()
        if not orders:
            text = "📭 No pending orders right now."
        else:
            lines = [f"⏳ *Pending Orders ({len(orders)})*\n"]
            for o in orders:
                first    = o["first_name"] or ""
                username = f"@{o['username']}" if o["username"] else str(o["user_id"])
                lines.append(
                    f"#{o['id']} — {o['item_name']} ×{o['quantity']}"
                    f" | ₹{o['total']} | Room {o['room_number']} | {first} {username}"
                )
            text = "\n".join(lines)

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔄 Refresh", callback_data="admin:view:pending"),
                InlineKeyboardButton("⬅️ Back",    callback_data="admin:back"),
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data == "admin:view:today":
        orders = db.get_today_orders()
        if not orders:
            text = "📭 No orders today."
        else:
            lines = [f"📋 *Today's Orders ({len(orders)})*\n"]
            for o in orders:
                lines.append(format_order_row(o))
            text = "\n".join(lines)

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔄 Refresh", callback_data="admin:view:today"),
                InlineKeyboardButton("⬅️ Back",    callback_data="admin:back"),
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data == "admin:report":
        stats = db.get_today_stats()
        text  = (
            "📈 *Daily Sales Report*\n\n"
            f"📦 Orders Today   : {stats['total']}\n"
            f"💰 Revenue        : ₹{stats['revenue']}\n"
            f"🏆 Most Ordered   : {stats['top_item']} ({stats['top_qty']} sold)\n"
            f"⏳ Pending        : {stats['pending']}\n"
            f"✅ Completed      : {stats['completed']}\n"
            f"❌ Rejected       : {stats['rejected']}"
        )
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="admin:back")
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data == "admin:toggle_kitchen":
        current   = db.is_kitchen_open()
        db.set_kitchen_open(not current)
        new_state = "🟢 OPEN" if not current else "🔴 CLOSED"
        await query.edit_message_text(
            f"Kitchen is now *{new_state}*.", parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data == "admin:back":
        stats          = db.get_today_stats()
        kitchen_status = "🟢 OPEN" if db.is_kitchen_open() else "🔴 CLOSED"
        toggle_label   = "🔴 Close Kitchen" if db.is_kitchen_open() else "🟢 Open Kitchen"
        text = (
            "🎛 *Admin Dashboard*\n\n"
            f"Kitchen: {kitchen_status}\n\n"
            "📊 *Today's Summary*\n"
            f"  Total Orders   : {stats['total']}\n"
            f"  Revenue        : ₹{stats['revenue']}\n"
            f"  ⏳ Pending      : {stats['pending']}\n"
            f"  ✅ Completed    : {stats['completed']}\n"
            f"  ❌ Rejected     : {stats['rejected']}\n"
            f"  🏆 Top Item     : {stats['top_item']} ({stats['top_qty']} sold)"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("⏳ View Pending",   callback_data="admin:view:pending")],
            [InlineKeyboardButton("📋 Today's Orders", callback_data="admin:view:today")],
            [InlineKeyboardButton("📈 Sales Report",   callback_data="admin:report")],
            [InlineKeyboardButton(toggle_label,        callback_data="admin:toggle_kitchen")],
        ])
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode=ParseMode.MARKDOWN)
        return


# ── Order action callbacks ─────────────────────────────────────────────────────

async def admin_order_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles:
        admin:accept:<id>
        admin:reject:<id>
        admin:deliver:<id>
        admin:cancel:<id>
    """
    query = update.callback_query

    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Not authorised.", show_alert=True)
        return

    await query.answer()

    parts    = query.data.split(":")
    action   = parts[1]
    order_id = int(parts[2])
    order    = db.get_order(order_id)

    if not order:
        await query.edit_message_text("⚠️ Order not found.")
        return

    customer_id = order["user_id"]
    # Build a concise label for customer messages
    order_items = db.get_order_items(order_id)
    if len(order_items) == 1:
        item_label = f"{order['item_name']} ×{order['quantity']} (Room {order['room_number']})"
    else:
        item_label = f"Order #{order_id} ({len(order_items)} items, Room {order['room_number']})"

    original_text = query.message.text or ""

    # ── Accept ─────────────────────────────────────────────────────────────────
    if action == "accept":
        if order["status"] != "pending":
            await query.answer(f"Order is already {order['status']}.", show_alert=True)
            return

        db.update_order_status(order_id, "accepted")

        await query.edit_message_text(
            original_text + "\n\n✅ *ACCEPTED*",
            reply_markup=_accepted_kb(order_id),
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    f"✅ *Order #{order_id} Accepted!*\n\n"
                    f"_{item_label}_\n\n"
                    "Estimated delivery: *10–15 minutes* 🛵"
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)
        return

    # ── Reject ─────────────────────────────────────────────────────────────────
    if action == "reject":
        if order["status"] not in ("pending", "accepted"):
            await query.answer(f"Order is already {order['status']}.", show_alert=True)
            return

        db.update_order_status(order_id, "rejected")

        await query.edit_message_text(
            original_text + "\n\n❌ *REJECTED*",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    f"❌ *Order #{order_id} Rejected*\n\n"
                    f"_{item_label}_\n\n"
                    "Sorry, we couldn't process your order. Please try again later. 🙏"
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)
        return

    # ── Deliver ────────────────────────────────────────────────────────────────
    if action == "deliver":
        if order["status"] != "accepted":
            await query.answer(
                "Order must be accepted before marking as delivered.", show_alert=True
            )
            return

        db.update_order_status(order_id, "delivered")

        await query.edit_message_text(
            original_text + "\n\n🚚 *DELIVERED*",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    f"🎉 *Order #{order_id} Delivered!*\n\n"
                    f"_{item_label}_\n\n"
                    "Thanks for ordering from *DROPPER Chai Wala* ❤️\n"
                    "Type /start to order again."
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)
        return

    # ── Cancel (after accept) ──────────────────────────────────────────────────
    if action == "cancel":
        if order["status"] not in ("pending", "accepted"):
            await query.answer(f"Order is already {order['status']}.", show_alert=True)
            return

        db.update_order_status(order_id, "cancelled")

        await query.edit_message_text(
            original_text + "\n\n🗑 *CANCELLED by admin*",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    f"🗑 *Order #{order_id} Cancelled*\n\n"
                    f"_{item_label}_\n\n"
                    "Sorry, your order was cancelled by the kitchen.\n"
                    "Please try again or contact us. 🙏"
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)
        return


# ── /clearorders  (admin only) ─────────────────────────────────────────────────

async def clear_stuck_orders(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cancel every pending/accepted order. Use when old orders block new ones."""
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Unauthorised.")
        return
    count = db.cancel_all_active_orders()
    await update.message.reply_text(
        f"🗑 *{count} stuck order(s) cleared.*\n\n"
        "All previously pending/accepted orders are now marked cancelled.",
        parse_mode=ParseMode.MARKDOWN,
    )


# ── Handler list ───────────────────────────────────────────────────────────────

def get_admin_handlers():
    return [
        CommandHandler("admin",        admin_command),
        CommandHandler("clearorders",  clear_stuck_orders),
        CallbackQueryHandler(
            admin_order_action,
            pattern=r"^admin:(accept|reject|deliver|cancel):\d+$",
        ),
        CallbackQueryHandler(
            admin_dashboard_callback,
            pattern=r"^admin:(view:|report|toggle|back)",
        ),
    ]
