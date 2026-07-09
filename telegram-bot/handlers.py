"""
handlers.py — User-facing ConversationHandler and supporting callbacks.

Conversation states
───────────────────
  MENU          : main menu shown after /start
  SELECT_PRODUCT: picking an item
  SELECT_QTY    : picking quantity
  ENTER_ROOM    : typing room number
  ENTER_NOTE    : typing optional special note
  CONFIRM       : reviewing & confirming order
"""

import logging
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
)
from telegram.ext import (
    ContextTypes, ConversationHandler,
    CommandHandler, CallbackQueryHandler, MessageHandler, filters,
)
from telegram.constants import ParseMode

import database as db
from config import MENU_ITEMS, QUANTITY_OPTIONS, MAX_ACTIVE_ORDERS_PER_USER
from utils import (
    is_valid_room, menu_text, order_summary_text,
    admin_order_text, format_order_row,
)

logger = logging.getLogger(__name__)

# ── Conversation states ────────────────────────────────────────────────────────
MENU, SELECT_PRODUCT, SELECT_QTY, ENTER_ROOM, ENTER_NOTE, CONFIRM = range(6)

# ── Callback data prefixes ─────────────────────────────────────────────────────
CB_MENU_ORDER       = "menu:order"
CB_MENU_MENU        = "menu:menu"
CB_MENU_ORDERS      = "menu:myorders"
CB_MENU_HELP        = "menu:help"
CB_MENU_REPEAT      = "menu:repeat"
CB_MENU_FAVORITES   = "menu:favorites"
CB_PRODUCT_PFX      = "prod:"
CB_QTY_PFX          = "qty:"
CB_NOTE_SKIP        = "note:skip"
CB_CONFIRM_YES      = "confirm:yes"
CB_CONFIRM_NO       = "confirm:no"
CB_FAV_ADD_PFX      = "fav:add:"
CB_FAV_REMOVE_PFX   = "fav:rm:"
CB_FAV_ORDER_PFX    = "fav:order:"


# ── Welcome / main menu ────────────────────────────────────────────────────────

def _main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 Order Now",    callback_data=CB_MENU_ORDER)],
        [InlineKeyboardButton("📋 Menu",         callback_data=CB_MENU_MENU),
         InlineKeyboardButton("📜 My Orders",    callback_data=CB_MENU_ORDERS)],
        [InlineKeyboardButton("🔁 Repeat Last",  callback_data=CB_MENU_REPEAT),
         InlineKeyboardButton("⭐ Favorites",    callback_data=CB_MENU_FAVORITES)],
        [InlineKeyboardButton("❓ Help",         callback_data=CB_MENU_HELP)],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry point — register user, check kitchen, show main menu."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)

    if not db.is_kitchen_open():
        await update.message.reply_text(
            "🚫 *Sorry!*\n\nKitchen is currently *closed*.\nPlease order later. 🙏",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ConversationHandler.END

    text = (
        "☕ *Welcome to DROPPER Chai Wala!*\n"
        "_Room Delivery Only_ 🚪\n\n"
        "What would you like to do?"
    )
    if update.message:
        await update.message.reply_text(
            text,
            reply_markup=_main_menu_keyboard(),
            parse_mode=ParseMode.MARKDOWN,
        )
    else:
        query = update.callback_query
        await query.answer()
        await query.edit_message_text(
            text,
            reply_markup=_main_menu_keyboard(),
            parse_mode=ParseMode.MARKDOWN,
        )
    return MENU


# ── Main menu button handlers ──────────────────────────────────────────────────

async def _handle_menu_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == CB_MENU_MENU:
        await query.edit_message_text(
            menu_text(),
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back:main")
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return MENU

    if data == CB_MENU_HELP:
        help_txt = (
            "🆘 *Help*\n\n"
            "• Use *Order Now* to place a new order.\n"
            "• Only *room delivery* is available.\n"
            "• You may have *1 active order* at a time.\n"
            "• Use *Repeat Last* to quickly reorder.\n"
            "• Save items with *⭐ Favorites*.\n\n"
            "_Contact the admin if you have any issues._"
        )
        await query.edit_message_text(
            help_txt,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back:main")
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return MENU

    if data == CB_MENU_ORDERS:
        orders = db.get_user_orders(query.from_user.id)
        if not orders:
            text = "📭 You have no orders yet."
        else:
            lines = ["📜 *Your Recent Orders*\n"]
            for o in orders:
                lines.append(format_order_row(o))
            text = "\n".join(lines)
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back:main")
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return MENU

    if data == "back:main":
        return await start(update, context)

    if data == CB_MENU_ORDER:
        return await _show_product_list(update, context)

    if data == CB_MENU_REPEAT:
        return await _repeat_last_order(update, context)

    if data == CB_MENU_FAVORITES:
        return await _show_favorites(update, context)

    return MENU


# ── Order flow: Step 1 — select product ───────────────────────────────────────

async def _show_product_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id

    if db.count_active_orders(user_id) >= MAX_ACTIVE_ORDERS_PER_USER:
        query = update.callback_query
        await query.edit_message_text(
            "⚠️ You already have an active order.\n"
            "Please wait until it is delivered or cancelled before placing a new one.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back:main")
            ]]),
        )
        return MENU

    buttons = [
        [InlineKeyboardButton(
            f"{v['emoji']} {v['name']} — ₹{v['price']}",
            callback_data=f"{CB_PRODUCT_PFX}{k}",
        )]
        for k, v in MENU_ITEMS.items()
    ]
    buttons.append([InlineKeyboardButton("❌ Cancel", callback_data="back:main")])

    query = update.callback_query
    await query.edit_message_text(
        "🛍 *Select an item:*",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_PRODUCT


async def handle_product_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    key = query.data.removeprefix(CB_PRODUCT_PFX)

    if key not in MENU_ITEMS:
        return SELECT_PRODUCT

    item = MENU_ITEMS[key]
    context.user_data["order"] = {"item_key": key, "item": item}

    buttons = [
        [InlineKeyboardButton(str(q), callback_data=f"{CB_QTY_PFX}{q}")]
        for q in QUANTITY_OPTIONS
    ]
    buttons.append([InlineKeyboardButton("❌ Cancel", callback_data="back:main")])

    await query.edit_message_text(
        f"🔢 *How many {item['name']}?*",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_QTY


# ── Order flow: Step 2 — select quantity ──────────────────────────────────────

async def handle_qty_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    qty = int(query.data.removeprefix(CB_QTY_PFX))
    context.user_data["order"]["qty"] = qty

    await query.edit_message_text(
        "🏠 *Please type your room number:*\n_(e.g. 309C, G05, 101A)_",
        parse_mode=ParseMode.MARKDOWN,
    )
    return ENTER_ROOM


# ── Order flow: Step 3 — room number ─────────────────────────────────────────

async def handle_room_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    room = update.message.text.strip()

    if not is_valid_room(room):
        await update.message.reply_text(
            "⚠️ *Invalid room number.*\n"
            "Please use 2–6 alphanumeric characters (e.g. 309C, G05).",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ENTER_ROOM

    context.user_data["order"]["room"] = room.upper()

    await update.message.reply_text(
        "📝 *Any special note?* _(e.g. Less sugar, Extra hot)_\n\n"
        "Type your note or press *Skip* below.",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("⏭ Skip", callback_data=CB_NOTE_SKIP)
        ]]),
        parse_mode=ParseMode.MARKDOWN,
    )
    return ENTER_NOTE


# ── Order flow: Step 4 — special note ────────────────────────────────────────

async def handle_note_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["order"]["note"] = update.message.text.strip()
    return await _show_confirmation(update, context)


async def handle_note_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["order"]["note"] = ""
    return await _show_confirmation(update, context)


# ── Order flow: Step 5 — confirmation ────────────────────────────────────────

async def _show_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    order = context.user_data["order"]
    item  = order["item"]
    text  = order_summary_text(
        item_name   = item["name"],
        quantity    = order["qty"],
        price_each  = item["price"],
        room        = order["room"],
        note        = order["note"],
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Confirm Order", callback_data=CB_CONFIRM_YES)],
        [InlineKeyboardButton("❌ Cancel",        callback_data=CB_CONFIRM_NO)],
    ])

    if update.callback_query:
        await update.callback_query.edit_message_text(
            text, reply_markup=keyboard, parse_mode=ParseMode.MARKDOWN,
        )
    else:
        await update.message.reply_text(
            text, reply_markup=keyboard, parse_mode=ParseMode.MARKDOWN,
        )
    return CONFIRM


async def handle_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == CB_CONFIRM_NO:
        context.user_data.pop("order", None)
        await query.edit_message_text(
            "❌ Order cancelled. Use /start to go back to the menu."
        )
        return ConversationHandler.END

    # ── Final safety checks (re-validate at commit time) ──────────────────────
    user = query.from_user

    if not db.is_kitchen_open():
        context.user_data.pop("order", None)
        await query.edit_message_text(
            "🚫 *Sorry!* The kitchen closed while you were ordering.\n"
            "Please try again later.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ConversationHandler.END

    if db.count_active_orders(user.id) >= MAX_ACTIVE_ORDERS_PER_USER:
        context.user_data.pop("order", None)
        await query.edit_message_text(
            "⚠️ You already have an active order.\n"
            "Wait until it's delivered before placing a new one."
        )
        return ConversationHandler.END

    # ── Place the order ────────────────────────────────────────────────────────
    order_data = context.user_data.get("order")
    if not order_data:
        await query.edit_message_text("Something went wrong. Please /start again.")
        return ConversationHandler.END

    item = order_data["item"]

    try:
        order_id = db.create_order(
            user_id      = user.id,
            item_key     = order_data["item_key"],
            item_name    = item["name"],
            quantity     = order_data["qty"],
            price_each   = item["price"],
            room_number  = order_data["room"],
            special_note = order_data.get("note", ""),
        )
    except Exception as e:
        logger.error("Failed to create order for user %s: %s", user.id, e)
        await query.edit_message_text(
            "⚠️ Something went wrong placing your order. Please try again with /start."
        )
        context.user_data.pop("order", None)
        return ConversationHandler.END

    # ── Notify admin ───────────────────────────────────────────────────────────
    from config import ADMIN_ID

    order_row = db.get_order(order_id)

    class FakeRow(dict):
        """Dict subclass that supports both [] and .get() access for utils helpers."""
        def __getitem__(self, key):
            return super().__getitem__(key)
        def get(self, key, default=None):
            return super().get(key, default)

    fake = FakeRow(dict(order_row))
    fake.update({
        "username":   user.username,
        "first_name": user.first_name,
        "last_name":  user.last_name,
    })

    admin_kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Accept",  callback_data=f"admin:accept:{order_id}"),
            InlineKeyboardButton("❌ Reject",  callback_data=f"admin:reject:{order_id}"),
        ],
        [InlineKeyboardButton("🚚 Delivered", callback_data=f"admin:deliver:{order_id}")],
    ])

    try:
        await context.bot.send_message(
            chat_id      = ADMIN_ID,
            text         = admin_order_text(fake),
            reply_markup = admin_kb,
            parse_mode   = ParseMode.MARKDOWN,
        )
    except Exception as e:
        logger.error("Failed to notify admin: %s", e)

    # ── Confirm to user ────────────────────────────────────────────────────────
    await query.edit_message_text(
        f"✅ *Order \\#{order_id} placed\\!*\n\n"
        "Your order has been sent to the kitchen. 🍵\n"
        "You'll get a notification once it's accepted.",
        parse_mode=ParseMode.MARKDOWN,
    )
    context.user_data.pop("order", None)
    return ConversationHandler.END


# ── Repeat last order ──────────────────────────────────────────────────────────

async def _repeat_last_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = query.from_user.id
    last = db.get_user_last_order(user_id)

    if not last:
        await query.edit_message_text(
            "📭 No previous order found.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back:main")
            ]]),
        )
        return MENU

    if db.count_active_orders(user_id) >= MAX_ACTIVE_ORDERS_PER_USER:
        await query.edit_message_text(
            "⚠️ You already have an active order pending.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back:main")
            ]]),
        )
        return MENU

    item_key = last["item_key"]
    if item_key not in MENU_ITEMS:
        await query.edit_message_text("⚠️ That item is no longer available.")
        return MENU

    context.user_data["order"] = {
        "item_key": item_key,
        "item":     MENU_ITEMS[item_key],
        "qty":      last["quantity"],
        "room":     last["room_number"],
        "note":     last["special_note"] or "",
    }
    return await _show_confirmation(update, context)


# ── Favorites ──────────────────────────────────────────────────────────────────

async def _show_favorites(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user_id = query.from_user.id
    favs = db.get_favorites(user_id)

    if not favs:
        text = "⭐ *Your Favorites*\n\nYou haven't saved any favorites yet.\nOrder an item and add it!"
        buttons = [
            [InlineKeyboardButton("📦 Order Now", callback_data=CB_MENU_ORDER)],
            [InlineKeyboardButton("⬅️ Back",      callback_data="back:main")],
        ]
    else:
        text = "⭐ *Your Favorites*\n\nTap an item to order it instantly:"
        buttons = [
            [InlineKeyboardButton(
                f"{MENU_ITEMS.get(f['item_key'], {}).get('emoji', '🍽')} {f['item_name']}",
                callback_data=f"{CB_FAV_ORDER_PFX}{f['item_key']}",
            )]
            for f in favs
        ]
        buttons.append([InlineKeyboardButton("⬅️ Back", callback_data="back:main")])

    await query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return MENU


async def handle_fav_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Instantly start ordering a favourite item (skip to qty selection)."""
    query = update.callback_query
    await query.answer()
    key = query.data.removeprefix(CB_FAV_ORDER_PFX)

    if key not in MENU_ITEMS:
        await query.edit_message_text("⚠️ Item no longer available.")
        return MENU

    item = MENU_ITEMS[key]
    context.user_data["order"] = {"item_key": key, "item": item}

    buttons = [
        [InlineKeyboardButton(str(q), callback_data=f"{CB_QTY_PFX}{q}")]
        for q in QUANTITY_OPTIONS
    ]
    buttons.append([InlineKeyboardButton("❌ Cancel", callback_data="back:main")])

    await query.edit_message_text(
        f"🔢 *How many {item['name']}?*",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_QTY


# ── Cancel command ─────────────────────────────────────────────────────────────

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("order", None)
    await update.message.reply_text(
        "❌ Conversation cancelled. Type /start to begin again."
    )
    return ConversationHandler.END


# ── ConversationHandler factory ────────────────────────────────────────────────

def build_user_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            MENU: [
                # Specific patterns must come before catch-all
                CallbackQueryHandler(handle_fav_order, pattern=f"^{CB_FAV_ORDER_PFX}"),
                CallbackQueryHandler(_handle_menu_button),
            ],
            SELECT_PRODUCT: [
                CallbackQueryHandler(handle_product_selection, pattern=f"^{CB_PRODUCT_PFX}"),
                CallbackQueryHandler(_handle_menu_button, pattern="^back:"),
            ],
            SELECT_QTY: [
                CallbackQueryHandler(handle_qty_selection, pattern=f"^{CB_QTY_PFX}"),
                CallbackQueryHandler(_handle_menu_button, pattern="^back:"),
            ],
            ENTER_ROOM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_room_input),
            ],
            ENTER_NOTE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_note_text),
                CallbackQueryHandler(handle_note_skip, pattern=f"^{CB_NOTE_SKIP}"),
            ],
            CONFIRM: [
                CallbackQueryHandler(handle_confirm, pattern=f"^confirm:"),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
        per_message=False,
        name="user_ordering",
        persistent=False,
    )
