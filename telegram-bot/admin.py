"""
admin.py — Admin commands, dashboard, and order management callbacks.

Only ADMIN_ID can use these features.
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
from utils import format_order_row

logger = logging.getLogger(__name__)


# ── Guard ──────────────────────────────────────────────────────────────────────

def _is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


# ── /admin dashboard ───────────────────────────────────────────────────────────

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Unauthorised.")
        return

    stats = db.get_today_stats()
    kitchen_status = "🟢 OPEN" if db.is_kitchen_open() else "🔴 CLOSED"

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

    toggle_label = "🔴 Close Kitchen" if db.is_kitchen_open() else "🟢 Open Kitchen"

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏳ View Pending",       callback_data="admin:view:pending")],
        [InlineKeyboardButton("📋 Today's Orders",     callback_data="admin:view:today")],
        [InlineKeyboardButton("📈 Sales Report",       callback_data="admin:report")],
        [InlineKeyboardButton(toggle_label,            callback_data="admin:toggle_kitchen")],
    ])

    await update.message.reply_text(
        text,
        reply_markup=keyboard,
        parse_mode=ParseMode.MARKDOWN,
    )


# ── Dashboard button callbacks ─────────────────────────────────────────────────

async def admin_dashboard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Not authorised.", show_alert=True)
        return

    await query.answer()
    data = query.data

    # ── View pending orders ────────────────────────────────────────────────────
    if data == "admin:view:pending":
        orders = db.get_pending_orders()
        if not orders:
            text = "📭 No pending orders right now."
        else:
            lines = [f"⏳ *Pending Orders ({len(orders)})*\n"]
            for o in orders:
                first = o["first_name"] or ""
                username = f"@{o['username']}" if o["username"] else str(o["user_id"])
                lines.append(
                    f"#{o['id']} — {o['item_name']} ×{o['quantity']} "
                    f"| ₹{o['total']} | Room {o['room_number']} | {first} {username}"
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

    # ── View today's orders ────────────────────────────────────────────────────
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

    # ── Sales report ───────────────────────────────────────────────────────────
    if data == "admin:report":
        stats = db.get_today_stats()
        text = (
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

    # ── Toggle kitchen open/closed ─────────────────────────────────────────────
    if data == "admin:toggle_kitchen":
        current = db.is_kitchen_open()
        db.set_kitchen_open(not current)
        new_state = "🟢 OPEN" if not current else "🔴 CLOSED"
        await query.edit_message_text(
            f"Kitchen is now *{new_state}*.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ── Back button ────────────────────────────────────────────────────────────
    if data == "admin:back":
        stats = db.get_today_stats()
        kitchen_status = "🟢 OPEN" if db.is_kitchen_open() else "🔴 CLOSED"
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
        toggle_label = "🔴 Close Kitchen" if db.is_kitchen_open() else "🟢 Open Kitchen"
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("⏳ View Pending",   callback_data="admin:view:pending")],
            [InlineKeyboardButton("📋 Today's Orders", callback_data="admin:view:today")],
            [InlineKeyboardButton("📈 Sales Report",   callback_data="admin:report")],
            [InlineKeyboardButton(toggle_label,        callback_data="admin:toggle_kitchen")],
        ])
        await query.edit_message_text(
            text,
            reply_markup=keyboard,
            parse_mode=ParseMode.MARKDOWN,
        )
        return


# ── Order action callbacks (Accept / Reject / Delivered) ──────────────────────

async def admin_order_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles callback_data patterns:
        admin:accept:<order_id>
        admin:reject:<order_id>
        admin:deliver:<order_id>
    """
    query = update.callback_query

    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Not authorised.", show_alert=True)
        return

    await query.answer()

    _, action, order_id_str = query.data.split(":")
    order_id = int(order_id_str)
    order = db.get_order(order_id)

    if not order:
        await query.edit_message_text("⚠️ Order not found.")
        return

    customer_id = order["user_id"]
    item_label  = f"{order['item_name']} ×{order['quantity']} (Room {order['room_number']})"

    # ── Accept ─────────────────────────────────────────────────────────────────
    if action == "accept":
        if order["status"] != "pending":
            await query.answer(f"Order is already {order['status']}.", show_alert=True)
            return
        db.update_order_status(order_id, "accepted")
        await query.edit_message_text(
            query.message.text + "\n\n✅ *ACCEPTED* by admin.",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    f"✅ *Your order has been accepted!*\n\n"
                    f"_{item_label}_\n\n"
                    "Estimated delivery: *10–15 minutes*. 🛵"
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)

    # ── Reject ─────────────────────────────────────────────────────────────────
    elif action == "reject":
        if order["status"] not in ("pending", "accepted"):
            await query.answer(f"Order is already {order['status']}.", show_alert=True)
            return
        db.update_order_status(order_id, "rejected")
        await query.edit_message_text(
            query.message.text + "\n\n❌ *REJECTED* by admin.",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    "❌ *Sorry!*\n\n"
                    f"Your order _{item_label}_ has been *rejected*.\n\n"
                    "Please try again later or contact the kitchen. 🙏"
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)

    # ── Delivered ──────────────────────────────────────────────────────────────
    elif action == "deliver":
        if order["status"] != "accepted":
            await query.answer(
                "Order must be accepted before marking as delivered.", show_alert=True
            )
            return
        db.update_order_status(order_id, "delivered")
        await query.edit_message_text(
            query.message.text + "\n\n🚚 *DELIVERED* by admin.",
            parse_mode=ParseMode.MARKDOWN,
        )
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    "🎉 *Your order has been delivered!*\n\n"
                    f"_{item_label}_\n\n"
                    "Thanks for ordering from *DROPPER Chai Wala* ❤️\n"
                    "Type /start to order again."
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)


# ── Handler list (imported by bot.py) ─────────────────────────────────────────

def get_admin_handlers():
    return [
        CommandHandler("admin", admin_command),
        CallbackQueryHandler(admin_order_action,    pattern=r"^admin:(accept|reject|deliver):\d+$"),
        CallbackQueryHandler(admin_dashboard_callback, pattern=r"^admin:(view:|report|toggle|back)"),
    ]
