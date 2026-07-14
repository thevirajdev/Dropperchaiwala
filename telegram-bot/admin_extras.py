"""
admin_extras.py — admin-only management for menu items, extra fees, and coupons.

All of this is done straight from Telegram (no code edits, no config.py
changes needed). Callback prefixes:
    amenu:   menu items
    afee:    extra fees / surcharges
    acoup:   coupons

Multi-step text entry (e.g. creating a coupon) is handled via admin_state's
pending-step dict + `handle_pending_text`, a single MessageHandler that only
fires when the admin currently has a pending step — so it can share the same
handler group as the customer ordering ConversationHandler without stealing
its updates.
"""

import logging
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import database as db
from config import ADMIN_ID
from admin_state import set_pending, get_pending, clear_pending, has_pending

logger = logging.getLogger(__name__)


def _is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


def _back_kb(target: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data=target)]])


# ══════════════════════════════════════════════════════════════════════════════
# MENU ITEMS
# ══════════════════════════════════════════════════════════════════════════════

async def _menu_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    items = db.get_all_menu_items()

    lines = ["🍽 *Manage Menu*\n"]
    buttons = []
    if not items:
        lines.append("_No menu items yet._")
    for it in items:
        status = "🟢" if it["active"] else "⚪️"
        lines.append(f"{status} {it['emoji']} {it['name']} — ₹{it['price']}")
        buttons.append([InlineKeyboardButton(
            f"{status} {it['name']}", callback_data=f"amenu:view:{it['item_key']}"
        )])

    buttons.append([InlineKeyboardButton("➕ Add Item", callback_data="amenu:add")])
    buttons.append([InlineKeyboardButton("⬅️ Back to Dashboard", callback_data="admin:back")])

    await query.edit_message_text(
        "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.MARKDOWN,
    )


async def _menu_view(update: Update, context: ContextTypes.DEFAULT_TYPE, item_key: str) -> None:
    query = update.callback_query
    item  = db.get_menu_item(item_key)
    if not item:
        await query.answer("Item not found.", show_alert=True)
        return await _menu_list(update, context)

    status = "Active 🟢" if item["active"] else "Disabled ⚪️"
    text = (
        f"{item['emoji']} *{item['name']}*\n\n"
        f"Price: ₹{item['price']}\n"
        f"Status: {status}"
    )
    toggle_label = "⚪️ Disable" if item["active"] else "🟢 Enable"
    buttons = [
        [InlineKeyboardButton("✏️ Edit Name",  callback_data=f"amenu:editname:{item_key}"),
         InlineKeyboardButton("💰 Edit Price", callback_data=f"amenu:editprice:{item_key}")],
        [InlineKeyboardButton("🙂 Edit Emoji",  callback_data=f"amenu:editemoji:{item_key}")],
        [InlineKeyboardButton(toggle_label,     callback_data=f"amenu:toggle:{item_key}")],
        [InlineKeyboardButton("🗑 Delete",       callback_data=f"amenu:delete:{item_key}")],
        [InlineKeyboardButton("⬅️ Back",         callback_data="amenu:list")],
    ]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons),
                                  parse_mode=ParseMode.MARKDOWN)


async def handle_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Unauthorised.", show_alert=True)
        return
    await query.answer()
    data = query.data

    if data == "amenu:list":
        return await _menu_list(update, context)

    if data == "amenu:add":
        set_pending(query.from_user.id, "menu_add_name")
        await query.edit_message_text(
            "➕ *Add Menu Item*\n\nType the item name:",
            reply_markup=_back_kb("amenu:list"), parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data.startswith("amenu:view:"):
        return await _menu_view(update, context, data.removeprefix("amenu:view:"))

    if data.startswith("amenu:editname:"):
        key = data.removeprefix("amenu:editname:")
        set_pending(query.from_user.id, "menu_edit_name", item_key=key)
        await query.edit_message_text("Type the new name:", reply_markup=_back_kb(f"amenu:view:{key}"))
        return

    if data.startswith("amenu:editprice:"):
        key = data.removeprefix("amenu:editprice:")
        set_pending(query.from_user.id, "menu_edit_price", item_key=key)
        await query.edit_message_text("Type the new price (₹, whole number):",
                                      reply_markup=_back_kb(f"amenu:view:{key}"))
        return

    if data.startswith("amenu:editemoji:"):
        key = data.removeprefix("amenu:editemoji:")
        set_pending(query.from_user.id, "menu_edit_emoji", item_key=key)
        await query.edit_message_text("Send the new emoji for this item (just the emoji, e.g. 🍜):",
                                      reply_markup=_back_kb(f"amenu:view:{key}"))
        return

    if data.startswith("amenu:toggle:"):
        key  = data.removeprefix("amenu:toggle:")
        item = db.get_menu_item(key)
        if item:
            db.set_menu_item_active(key, not item["active"])
        return await _menu_view(update, context, key)

    if data.startswith("amenu:delete:"):
        key = data.removeprefix("amenu:delete:")
        db.delete_menu_item(key)
        await query.answer("Deleted.")
        return await _menu_list(update, context)


# ══════════════════════════════════════════════════════════════════════════════
# EXTRA FEES
# ══════════════════════════════════════════════════════════════════════════════

async def _fee_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    fees  = db.get_extra_fees()

    lines = ["⚡ *Extra Fees / Surcharges*\n_Enabled fees are added to every order total._\n"]
    buttons = []
    if not fees:
        lines.append("_No extra fees yet._")
    for f in fees:
        status = "🟢 ON" if f["enabled"] else "⚪️ OFF"
        lines.append(f"{status} — {f['name']}: ₹{f['amount']} ({f['reason']})")
        buttons.append([InlineKeyboardButton(
            f"{status} {f['name']}", callback_data=f"afee:view:{f['id']}"
        )])

    buttons.append([InlineKeyboardButton("➕ Add Fee", callback_data="afee:add")])
    buttons.append([InlineKeyboardButton("⬅️ Back to Dashboard", callback_data="admin:back")])

    await query.edit_message_text(
        "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.MARKDOWN,
    )


async def _fee_view(update: Update, context: ContextTypes.DEFAULT_TYPE, fee_id: int) -> None:
    query = update.callback_query
    fee   = db.get_extra_fee(fee_id)
    if not fee:
        await query.answer("Fee not found.", show_alert=True)
        return await _fee_list(update, context)

    status = "Enabled 🟢" if fee["enabled"] else "Disabled ⚪️"
    text = f"⚡ *{fee['name']}*\n\nAmount: ₹{fee['amount']}\nReason: {fee['reason']}\nStatus: {status}"
    toggle_label = "⚪️ Turn Off" if fee["enabled"] else "🟢 Turn On"
    buttons = [
        [InlineKeyboardButton("✏️ Edit Name",   callback_data=f"afee:editname:{fee_id}"),
         InlineKeyboardButton("💰 Edit Amount", callback_data=f"afee:editamount:{fee_id}")],
        [InlineKeyboardButton(toggle_label,      callback_data=f"afee:toggle:{fee_id}")],
        [InlineKeyboardButton("🗑 Delete",        callback_data=f"afee:delete:{fee_id}")],
        [InlineKeyboardButton("⬅️ Back",          callback_data="afee:list")],
    ]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons),
                                  parse_mode=ParseMode.MARKDOWN)


async def handle_fee_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Unauthorised.", show_alert=True)
        return
    await query.answer()
    data = query.data

    if data == "afee:list":
        return await _fee_list(update, context)

    if data == "afee:add":
        set_pending(query.from_user.id, "fee_add_name")
        await query.edit_message_text(
            "➕ *Add Extra Fee*\n\nType a name for the fee (e.g. Night Charge):",
            reply_markup=_back_kb("afee:list"), parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data.startswith("afee:view:"):
        return await _fee_view(update, context, int(data.removeprefix("afee:view:")))

    if data.startswith("afee:editname:"):
        fee_id = int(data.removeprefix("afee:editname:"))
        set_pending(query.from_user.id, "fee_edit_name", fee_id=fee_id)
        await query.edit_message_text("Type the new name:", reply_markup=_back_kb(f"afee:view:{fee_id}"))
        return

    if data.startswith("afee:editamount:"):
        fee_id = int(data.removeprefix("afee:editamount:"))
        set_pending(query.from_user.id, "fee_edit_amount", fee_id=fee_id)
        await query.edit_message_text("Type the new amount (₹, whole number):",
                                      reply_markup=_back_kb(f"afee:view:{fee_id}"))
        return

    if data.startswith("afee:toggle:"):
        fee_id = int(data.removeprefix("afee:toggle:"))
        fee    = db.get_extra_fee(fee_id)
        if fee:
            db.set_extra_fee_enabled(fee_id, not fee["enabled"])
        return await _fee_view(update, context, fee_id)

    if data.startswith("afee:delete:"):
        fee_id = int(data.removeprefix("afee:delete:"))
        db.delete_extra_fee(fee_id)
        await query.answer("Deleted.")
        return await _fee_list(update, context)


# ══════════════════════════════════════════════════════════════════════════════
# COUPONS
# ══════════════════════════════════════════════════════════════════════════════

async def _coupon_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query   = update.callback_query
    coupons = db.get_all_coupons()

    lines = ["🎟 *Coupons*\n"]
    buttons = []
    if not coupons:
        lines.append("_No coupons yet._")
    for c in coupons:
        status = "🟢" if c["active"] else "⚪️"
        disc   = f"{c['discount_value']}%" if c["discount_type"] == "percent" else f"₹{c['discount_value']}"
        lines.append(f"{status} `{c['code']}` — {disc} off")
        buttons.append([InlineKeyboardButton(f"{status} {c['code']}", callback_data=f"acoup:view:{c['code']}")])

    buttons.append([InlineKeyboardButton("➕ Add Coupon", callback_data="acoup:add")])
    buttons.append([InlineKeyboardButton("⬅️ Back to Dashboard", callback_data="admin:back")])

    await query.edit_message_text(
        "\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.MARKDOWN,
    )


async def _coupon_view(update: Update, context: ContextTypes.DEFAULT_TYPE, code: str) -> None:
    query  = update.callback_query
    coupon = db.get_coupon(code)
    if not coupon:
        await query.answer("Coupon not found.", show_alert=True)
        return await _coupon_list(update, context)

    disc      = f"{coupon['discount_value']}%" if coupon["discount_type"] == "percent" else f"₹{coupon['discount_value']}"
    status    = "Active 🟢" if coupon["active"] else "Disabled ⚪️"
    expiry    = coupon["active_until"] or "Never expires"
    total_used = db.get_coupon_total_usage(code)
    text = (
        f"🎟 *{coupon['code']}*\n\n"
        f"Discount: {disc}\n"
        f"Min order: ₹{coupon['min_order_value']}\n"
        f"Expires: {expiry}\n"
        f"Max uses (per customer): {coupon['max_uses_per_customer'] or '∞'}\n"
        f"Max uses (total): {coupon['max_uses_total'] or '∞'}\n"
        f"Used so far: {total_used}\n"
        f"Status: {status}"
    )
    toggle_label = "⚪️ Disable" if coupon["active"] else "🟢 Enable"
    buttons = [
        [InlineKeyboardButton(toggle_label, callback_data=f"acoup:toggle:{code}")],
        [InlineKeyboardButton("🗑 Delete",   callback_data=f"acoup:delete:{code}")],
        [InlineKeyboardButton("⬅️ Back",     callback_data="acoup:list")],
    ]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons),
                                  parse_mode=ParseMode.MARKDOWN)


_COUPON_STEPS = [
    ("coupon_new_code",          "Type the coupon code (e.g. SAVE10):"),
    ("coupon_new_type",          "Discount type — type `percent` or `amount`:"),
    ("coupon_new_value",         "Discount value (number — % if percent, ₹ if amount):"),
    ("coupon_new_minorder",      "Minimum order value in ₹ (type 0 for no minimum):"),
    ("coupon_new_expiry_amount", "Expiry — how many? (type 0 for never expires):"),
    ("coupon_new_max_per",       "Max uses per customer (type 0 for unlimited):"),
    ("coupon_new_max_total",     "Max total uses across all customers (type 0 for unlimited):"),
]
_COUPON_STEP_INDEX = {step: i for i, (step, _) in enumerate(_COUPON_STEPS)}

_COUPON_EXPIRY_STEP_IDX = 4   # index of coupon_new_expiry_amount in _COUPON_STEPS
_COUPON_MAX_PER_STEP    = 5   # index of coupon_new_max_per (next step after expiry)


def _coupon_expiry_unit_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Minutes", callback_data="acoup:expiry_unit:minutes"),
         InlineKeyboardButton("Hours",   callback_data="acoup:expiry_unit:hours")],
        [InlineKeyboardButton("Days",    callback_data="acoup:expiry_unit:days"),
         InlineKeyboardButton("Weeks",   callback_data="acoup:expiry_unit:weeks")],
        [InlineKeyboardButton("Months",  callback_data="acoup:expiry_unit:months")],
    ])


async def handle_coupon_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Unauthorised.", show_alert=True)
        return
    await query.answer()
    data = query.data

    if data == "acoup:list":
        return await _coupon_list(update, context)

    if data == "acoup:add":
        set_pending(query.from_user.id, "coupon_new_code", draft={})
        await query.edit_message_text(
            f"➕ *Add Coupon*\n\n{_COUPON_STEPS[0][1]}",
            reply_markup=_back_kb("acoup:list"), parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data.startswith("acoup:view:"):
        return await _coupon_view(update, context, data.removeprefix("acoup:view:"))

    if data.startswith("acoup:toggle:"):
        code   = data.removeprefix("acoup:toggle:")
        coupon = db.get_coupon(code)
        if coupon:
            db.set_coupon_active(code, not coupon["active"])
        return await _coupon_view(update, context, code)

    if data.startswith("acoup:delete:"):
        code = data.removeprefix("acoup:delete:")
        db.delete_coupon(code)
        await query.answer("Deleted.")
        return await _coupon_list(update, context)

    if data.startswith("acoup:expiry_unit:"):
        unit     = data.removeprefix("acoup:expiry_unit:")
        pending  = get_pending(query.from_user.id)
        if not pending or pending["step"] != "coupon_new_expiry_unit":
            await query.answer("Session expired. Please start over.", show_alert=True)
            return
        await query.answer()
        draft  = pending.get("draft", {})
        amount = draft.get("expiry_amount", 1)
        delta_map = {
            "minutes": timedelta(minutes=amount),
            "hours":   timedelta(hours=amount),
            "days":    timedelta(days=amount),
            "weeks":   timedelta(weeks=amount),
            "months":  timedelta(days=amount * 30),
        }
        delta = delta_map.get(unit, timedelta(days=amount))
        draft["active_until"] = (datetime.now() + delta).isoformat()
        next_step, prompt = _COUPON_STEPS[_COUPON_MAX_PER_STEP]
        set_pending(query.from_user.id, next_step, draft=draft)
        await query.edit_message_text(prompt)
        return


# ══════════════════════════════════════════════════════════════════════════════
# BLOCK USERS
# ══════════════════════════════════════════════════════════════════════════════

_BLOCK_DUR_LABELS = {
    "1h":   "1 Hour",
    "6h":   "6 Hours",
    "24h":  "24 Hours",
    "7d":   "7 Days",
    "30d":  "30 Days",
    "perm": "Permanent",
}


def _block_dur_kb(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("1 Hour",      callback_data=f"ablk:dur:{user_id}:1h"),
         InlineKeyboardButton("6 Hours",     callback_data=f"ablk:dur:{user_id}:6h")],
        [InlineKeyboardButton("24 Hours",    callback_data=f"ablk:dur:{user_id}:24h"),
         InlineKeyboardButton("7 Days",      callback_data=f"ablk:dur:{user_id}:7d")],
        [InlineKeyboardButton("30 Days",     callback_data=f"ablk:dur:{user_id}:30d"),
         InlineKeyboardButton("🔒 Permanent", callback_data=f"ablk:dur:{user_id}:perm")],
        [InlineKeyboardButton("⬅️ Cancel",   callback_data="ablk:list")],
    ])


async def _block_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query   = update.callback_query
    blocked = db.get_blocked_users()
    lines   = ["🚫 *Blocked Users*\n"]
    buttons = []
    if blocked:
        for b in blocked:
            name   = b["first_name"] or ""
            uname  = f"@{b['username']}" if b["username"] else str(b["user_id"])
            until  = b["blocked_until"][:10] if b["blocked_until"] else "Permanent"
            reason = b["reason"][:25] + ("…" if len(b["reason"]) > 25 else "")
            lines.append(f"• {name} {uname} | {until} | {reason}")
            display = (name or uname)[:20]
            buttons.append([InlineKeyboardButton(
                f"🔓 Unblock {display}", callback_data=f"ablk:unblock:{b['user_id']}"
            )])
    else:
        lines.append("_No blocked users._")
    buttons.append([InlineKeyboardButton("➕ Block a User",       callback_data="ablk:add")])
    buttons.append([InlineKeyboardButton("⬅️ Back to Dashboard", callback_data="admin:back")])
    await query.edit_message_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.MARKDOWN,
    )


async def handle_block_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query    = update.callback_query
    if not _is_admin(query.from_user.id):
        await query.answer("⛔ Unauthorised.", show_alert=True)
        return
    await query.answer()
    data     = query.data
    admin_id = query.from_user.id

    if data == "ablk:list":
        return await _block_list(update, context)

    if data == "ablk:add":
        set_pending(admin_id, "block_target_id")
        await query.edit_message_text(
            "🚫 *Block a User*\n\nType the user's Telegram ID (numeric):",
            reply_markup=_back_kb("ablk:list"),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data.startswith("ablk:order:"):
        order_id = int(data.removeprefix("ablk:order:"))
        order    = db.get_order(order_id)
        if not order:
            await query.answer("Order not found.", show_alert=True)
            return
        uid = order["user_id"]
        await query.message.reply_text(
            f"🚫 *Block User {uid}?*\n\nSelect how long to block:",
            reply_markup=_block_dur_kb(uid),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data.startswith("ablk:dur:"):
        parts    = data.split(":")          # ["ablk", "dur", "<uid>", "<code>"]
        uid      = int(parts[2])
        dur_code = parts[3]
        set_pending(admin_id, "block_reason", block_uid=uid, block_duration=dur_code)
        await query.edit_message_text(
            f"🚫 *Block User {uid}*\nDuration: *{_BLOCK_DUR_LABELS.get(dur_code, dur_code)}*\n\n"
            "Type the reason for blocking:",
            reply_markup=_back_kb("ablk:list"),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if data.startswith("ablk:unblock:"):
        uid = int(data.removeprefix("ablk:unblock:"))
        db.unblock_user(uid)
        await query.answer("✅ User unblocked.", show_alert=True)
        return await _block_list(update, context)


# ══════════════════════════════════════════════════════════════════════════════
# Pending-text dispatcher — shared MessageHandler for all admin text steps
# ══════════════════════════════════════════════════════════════════════════════

async def handle_pending_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    admin_id = update.effective_user.id
    pending  = get_pending(admin_id)
    if not pending:
        return  # not our concern — let other handlers process this update

    step = pending["step"]
    text = (update.message.text or "").strip()

    # ── Block user ───────────────────────────────────────────────────────────
    if step == "block_target_id":
        if not text.isdigit():
            await update.message.reply_text("⚠️ Please type a valid numeric Telegram user ID.")
            return
        uid = int(text)
        clear_pending(admin_id)
        await update.message.reply_text(
            f"🚫 *Block User {uid}*\n\nSelect how long to block:",
            reply_markup=_block_dur_kb(uid),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if step == "block_reason":
        uid      = pending["block_uid"]
        dur_code = pending["block_duration"]
        db.block_user(uid, text, dur_code)
        clear_pending(admin_id)
        await update.message.reply_text(
            f"✅ *User {uid} blocked* for *{_BLOCK_DUR_LABELS.get(dur_code, dur_code)}*.\n"
            f"Reason: _{text}_",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # ── UPI ID change ────────────────────────────────────────────────────────
    if step == "change_upi_id":
        new_upi = text.strip()
        if new_upi.lower() == "none":
            db.set_upi_id("")
            clear_pending(admin_id)
            await update.message.reply_text("✅ UPI ID removed. UPI payments are now disabled.")
        else:
            db.set_upi_id(new_upi)
            clear_pending(admin_id)
            await update.message.reply_text(
                f"✅ UPI ID updated to `{new_upi}`", parse_mode=ParseMode.MARKDOWN,
            )
        return

    # ── Menu items ───────────────────────────────────────────────────────────
    if step == "menu_add_name":
        set_pending(admin_id, "menu_add_price", name=text)
        await update.message.reply_text(f"Price for *{text}* (₹, whole number):",
                                        parse_mode=ParseMode.MARKDOWN)
        return

    if step == "menu_add_price":
        if not text.isdigit():
            await update.message.reply_text("⚠️ Please type a whole number, e.g. 20")
            return
        key = db.add_menu_item(pending["name"], int(text))
        clear_pending(admin_id)
        await update.message.reply_text(
            f"✅ Added *{pending['name']}* — ₹{text}", parse_mode=ParseMode.MARKDOWN,
        )
        return

    if step == "menu_edit_name":
        db.update_menu_item(pending["item_key"], name=text)
        clear_pending(admin_id)
        await update.message.reply_text(f"✅ Name updated to *{text}*", parse_mode=ParseMode.MARKDOWN)
        return

    if step == "menu_edit_price":
        if not text.isdigit():
            await update.message.reply_text("⚠️ Please type a whole number, e.g. 20")
            return
        db.update_menu_item(pending["item_key"], price=int(text))
        clear_pending(admin_id)
        await update.message.reply_text(f"✅ Price updated to ₹{text}")
        return

    if step == "menu_edit_emoji":
        emoji = text.strip().split()[0] if text.strip() else ""
        if not emoji:
            await update.message.reply_text("⚠️ Please send an emoji, e.g. 🍜")
            return
        db.update_menu_item(pending["item_key"], emoji=emoji)
        clear_pending(admin_id)
        await update.message.reply_text(f"✅ Emoji updated to {emoji}")
        return

    # ── Extra fees ───────────────────────────────────────────────────────────
    if step == "fee_add_name":
        set_pending(admin_id, "fee_add_amount", name=text)
        await update.message.reply_text(f"Amount for *{text}* (₹, whole number):",
                                        parse_mode=ParseMode.MARKDOWN)
        return

    if step == "fee_add_amount":
        if not text.lstrip("-").isdigit():
            await update.message.reply_text("⚠️ Please type a whole number, e.g. 10")
            return
        db.add_extra_fee(pending["name"], int(text))
        clear_pending(admin_id)
        await update.message.reply_text(
            f"✅ Added fee *{pending['name']}* — ₹{text} (currently OFF, enable it from the Extra Fees menu)",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if step == "fee_edit_name":
        db.update_extra_fee(pending["fee_id"], name=text)
        clear_pending(admin_id)
        await update.message.reply_text(f"✅ Name updated to *{text}*", parse_mode=ParseMode.MARKDOWN)
        return

    if step == "fee_edit_amount":
        if not text.lstrip("-").isdigit():
            await update.message.reply_text("⚠️ Please type a whole number, e.g. 10")
            return
        db.update_extra_fee(pending["fee_id"], amount=int(text))
        clear_pending(admin_id)
        await update.message.reply_text(f"✅ Amount updated to ₹{text}")
        return

    # ── Coupons (multi-step creation) ───────────────────────────────────────
    if step in _COUPON_STEP_INDEX:
        draft = pending.get("draft", {})
        idx   = _COUPON_STEP_INDEX[step]

        if step == "coupon_new_code":
            code = text.upper()
            if db.get_coupon(code):
                await update.message.reply_text("⚠️ That code already exists. Type a different code:")
                return
            draft["code"] = code

        elif step == "coupon_new_type":
            if text.lower() not in ("percent", "amount"):
                await update.message.reply_text("⚠️ Type `percent` or `amount`.")
                return
            draft["discount_type"] = text.lower()

        elif step == "coupon_new_value":
            if not text.isdigit():
                await update.message.reply_text("⚠️ Please type a number.")
                return
            draft["discount_value"] = int(text)

        elif step == "coupon_new_minorder":
            if not text.isdigit():
                await update.message.reply_text("⚠️ Please type a number (0 for none).")
                return
            draft["min_order_value"] = int(text)

        elif step == "coupon_new_expiry_amount":
            if not text.isdigit():
                await update.message.reply_text("⚠️ Please type a number (0 for never expires).")
                return
            amount = int(text)
            if amount == 0:
                draft["active_until"] = None
                # Skip to coupon_new_max_per directly (unit selection not needed)
                next_step, prompt = _COUPON_STEPS[_COUPON_MAX_PER_STEP]
                set_pending(admin_id, next_step, draft=draft)
                await update.message.reply_text(prompt)
                return
            else:
                draft["expiry_amount"] = amount
                set_pending(admin_id, "coupon_new_expiry_unit", draft=draft)
                await update.message.reply_text(
                    f"Select the time unit for *{amount}*:",
                    reply_markup=_coupon_expiry_unit_kb(),
                    parse_mode=ParseMode.MARKDOWN,
                )
                return

        elif step == "coupon_new_max_per":
            if not text.isdigit():
                await update.message.reply_text("⚠️ Please type a number (0 for unlimited).")
                return
            draft["max_uses_per_customer"] = int(text)

        elif step == "coupon_new_max_total":
            if not text.isdigit():
                await update.message.reply_text("⚠️ Please type a number (0 for unlimited).")
                return
            draft["max_uses_total"] = int(text)

        next_idx = idx + 1
        if next_idx < len(_COUPON_STEPS):
            next_step, prompt = _COUPON_STEPS[next_idx]
            set_pending(admin_id, next_step, draft=draft)
            await update.message.reply_text(prompt)
            return

        # Final step done — create the coupon
        db.create_coupon(
            code                   = draft["code"],
            discount_type          = draft["discount_type"],
            discount_value         = draft["discount_value"],
            min_order_value        = draft["min_order_value"],
            active_until           = draft["active_until"],
            max_uses_total         = draft["max_uses_total"],
            max_uses_per_customer  = draft["max_uses_per_customer"],
        )
        clear_pending(admin_id)
        await update.message.reply_text(f"✅ Coupon *{draft['code']}* created!", parse_mode=ParseMode.MARKDOWN)
        return
