"""
handlers.py — User-facing ConversationHandler and supporting callbacks.

Conversation states
───────────────────
  MENU           : main menu shown after /start
  SELECT_PRODUCT : picking an item to add to cart
  SELECT_QTY     : picking quantity (buttons 1–5 OR type a number)
  CART           : reviewing cart — add more / remove / checkout
  ENTER_ROOM     : typing room number
  ENTER_NOTE     : typing optional special note
  ENTER_COUPON   : optionally entering a coupon code
  CONFIRM        : reviewing full order & confirming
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
from config import QUANTITY_OPTIONS, MAX_QTY, MAX_ACTIVE_ORDERS_PER_USER
from utils import (
    is_valid_room, menu_text, cart_summary_text,
    admin_order_text, format_order_row, remember_customer_button_msg,
)

logger = logging.getLogger(__name__)

# ── Conversation states ────────────────────────────────────────────────────────
MENU, SELECT_PRODUCT, SELECT_QTY, CART, ENTER_ROOM, ENTER_NOTE, ENTER_COUPON, CONFIRM = range(8)

# ── Callback data constants ────────────────────────────────────────────────────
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
CB_COUPON_SKIP    = "coupon:skip"
CB_CONFIRM_YES    = "confirm:yes"
CB_CONFIRM_NO     = "confirm:no"

CB_FAV_ORDER_PFX  = "fav:order:"


def _compute_totals(cart: list[dict], coupon: dict | None) -> dict:
    """
    Returns {"subtotal", "extra_fees" (rows), "extra_fee_total",
             "discount_total", "coupon_code", "grand_total"}.
    `coupon`, if present, is {"code": str, "discount": int} pre-validated
    against the subtotal at the time it was entered.
    """
    subtotal        = sum(e["qty"] * e["item"]["price"] for e in cart)
    extra_fees      = db.get_enabled_extra_fees()
    extra_fee_total = sum(f["amount"] for f in extra_fees)
    discount_total  = coupon["discount"] if coupon else 0
    coupon_code     = coupon["code"] if coupon else ""
    grand_total     = max(subtotal + extra_fee_total - discount_total, 0)
    return {
        "subtotal":        subtotal,
        "extra_fees":      extra_fees,
        "extra_fee_total": extra_fee_total,
        "discount_total":  discount_total,
        "coupon_code":     coupon_code,
        "grand_total":     grand_total,
    }


# ── Admin keyboard builders (imported by admin.py too) ─────────────────────────

def _pending_admin_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Accept",         callback_data=f"admin:accept:{order_id}"),
            InlineKeyboardButton("❌ Reject",         callback_data=f"admin:reject:{order_id}"),
        ],
        [InlineKeyboardButton("💬 Chat with Customer", callback_data=f"chat:start:{order_id}")],
    ])


def _accepted_admin_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🚚 Delivered",     callback_data=f"admin:deliver:{order_id}"),
            InlineKeyboardButton("🗑 Cancel Order",  callback_data=f"admin:cancel:{order_id}"),
        ],
        [InlineKeyboardButton("💬 Chat with Customer", callback_data=f"chat:start:{order_id}")],
    ])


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


_GROUP_USERNAME = "@xchaiwala"

_JOIN_KEYBOARD = InlineKeyboardMarkup([[
    InlineKeyboardButton("🔗 Join the Group", url="https://t.me/xchaiwala"),
    InlineKeyboardButton("✅ I've Joined",    callback_data="check_joined"),
]])


async def _check_group_member(bot, user_id: int) -> bool:
    """Return True if user is a member/admin/creator of the required group."""
    try:
        member = await bot.get_chat_member(chat_id=_GROUP_USERNAME, user_id=user_id)
        return member.status in ("member", "administrator", "creator", "restricted")
    except Exception:
        # If we can't check (bot not in group, etc.), let the user through
        return True


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name, user.last_name)

    # ── Block gate ──────────────────────────────────────────────────────────────
    block_info = db.is_user_blocked(user.id)
    if block_info:
        until_str = block_info["blocked_until"]
        if until_str:
            until_display = until_str[:16].replace("T", " ")
            block_msg = f"🚫 *You are blocked until {until_display}.*"
        else:
            block_msg = "🚫 *You have been blocked from using this service.*"
        if block_info.get("reason"):
            block_msg += f"\n\nReason: _{block_info['reason']}_"
        if update.message:
            await update.message.reply_text(block_msg, parse_mode=ParseMode.MARKDOWN)
        else:
            query = update.callback_query
            await query.answer()
            await query.edit_message_text(block_msg, parse_mode=ParseMode.MARKDOWN)
        return ConversationHandler.END

    # ── One-time group membership gate ─────────────────────────────────────────
    if not db.has_joined_group(user.id):
        is_member = await _check_group_member(context.bot, user.id)
        if is_member:
            db.set_group_joined(user.id)
        else:
            msg = (
                "👋 *Welcome!*\n\n"
                "To use DROPPER Chai Wala, please join our Telegram group first:\n\n"
                f"📢 {_GROUP_USERNAME}\n\n"
                "After joining, press *✅ I've Joined* below."
            )
            if update.message:
                await update.message.reply_text(
                    msg, reply_markup=_JOIN_KEYBOARD, parse_mode=ParseMode.MARKDOWN,
                )
            else:
                query = update.callback_query
                await query.answer()
                await query.edit_message_text(
                    msg, reply_markup=_JOIN_KEYBOARD, parse_mode=ParseMode.MARKDOWN,
                )
            return ConversationHandler.END

    if not db.is_kitchen_open():
        msg = "🚫 *Sorry!*\n\nKitchen is currently *closed*.\nPlease order later. 🙏"
        if update.message:
            await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)
        else:
            await update.callback_query.edit_message_text(msg, parse_mode=ParseMode.MARKDOWN)
        return ConversationHandler.END

    text = (
        "☕ *Welcome to DROPPER Chai Wala!*\n\n"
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


async def handle_check_joined(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handles the '✅ I've Joined' button — re-checks group membership."""
    query = update.callback_query
    await query.answer()
    user = query.from_user

    is_member = await _check_group_member(context.bot, user.id)
    if is_member:
        db.set_group_joined(user.id)
        # Proceed straight to the main menu
        text = (
            "☕ *Welcome to DROPPER Chai Wala!*\n\n"
            "What would you like to do?"
        )
        await query.edit_message_text(
            text, reply_markup=_main_menu_keyboard(), parse_mode=ParseMode.MARKDOWN,
        )
    else:
        await query.answer(
            "❌ You haven't joined yet! Please join @xchaiwala first.",
            show_alert=True,
        )


# ── Main menu callbacks ────────────────────────────────────────────────────────

async def _handle_menu_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == CB_MENU_MENU:
        await query.edit_message_text(
            menu_text(db.get_menu_items()),
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⬅️ Back", callback_data="back:main")
            ]]),
            parse_mode=ParseMode.MARKDOWN,
        )
        return MENU

    if data == CB_MENU_HELP:
        await query.edit_message_text(
            "🆘 *Help*\n\n"
            "• Press *Order Now* to place an order.\n"
            "• Add *multiple items* to your cart before checkout.\n"
            "• Quantity: tap a button *or type any number* (max 5).\n"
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
        context.user_data.pop("cart", None)
        return await _show_product_list(update, context)

    if data == CB_MENU_REPEAT:
        return await _repeat_last_order(update, context)

    if data == CB_MENU_FAVORITES:
        return await _show_favorites(update, context)

    return MENU


# ── Product list ───────────────────────────────────────────────────────────────

async def _show_product_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cart    = context.user_data.get("cart", [])
    user_id = update.effective_user.id
    query   = update.callback_query

    if not cart and db.count_active_orders(user_id) >= MAX_ACTIVE_ORDERS_PER_USER:
        text = (
            "⚠️ You already have an active order.\n"
            "Wait until it's delivered before placing a new one."
        )
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("⬅️ Back", callback_data="back:main")
        ]])
        if query:
            await query.edit_message_text(text, reply_markup=kb)
        else:
            await update.message.reply_text(text, reply_markup=kb)
        return MENU

    menu_items = db.get_menu_items()
    buttons = [
        [InlineKeyboardButton(
            f"{v['emoji']} {v['name']} — ₹{v['price']}",
            callback_data=f"{CB_PRODUCT_PFX}{k}",
        )]
        for k, v in menu_items.items()
    ]
    if cart:
        buttons.append([InlineKeyboardButton("⬅️ Back to Cart", callback_data="back:cart")])
    else:
        buttons.append([InlineKeyboardButton("❌ Cancel", callback_data="back:main")])

    text = "🛍 *Select an item to add:*"
    if query:
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons),
                                      parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons),
                                        parse_mode=ParseMode.MARKDOWN)
    return SELECT_PRODUCT


async def handle_product_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data  = query.data

    if data == "back:cart":
        return await _show_cart(update, context)

    key = data.removeprefix(CB_PRODUCT_PFX)
    menu_items = db.get_menu_items()
    if key not in menu_items:
        return SELECT_PRODUCT

    item = menu_items[key]
    context.user_data["pending_item"] = {"item_key": key, "item": item}

    buttons = [
        [InlineKeyboardButton(str(q), callback_data=f"{CB_QTY_PFX}{q}")]
        for q in QUANTITY_OPTIONS
    ]
    buttons.append([InlineKeyboardButton("⬅️ Back", callback_data="back:products")])

    await query.edit_message_text(
        f"🔢 *How many {item['emoji']} {item['name']}?*\n\n"
        f"Tap a button or *type a number* (1–{MAX_QTY}):",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_QTY


# ── Quantity — button click ────────────────────────────────────────────────────

async def handle_qty_selection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data  = query.data

    if data == "back:products":
        return await _show_product_list(update, context)

    qty     = int(data.removeprefix(CB_QTY_PFX))
    pending = context.user_data.pop("pending_item", None)
    if not pending:
        return await _show_product_list(update, context)

    _add_to_cart(context, pending["item_key"], pending["item"], qty)
    return await _show_cart(update, context)


# ── Quantity — typed number ────────────────────────────────────────────────────

async def handle_qty_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Accept a typed quantity while in SELECT_QTY state."""
    text = update.message.text.strip()
    try:
        qty = int(text)
    except ValueError:
        await update.message.reply_text(
            f"⚠️ Please enter a number between 1 and {MAX_QTY}."
        )
        return SELECT_QTY

    if qty < 1 or qty > MAX_QTY:
        await update.message.reply_text(
            f"⚠️ Quantity must be between 1 and {MAX_QTY}."
        )
        return SELECT_QTY

    pending = context.user_data.pop("pending_item", None)
    if not pending:
        await update.message.reply_text("Something went wrong. Use /start.")
        return ConversationHandler.END

    _add_to_cart(context, pending["item_key"], pending["item"], qty)

    # _show_cart expects a callback_query — send a fresh message instead
    cart  = context.user_data.get("cart", [])
    lines = ["🛒 *Your Cart*\n"]
    total = 0
    for entry in cart:
        sub    = entry["qty"] * entry["item"]["price"]
        total += sub
        lines.append(
            f"  {entry['item']['emoji']} {entry['item']['name']}"
            f" ×{entry['qty']} = ₹{sub}"
        )
    lines.append(f"\n💰 *Total: ₹{total}*")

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

    await update.message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return CART


def _add_to_cart(context: ContextTypes.DEFAULT_TYPE, item_key: str,
                 item: dict, qty: int) -> None:
    cart     = context.user_data.setdefault("cart", [])
    existing = next((e for e in cart if e["item_key"] == item_key), None)
    if existing:
        existing["qty"] = min(existing["qty"] + qty, MAX_QTY)
    else:
        cart.append({"item_key": item_key, "item": item, "qty": qty})


# ── Cart view ──────────────────────────────────────────────────────────────────

async def _show_cart(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    cart  = context.user_data.get("cart", [])

    if not cart:
        text = "🛒 Your cart is empty."
        kb   = InlineKeyboardMarkup([[
            InlineKeyboardButton("📦 Order Now", callback_data=CB_CART_ADD),
            InlineKeyboardButton("⬅️ Back",      callback_data="back:main"),
        ]])
        if query:
            await query.edit_message_text(text, reply_markup=kb)
        else:
            await update.message.reply_text(text, reply_markup=kb)
        return CART

    lines = ["🛒 *Your Cart*\n"]
    total = 0
    for entry in cart:
        sub    = entry["qty"] * entry["item"]["price"]
        total += sub
        lines.append(
            f"  {entry['item']['emoji']} {entry['item']['name']}"
            f" ×{entry['qty']} = ₹{sub}"
        )
    lines.append(f"\n💰 *Total: ₹{total}*")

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

    text = "\n".join(lines)
    kb   = InlineKeyboardMarkup(buttons)

    if query:
        await query.edit_message_text(text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    return CART


async def handle_cart_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data  = query.data

    if data == CB_CART_ADD:
        return await _show_product_list(update, context)

    if data == CB_CART_CHECKOUT:
        await query.edit_message_text(
            "🏠 *Please type your room number:*\n_(e.g. 309C, G05, 101A)_",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ENTER_ROOM

    if data.startswith(CB_CART_REMOVE):
        item_key = data.removeprefix(CB_CART_REMOVE)
        cart     = context.user_data.get("cart", [])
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

    if data == CB_CART_CLEAR:
        context.user_data.pop("cart", None)
        context.user_data.pop("pending_item", None)
        return await start(update, context)

    return CART


# ── Room number ────────────────────────────────────────────────────────────────

async def handle_room_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    # Accept any format — strip spaces and save as-is; just require non-empty ≤ 20 chars
    raw  = update.message.text.strip()
    room = raw.upper()
    if not room or len(room) > 20:
        await update.message.reply_text(
            "⚠️ Please enter your room number (e.g. 309A, G 05, Ground Floor).",
        )
        return ENTER_ROOM

    context.user_data["room"] = room
    await update.message.reply_text(
        "📝 *Any special note?* _(e.g. Less sugar, Extra hot)_\n\n"
        "Type your note or press *Skip*.",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("⏭ Skip", callback_data=CB_NOTE_SKIP)
        ]]),
        parse_mode=ParseMode.MARKDOWN,
    )
    return ENTER_NOTE


# ── Special note ───────────────────────────────────────────────────────────────

async def handle_note_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["note"] = update.message.text.strip()
    return await _ask_coupon(update, context)


async def handle_note_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["note"] = ""
    return await _ask_coupon(update, context)


# ── Coupon code ────────────────────────────────────────────────────────────────

async def _ask_coupon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["coupon"] = None
    text = "🎟 *Have a coupon code?*\n\nType it below, or press *Skip*."
    kb   = InlineKeyboardMarkup([[
        InlineKeyboardButton("⏭ Skip", callback_data=CB_COUPON_SKIP)
    ]])
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    return ENTER_COUPON


async def handle_coupon_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    code    = update.message.text.strip().upper()
    cart    = context.user_data.get("cart", [])
    subtotal = sum(e["qty"] * e["item"]["price"] for e in cart)

    ok, message, discount = db.validate_coupon(code, update.effective_user.id, subtotal)
    if not ok:
        await update.message.reply_text(
            f"{message}\n\nTry another code or press Skip.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("⏭ Skip", callback_data=CB_COUPON_SKIP)
            ]]),
        )
        return ENTER_COUPON

    context.user_data["coupon"] = {"code": code, "discount": discount}
    await update.message.reply_text(f"{message} (−₹{discount})")
    return await _show_confirmation(update, context)


async def handle_coupon_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["coupon"] = None
    return await _show_confirmation(update, context)


# ── Confirmation card ──────────────────────────────────────────────────────────

async def _show_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cart   = context.user_data.get("cart", [])
    room   = context.user_data.get("room", "?")
    note   = context.user_data.get("note", "")
    coupon = context.user_data.get("coupon")

    totals = _compute_totals(cart, coupon)
    text = cart_summary_text(
        cart, room, note,
        extra_fees      = totals["extra_fees"],
        discount_total  = totals["discount_total"],
        coupon_code     = totals["coupon_code"],
    )
    kb   = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Confirm Order", callback_data=CB_CONFIRM_YES)],
        [InlineKeyboardButton("❌ Cancel",        callback_data=CB_CONFIRM_NO)],
    ])

    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=kb,
                                                      parse_mode=ParseMode.MARKDOWN)
    else:
        await update.message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    return CONFIRM


async def handle_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == CB_CONFIRM_NO:
        context.user_data.pop("cart", None)
        context.user_data.pop("room", None)
        context.user_data.pop("note", None)
        context.user_data.pop("coupon", None)
        await query.edit_message_text("❌ Order cancelled. Use /start to go back to the menu.")
        return ConversationHandler.END

    user = query.from_user

    if not db.is_kitchen_open():
        context.user_data.pop("cart", None)
        await query.edit_message_text(
            "🚫 *Sorry!* The kitchen closed while you were ordering.\nPlease try again later.",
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

    room   = context.user_data.get("room", "")
    note   = context.user_data.get("note", "")
    coupon = context.user_data.get("coupon")
    totals = _compute_totals(cart, coupon)

    try:
        order_id = db.create_order(
            user_id         = user.id,
            cart            = cart,
            room_number     = room,
            special_note    = note,
            extra_fee_total = totals["extra_fee_total"],
            discount_total  = totals["discount_total"],
            coupon_code     = totals["coupon_code"],
        )
    except Exception as e:
        logger.error("Failed to create order for user %s: %s", user.id, e)
        await query.edit_message_text(
            "⚠️ Something went wrong placing your order. Please try again with /start."
        )
        context.user_data.pop("cart", None)
        return ConversationHandler.END

    if totals["coupon_code"]:
        db.record_coupon_usage(totals["coupon_code"], user.id)

    # ── Notify admin ───────────────────────────────────────────────────────────
    from config import ADMIN_ID

    order_row   = db.get_order(order_id)
    order_items = db.get_order_items(order_id)

    fake = dict(order_row)
    fake.update({
        "username":   user.username,
        "first_name": user.first_name,
        "last_name":  user.last_name,
    })

    try:
        await context.bot.send_message(
            chat_id      = ADMIN_ID,
            text         = admin_order_text(fake, order_items),
            reply_markup = _pending_admin_kb(order_id),
            parse_mode   = ParseMode.MARKDOWN,
        )
    except Exception as e:
        logger.error("Failed to notify admin: %s", e)

    # ── Confirm to customer ────────────────────────────────────────────────────
    sent_msg = await query.edit_message_text(
        f"✅ *Order #{order_id} placed!*\n\n"
        "Your order has been sent to the kitchen. 🍵\n\n"
        "Please choose your *payment method* below 👇\n"
        "_You can also chat with the admin anytime using the button below._",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "💬 Chat with Admin",
                callback_data=f"chat:reply_to_admin:{order_id}",
            )
        ]]),
        parse_mode=ParseMode.MARKDOWN,
    )
    if sent_msg:
        remember_customer_button_msg(order_id, user.id, sent_msg.message_id)

    # ── Send payment request ───────────────────────────────────────────────────
    from payment import send_payment_request
    await send_payment_request(context, user.id, order_id, totals["grand_total"])

    context.user_data.pop("cart", None)
    context.user_data.pop("room", None)
    context.user_data.pop("note", None)
    context.user_data.pop("coupon", None)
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

    menu_items = db.get_menu_items()
    items = db.get_order_items(last["id"])
    cart  = []
    for row in items:
        if row["item_key"] not in menu_items:
            continue
        cart.append({
            "item_key": row["item_key"],
            "item":     menu_items[row["item_key"]],
            "qty":      row["quantity"],
        })

    if not cart:
        await query.edit_message_text("⚠️ Last order items are no longer available.")
        return MENU

    context.user_data["cart"]   = cart
    context.user_data["room"]   = last["room_number"]
    context.user_data["note"]   = last["special_note"] or ""
    context.user_data["coupon"] = None
    return await _show_confirmation(update, context)


# ── Favorites ──────────────────────────────────────────────────────────────────

async def _show_favorites(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query   = update.callback_query
    user_id = query.from_user.id
    favs    = db.get_favorites(user_id)

    if not favs:
        text    = (
            "⭐ *Your Favorites*\n\n"
            "You haven't saved any favorites yet.\n"
            "Order items to add them here!"
        )
        buttons = [
            [InlineKeyboardButton("📦 Order Now", callback_data=CB_MENU_ORDER)],
            [InlineKeyboardButton("⬅️ Back",      callback_data="back:main")],
        ]
    else:
        menu_items = db.get_menu_items()
        text    = "⭐ *Your Favorites*\n\nTap an item to add it to your cart:"
        buttons = [
            [InlineKeyboardButton(
                f"{menu_items.get(f['item_key'], {}).get('emoji', '🍽')} {f['item_name']}",
                callback_data=f"{CB_FAV_ORDER_PFX}{f['item_key']}",
            )]
            for f in favs
        ]
        buttons.append([InlineKeyboardButton("⬅️ Back", callback_data="back:main")])

    await query.edit_message_text(
        text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.MARKDOWN,
    )
    return MENU


async def handle_fav_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    key   = query.data.removeprefix(CB_FAV_ORDER_PFX)
    menu_items = db.get_menu_items()

    if key not in menu_items:
        await query.edit_message_text("⚠️ Item no longer available.")
        return MENU

    item = menu_items[key]
    context.user_data["pending_item"] = {"item_key": key, "item": item}

    buttons = [
        [InlineKeyboardButton(str(q), callback_data=f"{CB_QTY_PFX}{q}")]
        for q in QUANTITY_OPTIONS
    ]
    buttons.append([InlineKeyboardButton("⬅️ Back", callback_data="back:products")])

    await query.edit_message_text(
        f"🔢 *How many {item['emoji']} {item['name']}?*\n\n"
        f"Tap a button or *type a number* (1–{MAX_QTY}):",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )
    return SELECT_QTY


# ── Cancel command ─────────────────────────────────────────────────────────────

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("cart", None)
    context.user_data.pop("room", None)
    context.user_data.pop("note", None)
    context.user_data.pop("coupon", None)
    context.user_data.pop("pending_item", None)
    await update.message.reply_text("❌ Cancelled. Type /start to begin again.")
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
                # Allow typing a number
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_qty_text),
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
            ENTER_COUPON: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_coupon_text),
                CallbackQueryHandler(handle_coupon_skip, pattern=f"^{CB_COUPON_SKIP}$"),
            ],
            CONFIRM: [
                CallbackQueryHandler(handle_confirm, pattern=r"^confirm:"),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
        per_message=False,
        name="user_ordering",
        persistent=False,
    )
