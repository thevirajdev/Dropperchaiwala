"""
payment.py — UPI QR generation and payment flow helpers.
"""

import logging
from io import BytesIO

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from config import UPI_NAME
from utils import remember_customer_button_msg

logger = logging.getLogger(__name__)


# ── QR generation ──────────────────────────────────────────────────────────────

def _upi_url(upi_id: str, amount: int, order_id: int) -> str:
    name = UPI_NAME.replace(" ", "%20")
    note = f"DROPPER%20Order%20{order_id}"
    return f"upi://pay?pa={upi_id}&pn={name}&am={amount}&cu=INR&tn={note}"


def generate_upi_qr(upi_id: str, amount: int, order_id: int) -> BytesIO | None:
    """Return a PNG BytesIO of the UPI QR code, or None if unavailable."""
    if not upi_id:
        return None
    try:
        import qrcode                                       # noqa: PLC0415
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        qr.add_data(_upi_url(upi_id, amount, order_id))
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return buf
    except Exception as e:
        logger.error("QR generation failed: %s", e)
        return None


# ── Send payment request ───────────────────────────────────────────────────────

from state_store import get_state, set_state, delete_state

_PHOTO_NAMESPACE = "photo_orders"


async def send_payment_request(
    context: ContextTypes.DEFAULT_TYPE,
    customer_id: int,
    order_id: int,
    amount: int,
) -> None:
    """Send a payment request to the customer with QR + UPI/COD buttons."""
    import database as db

    upi_id      = db.get_upi_id()
    cod_enabled = db.is_cod_enabled()

    buttons = []
    if upi_id:
        buttons.append([InlineKeyboardButton("✅ I've Paid via UPI", callback_data=f"pay:upi:{order_id}")])
    if cod_enabled:
        buttons.append([InlineKeyboardButton("💵 Cash on Delivery",  callback_data=f"pay:cod:{order_id}")])

    if not buttons:
        # Fallback: no payment method available — admin should configure at least one
        buttons.append([InlineKeyboardButton("💵 Cash on Delivery", callback_data=f"pay:cod:{order_id}")])

    keyboard = InlineKeyboardMarkup(buttons)

    qr_buf = generate_upi_qr(upi_id, amount, order_id) if upi_id else None

    upi_line = (
        f"Scan the QR above *or* pay to UPI ID: `{upi_id}`\n\n"
        if upi_id else ""
    )
    cod_line = (
        "Or choose 💵 *Cash on Delivery* to pay at the door."
        if cod_enabled else ""
    )
    body = (
        f"💳 *Payment for Order #{order_id}*\n\n"
        f"Amount: *₹{amount}*\n\n"
        f"{upi_line}"
        "After paying, press ✅ *I've Paid via UPI*.\n"
        f"{cod_line}"
    ).strip()

    try:
        if qr_buf:
            sent = await context.bot.send_photo(
                chat_id      = customer_id,
                photo        = qr_buf,
                caption      = body,
                reply_markup = keyboard,
                parse_mode   = "Markdown",
            )
            set_state(_PHOTO_NAMESPACE, order_id, True)
        else:
            sent = await context.bot.send_message(
                chat_id      = customer_id,
                text         = body,
                reply_markup = keyboard,
                parse_mode   = "Markdown",
            )
        remember_customer_button_msg(order_id, customer_id, sent.message_id)
    except Exception as e:
        logger.error("Failed to send payment request to %s: %s", customer_id, e)


# ── Payment callback ───────────────────────────────────────────────────────────

async def handle_payment_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handles:
        pay:upi:<order_id>  – customer claims UPI payment done
        pay:cod:<order_id>  – customer chose Cash on Delivery
    """
    query = update.callback_query
    await query.answer()

    parts    = query.data.split(":")
    method   = parts[1]        # upi | cod
    order_id = int(parts[2])
    user_id  = query.from_user.id

    import database as db
    from config import ADMIN_ID

    order = db.get_order(order_id)
    if not order or order["user_id"] != user_id:
        await query.message.reply_text("⚠️ Order not found.")
        return

    db.set_payment_method(order_id, method)

    is_photo = bool(get_state(_PHOTO_NAMESPACE, order_id, False))

    if method == "upi":
        ack_text = (
            f"✅ *Payment noted for Order #{order_id}!*\n\n"
            "We'll verify and confirm your order shortly. 🙏"
        )
        admin_note = (
            f"💳 *UPI Payment Claimed* — Order #{order_id}\n\n"
            f"Customer says they paid *₹{order['total']}* via UPI.\n"
            "Please verify in your UPI app before accepting."
        )
    else:  # cod
        ack_text = (
            f"💵 *Cash on Delivery — Order #{order_id}*\n\n"
            f"Please keep *₹{order['total']}* ready. "
            "Our delivery agent will collect it."
        )
        admin_note = (
            f"💵 *COD Selected* — Order #{order_id}\n\n"
            f"Customer chose *Cash on Delivery* (₹{order['total']}).\n"
            "Collect payment at the door."
        )

    # Edit the original payment message (caption for photo, text for plain message)
    try:
        if is_photo:
            await query.edit_message_caption(
                caption    = ack_text,
                parse_mode = "Markdown",
            )
        else:
            await query.edit_message_text(
                text       = ack_text,
                parse_mode = "Markdown",
            )
    except Exception as e:
        logger.warning("Could not edit payment message: %s", e)
        await query.message.reply_text(ack_text, parse_mode="Markdown")

    # Remove from tracking set
    delete_state(_PHOTO_NAMESPACE, order_id)

    # Notify admin
    try:
        await context.bot.send_message(
            chat_id    = ADMIN_ID,
            text       = admin_note,
            parse_mode = "Markdown",
        )
    except Exception as e:
        logger.warning("Could not notify admin of payment: %s", e)
