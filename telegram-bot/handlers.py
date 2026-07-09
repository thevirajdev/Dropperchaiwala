"""
handlers.py — User-facing ConversationHandler and supporting callbacks.

Conversation states
───────────────────
  MENU          : main menu shown after /start
  SELECT_PRODUCT: picking an item to add to cart
  SELECT_QTY    : picking quantity for the current item
  CART          : reviewing cart — add more items or proceed to checkout
  ENTER_ROOM    : typing room number
  ENTER_NOTE    : typing optional special note
  CONFIRM       : reviewing full order & confirming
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
    is_valid_room, menu_text, cart_summary_text,
    admin_order_text, format_order_row,
)

logger = logging.getLogger(__name__)

# ── Conversation states ────────────────────────────────────────────────────────
MENU, SELECT_PRODUCT, SELECT_QTY, CART, ENTER_ROOM, ENTER_NOTE, CONFIRM = range(7)

# ── Callback data ──────────────────────────────────────────────────────────────
CB_MENU_ORDER     = "menu:order"
CB_MENU_MENU      = "menu:menu"
CB_MENU_ORDERS    = "menu:myorders"
CB_MENU_HELP      = "menu:help"
CB_MENU_REPEAT    = "menu:repeat"
CB_MENU_FAVORITES = "menu:favorites"

CB_PRODUCT_PFX    = "prod:"
CB_QTY_PFX        = "qty:"

CB_CART_ADD       = "cart:add"
CB_CART_CHECKOUT  = "cart:checkout"
CB_CART_CLEAR     = "cart:clear"
CB_CART_REMOVE    = "cart:rm:"      # + item_key

CB_NOTE_SKIP      = "note:skip"
CB_CONFIRM_YES    = "confirm:yes"
CB_CONFIRM_NO     = "confirm:no"

CB_FAV_ORDER_PFX  = "fav:order:"


# ── Welcome / main menu ────────────────────────────────────────────────────────

def _main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 Order Now",   callback_data=CB_MENU_ORDER)],
        [InlineKeyboardButton("📋 Menu",        callback_data=CB_MENU_MENU),
         InlineKeyboardButton("📜 My Orders",   callback_data=CB_MENU_ORDERS)],
        [InlineKeyboardButton("🔁 Repeat Last", callback_data=CB_MENU_REPEAT),
         InlineKeyboardButton("⭐ Favorites",   callback_data=CB_MENU_FAVORITES)],
        [InlineKeyboardButton("❓ Help",        callback_data=CB_MENU_HELP)],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry point — register user, check kitchen, show main menu."""
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)

    if not db.is_kitchen_open():
        msg = (
            "🚫 *Sorry!*\n\nKitchen is currently *closed*.\nPlease order later. 🙏"
        )
        if update.message:
            await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
        else:
            await update.callback_query.edit_message_text(msg, parse_mode=ParseMode.MARKDOWN)
        return ConversationHandler.END

    text = (
        "☕ *Welcome to DROPPER Chai Wala!*\n"
        "_Room Delivery Only_ 🚪\n\n"
        "What would you like to do?"
    )
    if update.message:
        await update.message.reply_text(
            text, reply_markup=_main_menu_keyboard(), parse_mode=ParseMode.MARKDOWN,
        )
    else:
        query = update.callback_query
        await query.answer()
        await query.edit_message_text(
            text, reply_markup=_main_menu_keyboard(), parse_mode=ParseMode.MARKDOWN,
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
        await query.edit_message_text(
            "🆘 *Help*\n\n"
            "• Use *Order Now* to place a new order.\n"
            "• You can add *multiple items* to your cart before checkout.\n"
            "• Only *room delivery* is available.\n"
            "• You may have *1 active order* at a time.\n"
            "• Use *Repeat Last* to quickly reorder.\n"
            "• Save items with *⭐ Favorites*.\n\n"
            "_Contact the admin if you have any issues._",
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
        context.user_data.pop("cart", None)   # fresh cart
        return await _show_product_list(update, context)

    if data == CB_MENU_REPEAT:
        return await _repeat_last_order(update, context)

    if data == CB_MENU_FAVORITES:
        return await _show_favorites(update, context)

    return MENU


# ── Product list ───────────────────────────────────────────────────────────────

async def _show_product_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Show item selection. Only blocks if user already has an active DB order."""
    query = update.callback_query
    user_id = update.effective_user.id

    # Only block if there is NO cart in progress (first item)
    cart = context.user_data.get("cart", [])
    if not cart and db.count_active_orders(user_id) >= MAX_ACTIVE_ORDERS_PER_USER:
        await query.edit_message_text(
            "⚠️ You already have an active order.\n"
            "Please wait until it is delivered before placing a new one.",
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
    # Back button: go to cart if one exists, else main menu
    if cart:
        buttons.append([InlineKeyboardButton("⬅️ Back to Cart", callback_data="back:cart")])
    else:
        buttons.append([InlineKeyboardButton("❌ Cancel", callback_data="back:main")])

    await query.edit_message_text(
        "🛍 *Select an item to add:*",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_PRODUCT


async def handle_product_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data

    # Handle back-to-cart from product list
    if data == "back:cart":
        return await _show_cart(update, context)

    key = data.removeprefix(CB_PRODUCT_PFX)
    if key not in MENU_ITEMS:
        return SELECT_PRODUCT

    item = MENU_ITEMS[key]
    context.user_data["pending_item"] = {"item_key": key, "item": item}

    buttons = [
        [InlineKeyboardButton(str(q), callback_data=f"{CB_QTY_PFX}{q}")]
        for q in QUANTITY_OPTIONS
    ]
    buttons.append([InlineKeyboardButton("⬅️ Back", callback_data="back:products")])

    await query.edit_message_text(
        f"🔢 *How many {item['name']}?*",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_QTY


# ── Quantity selection → add to cart ──────────────────────────────────────────

async def handle_qty_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data

    # Handle back button
    if data == "back:products":
        return await _show_product_list(update, context)

    qty = int(data.removeprefix(CB_QTY_PFX))
    pending = context.user_data.pop("pending_item", None)
    if not pending:
        return await _show_product_list(update, context)

    item_key = pending["item_key"]
    item     = pending["item"]

    # Add to cart — merge if same item already present
    cart = context.user_data.setdefault("cart", [])
    existing = next((e for e in cart if e["item_key"] == item_key), None)
    if existing:
        existing["qty"] += qty
    else:
        cart.append({"item_key": item_key, "item": item, "qty": qty})

    return await _show_cart(update, context)


# ── Cart view ──────────────────────────────────────────────────────────────────

async def _show_cart(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    cart  = context.user_data.get("cart", [])

    if not cart:
        await query.edit_message_text(
            "🛒 Your cart is empty.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("📦 Order Now", callback_data=CB_CART_ADD),
                InlineKeyboardButton("⬅️ Back",      callback_data="back:main"),
            ]]),
        )
        return CART

    # Build display text
    lines = ["🛒 *Your Cart*\n"]
    total = 0
    for entry in cart:
        subtotal = entry["qty"] * entry["item"]["price"]
        total   += subtotal
        lines.append(
            f"  {entry['item']['emoji']} {entry['item']['name']}"
            f" ×{entry['qty']} = ₹{subtotal}"
        )
    lines.append(f"\n💰 *Total: ₹{total}*")

    # Remove-item buttons (one per row)
    buttons = [
        [InlineKeyboardButton(
            f"❌ Remove {e['item']['name']}",
            callback_data=f"{CB_CART_REMOVE}{e['item_key']}",
        )]
        for e in cart
    ]
    buttons.append([
        InlineKeyboardButton("➕ Add Item",  callback_data=CB_CART_ADD),
        InlineKeyboardButton("🛒 Checkout", callback_data=CB_CART_CHECKOUT),
    ])
    buttons.append([InlineKeyboardButton("🗑 Clear & Cancel", callback_data=CB_CART_CLEAR)])

    await query.edit_message_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return CART


async def handle_cart_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data  = query.data

    # ── Add another item ───────────────────────────────────────────────────────
    if data == CB_CART_ADD:
        return await _show_product_list(update, context)

    # ── Proceed to checkout ────────────────────────────────────────────────────
    if data == CB_CART_CHECKOUT:
        await query.edit_message_text(
            "🏠 *Please type your room number:*\n_(e.g. 309C, G05, 101A)_",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ENTER_ROOM

    # ── Remove an item from cart ───────────────────────────────────────────────
    if data.startswith(CB_CART_REMOVE):
        item_key = data.removeprefix(CB_CART_REMOVE)
        cart = context.user_data.get("cart", [])
        context.user_data["cart"] = [e for e in cart if e["item_key"] != item_key]

        if not context.user_data["cart"]:
            context.user_data.pop("cart", None)
            await query.edit_message_text(
                "🛒 Cart is empty. Press *Order Now* to start again.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("📦 Order Now", callback_data=CB_MENU_ORDER),
                    InlineKeyboardButton("⬅️ Main Menu", callback_data="back:main"),
                ]]),
                parse_mode=ParseMode.MARKDOWN,
            )
            return MENU

        return await _show_cart(update, context)

    # ── Clear cart and go home ─────────────────────────────────────────────────
    if data == CB_CART_CLEAR:
        context.user_data.pop("cart", None)
        context.user_data.pop("pending_item", None)
        return await start(update, context)

    return CART


# ── Room number ────────────────────────────────────────────────────────────────

async def handle_room_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    room = update.message.text.strip()

    if not is_valid_room(room):
        await update.message.reply_text(
            "⚠️ *Invalid room number.*\n"
            "Please use 2–6 alphanumeric characters (e.g. 309C, G05).",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ENTER_ROOM

    context.user_data["room"] = room.upper()

    await update.message.reply_text(
        "📝 *Any special note?* _(e.g. Less sugar, Extra hot)_\n\n"
        "Type your note or press *Skip* below.",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("⏭ Skip", callback_data=CB_NOTE_SKIP)
        ]]),
        parse_mode=ParseMode.MARKDOWN,
    )
    return ENTER_NOTE


# ── Special note ───────────────────────────────────────────────────────────────

async def handle_note_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["note"] = update.message.text.strip()
    return await _show_confirmation(update, context)


async def handle_note_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["note"] = ""
    return await _show_confirmation(update, context)


# ── Confirmation card ──────────────────────────────────────────────────────────

async def _show_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cart = context.user_data.get("cart", [])
    room = context.user_data.get("room", "?")
    note = context.user_data.get("note", "")

    text = cart_summary_text(cart, room, note)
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
        context.user_data.pop("cart", None)
        context.user_data.pop("room", None)
        context.user_data.pop("note", None)
        await query.edit_message_text(
            "❌ Order cancelled. Use /start to go back to the menu."
        )
        return ConversationHandler.END

    user = query.from_user

    # ── Final safety checks ────────────────────────────────────────────────────
    if not db.is_kitchen_open():
        context.user_data.pop("cart", None)
        await query.edit_message_text(
            "🚫 *Sorry!* The kitchen closed while you were ordering.\n"
            "Please try again later.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ConversationHandler.END

    if db.count_active_orders(user.id) >= MAX_ACTIVE_ORDERS_PER_USER:
        context.user_data.pop("cart", None)
        await query.edit_message_text(
            "⚠️ You already have an active order.\n"
            "Wait until it's delivered before placing a new one."
        )
        return ConversationHandler.END

    cart = context.user_data.get("cart")
    if not cart:
        await query.edit_message_text("Something went wrong. Please /start again.")
        return ConversationHandler.END

    room = context.user_data.get("room", "")
    note = context.user_data.get("note", "")

    # ── Place the order ────────────────────────────────────────────────────────
    try:
        order_id = db.create_order(
            user_id      = user.id,
            cart         = cart,
            room_number  = room,
            special_note = note,
        )
    except Exception as e:
        logger.error("Failed to create order for user %s: %s", user.id, e)
        await query.edit_message_text(
            "⚠️ Something went wrong placing your order. Please try again with /start."
        )
        context.user_data.pop("cart", None)
        return ConversationHandler.END

    # ── Notify admin ───────────────────────────────────────────────────────────
    from config import ADMIN_ID

    order_row   = db.get_order(order_id)
    order_items = db.get_order_items(order_id)

    class FakeRow(dict):
        def __getitem__(self, key): return super().__getitem__(key)
        def get(self, key, default=None): return super().get(key, default)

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
            text         = admin_order_text(fake, order_items),
            reply_markup = admin_kb,
            parse_mode   = ParseMode.MARKDOWN,
        )
    except Exception as e:
        logger.error("Failed to notify admin: %s", e)

    # ── Confirm to user ────────────────────────────────────────────────────────
    await query.edit_message_text(
        f"✅ *Order #{order_id} placed!*\n\n"
        "Your order has been sent to the kitchen. 🍵\n"
        "You'll get a notification once it's accepted.",
        parse_mode=ParseMode.MARKDOWN,
    )
    context.user_data.pop("cart", None)
    context.user_data.pop("room", None)
    context.user_data.pop("note", None)
    return ConversationHandler.END


# ── Repeat last order ──────────────────────────────────────────────────────────

async def _repeat_last_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query   = update.callback_query
    user_id = query.from_user.id
    last    = db.get_user_last_order(user_id)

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

    # Reconstruct cart from order_items
    items = db.get_order_items(last["id"])
    cart  = []
    for row in items:
        item_key = row["item_key"]
        if item_key not in MENU_ITEMS:
            continue
        cart.append({
            "item_key": item_key,
            "item":     MENU_ITEMS[item_key],
            "qty":      row["quantity"],
        })

    if not cart:
        await query.edit_message_text("⚠️ Last order items are no longer available.")
        return MENU

    context.user_data["cart"] = cart
    context.user_data["room"] = last["room_number"]
    context.user_data["note"] = last["special_note"] or ""
    return await _show_confirmation(update, context)


# ── Favorites ──────────────────────────────────────────────────────────────────

async def _show_favorites(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query   = update.callback_query
    user_id = query.from_user.id
    favs    = db.get_favorites(user_id)

    if not favs:
        text = (
            "⭐ *Your Favorites*\n\n"
            "You haven't saved any favorites yet.\n"
            "Order items to add them here!"
        )
        buttons = [
            [InlineKeyboardButton("📦 Order Now", callback_data=CB_MENU_ORDER)],
            [InlineKeyboardButton("⬅️ Back",      callback_data="back:main")],
        ]
    else:
        text = "⭐ *Your Favorites*\n\nTap an item to add it to your cart:"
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
    """Add a favourite item to cart and show the cart."""
    query = update.callback_query
    await query.answer()
    key = query.data.removeprefix(CB_FAV_ORDER_PFX)

    if key not in MENU_ITEMS:
        await query.edit_message_text("⚠️ Item no longer available.")
        return MENU

    item = MENU_ITEMS[key]
    context.user_data.setdefault("pending_item", {"item_key": key, "item": item})

    # Ask quantity before adding to cart
    buttons = [
        [InlineKeyboardButton(str(q), callback_data=f"{CB_QTY_PFX}{q}")]
        for q in QUANTITY_OPTIONS
    ]
    buttons.append([InlineKeyboardButton("⬅️ Back", callback_data="back:products")])

    await query.edit_message_text(
        f"🔢 *How many {item['name']}?*",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_QTY


# ── Cancel command ─────────────────────────────────────────────────────────────

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("cart", None)
    context.user_data.pop("room", None)
    context.user_data.pop("note", None)
    context.user_data.pop("pending_item", None)
    await update.message.reply_text(
        "❌ Cancelled. Type /start to begin again."
    )
    return ConversationHandler.END


# ── ConversationHandler factory ────────────────────────────────────────────────

def build_user_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            MENU: [
                CallbackQueryHandler(handle_fav_order, pattern=f"^{CB_FAV_ORDER_PFX}"),
                CallbackQueryHandler(_handle_menu_button),
            ],
            SELECT_PRODUCT: [
                CallbackQueryHandler(handle_product_selection),
            ],
            SELECT_QTY: [
                CallbackQueryHandler(handle_qty_selection),
            ],
            CART: [
                CallbackQueryHandler(handle_cart_action),
            ],
            ENTER_ROOM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_room_input),
            ],
            ENTER_NOTE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_note_text),
                CallbackQueryHandler(handle_note_skip, pattern=f"^{CB_NOTE_SKIP}$"),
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
