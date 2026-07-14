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
from utils import format_order_row, admin_order_text, clear_customer_buttons
from chat import exit_chat_for_order
from rating import send_rating_request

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
        [InlineKeyboardButton("🚫 Block User",         callback_data=f"ablk:order:{order_id}")],
    ])


def _accepted_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🚚 Delivered",       callback_data=f"admin:deliver:{order_id}"),
            InlineKeyboardButton("🗑 Cancel Order",    callback_data=f"admin:cancel:{order_id}"),
        ],
        [InlineKeyboardButton("📢 Notify: Order Ready", callback_data=f"admin:notify_ready:{order_id}")],
        [InlineKeyboardButton("💬 Chat with Customer", callback_data=f"chat:start:{order_id}")],
        [InlineKeyboardButton("🚫 Block User",          callback_data=f"ablk:order:{order_id}")],
    ])


# ── Dashboard builder (shared by /admin and admin:back) ─────────────────────────

def _dashboard_text_and_kb() -> tuple[str, InlineKeyboardMarkup]:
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

    cod_label = "🔴 Disable COD" if db.is_cod_enabled() else "🟢 Enable COD"

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("⏳ View Pending",       callback_data="admin:view:pending")],
        [InlineKeyboardButton("🚚 To Be Delivered",    callback_data="admin:view:accepted")],
        [InlineKeyboardButton("📋 Today's Orders",     callback_data="admin:view:today")],
        [InlineKeyboardButton("📈 Sales Report",       callback_data="admin:report")],
        [InlineKeyboardButton(toggle_label,            callback_data="admin:toggle_kitchen")],
        [InlineKeyboardButton("🍽 Manage Menu",        callback_data="amenu:list")],
        [InlineKeyboardButton("⚡ Extra Fees",         callback_data="afee:list")],
        [InlineKeyboardButton("🎟 Coupons",            callback_data="acoup:list")],
        [InlineKeyboardButton("💳 Payment Settings",   callback_data="admin:payment_settings")],
        [InlineKeyboardButton("🚫 Block Users",        callback_data="ablk:list")],
    ])
    return text, keyboard


# ── /admin dashboard ───────────────────────────────────────────────────────────

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Unauthorised.")
        return

    text, keyboard = _dashboard_text_and_kb()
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

    if data == "admin:view:accepted":
        orders = db.get_accepted_orders()
        if not orders:
            await query.edit_message_text(
                "🚚 No orders waiting for delivery right now.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("⬅️ Back", callback_data="admin:back"),
                ]]),
            )
            return

        lines = [f"🚚 *To Be Delivered ({len(orders)})*\n"]
        buttons = []
        for o in orders:
            first    = o["first_name"] or ""
            username = f"@{o['username']}" if o["username"] else str(o["user_id"])
            lines.append(
                f"#{o['id']} — {o['item_name']} ×{o['quantity']}"
                f" | ₹{o['total']} | Room {o['room_number']} | {first} {username}"
            )
            buttons.append([
                InlineKeyboardButton(f"📢 #{o['id']} Ready",    callback_data=f"admin:notify_ready:{o['id']}"),
                InlineKeyboardButton(f"🚚 #{o['id']} Delivered", callback_data=f"admin:deliver:{o['id']}"),
            ])
        buttons.append([
            InlineKeyboardButton("🔄 Refresh", callback_data="admin:view:accepted"),
            InlineKeyboardButton("⬅️ Back",    callback_data="admin:back"),
        ])

        await query.edit_message_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(buttons),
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
        today  = db.get_today_stats()
        alltime = db.get_all_time_stats()
        text  = (
            "📈 *Sales Report*\n\n"

            "🗓 *Today*\n"
            f"  Orders     : {today['total']}\n"
            f"  Revenue    : ₹{today['revenue']}\n"
            f"  💵 Cash    : ₹{today['cash_revenue']}\n"
            f"  📲 Online  : ₹{today['online_revenue']}\n"
            f"  ⏳ Pending : {today['pending']}\n"
            f"  ✅ Done    : {today['completed']}\n"
            f"  ❌ Rejected: {today['rejected']}\n"
            f"  🏆 Top Item: {today['top_item']} ({today['top_qty']} sold)\n\n"

            "📊 *All Time*\n"
            f"  Total Orders : {alltime['total']}\n"
            f"  Total Revenue: ₹{alltime['revenue']}\n"
            f"  💵 Cash      : ₹{alltime['cash_revenue']}\n"
            f"  📲 Online    : ₹{alltime['online_revenue']}\n"
            f"  ✅ Delivered : {alltime['completed']}\n"
            f"  🏆 All-time #1: {alltime['top_item']} ({alltime['top_qty']} sold)"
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

    if data == "admin:payment_settings":
        upi_id      = db.get_upi_id()
        cod_status  = "🟢 ON" if db.is_cod_enabled() else "⚪️ OFF"
        cod_toggle  = "🔴 Disable COD" if db.is_cod_enabled() else "🟢 Enable COD"
        upi_display = f"`{upi_id}`" if upi_id else "_not set_"
        text = (
            "💳 *Payment Settings*\n\n"
            f"UPI ID: {upi_display}\n"
            f"Cash on Delivery: {cod_status}"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✏️ Change UPI ID",  callback_data="admin:change_upi")],
            [InlineKeyboardButton(cod_toggle,          callback_data="admin:toggle_cod")],
            [InlineKeyboardButton("⬅️ Back",           callback_data="admin:back")],
        ])
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode=ParseMode.MARKDOWN)
        return

    if data == "admin:toggle_cod":
        current = db.is_cod_enabled()
        db.set_cod_enabled(not current)
        new_state = "🟢 ON" if not current else "⚪️ OFF"
        cod_toggle = "🔴 Disable COD" if not current else "🟢 Enable COD"
        upi_id     = db.get_upi_id()
        upi_display = f"`{upi_id}`" if upi_id else "_not set_"
        text = (
            "💳 *Payment Settings*\n\n"
            f"UPI ID: {upi_display}\n"
            f"Cash on Delivery: {new_state}"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("✏️ Change UPI ID", callback_data="admin:change_upi")],
            [InlineKeyboardButton(cod_toggle,         callback_data="admin:toggle_cod")],
            [InlineKeyboardButton("⬅️ Back",          callback_data="admin:back")],
        ])
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode=ParseMode.MARKDOWN)
        return

    if data == "admin:change_upi":
        from admin_state import set_pending
        set_pending(query.from_user.id, "change_upi_id")
        await query.edit_message_text(
            "✏️ *Change UPI ID*\n\nType the new UPI ID (e.g. yourname@upi or phone@paytm):\n\n"
            "_Type_ `none` _to remove the UPI QR and disable UPI payments._",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="admin:payment_settings"),
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data == "admin:back":
        text, keyboard = _dashboard_text_and_kb()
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
        admin:notify_ready:<id>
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

    # ── Notify: order ready for pickup ────────────────────────────────────────
    if action == "notify_ready":
        if order["status"] != "accepted":
            await query.answer(f"Order is {order['status']}, not accepted.", show_alert=True)
            return
        try:
            await context.bot.send_message(
                chat_id    = customer_id,
                text       = (
                    f"📢 *Order #{order_id} is ready!*\n\n"
                    f"_{item_label}_\n\n"
                    "Please collect it now. 🍵"
                ),
                parse_mode = ParseMode.MARKDOWN,
            )
            await query.answer("✅ Customer notified!", show_alert=True)
        except Exception as e:
            logger.warning("Could not notify customer %s: %s", customer_id, e)
            await query.answer("⚠️ Could not reach customer.", show_alert=True)
        return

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

        # Order is done — remove any lingering "Chat with Admin"/"Reply" button
        # from the customer's side and end any live chat session for this order.
        await clear_customer_buttons(context.bot, order_id)
        exit_chat_for_order(order_id)

        # Ask for a star rating + optional comment now that delivery is done.
        await send_rating_request(context, customer_id, order_id)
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
            pattern=r"^admin:(accept|reject|deliver|cancel|notify_ready):\d+$",
        ),
        CallbackQueryHandler(
            admin_dashboard_callback,
            pattern=r"^admin:(view:|report|toggle|back|payment_settings|toggle_cod|change_upi)",
        ),
    ]
