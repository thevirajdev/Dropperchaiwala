"""
bot.py — Entry point for DROPPER Chai Wala Telegram bot.

Run:
    python bot.py
"""

import asyncio
import logging
import sys
import traceback

from telegram import BotCommand, Update
from telegram.error import Conflict, NetworkError, TimedOut
from telegram.ext import (
    Application, ContextTypes, MessageHandler, CallbackQueryHandler, filters,
)

from config import BOT_TOKEN
from database import init_db
from handlers import build_user_conversation, handle_check_joined
from admin import get_admin_handlers
from admin_extras import (
    handle_menu_callback, handle_fee_callback, handle_coupon_callback,
    handle_block_callback, handle_pending_text,
)
from admin_state import has_pending
from telegram.ext.filters import MessageFilter
from chat import handle_chat_callback, forward_chat_message, is_in_chat
from payment import handle_payment_callback
from rating import handle_rating_callback, handle_rating_comment_text, has_pending_comment

# ── Logging ────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level    = logging.INFO,
    format   = "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers = [
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)


# ── Bot commands ───────────────────────────────────────────────────────────────

USER_COMMANDS = [
    BotCommand("start",  "Open main menu"),
    BotCommand("cancel", "Cancel current action"),
]

ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand("admin",  "Open admin dashboard"),
]


async def post_init(application: Application) -> None:
    from config import ADMIN_ID
    await application.bot.set_my_commands(USER_COMMANDS)
    try:
        await application.bot.set_my_commands(
            ADMIN_COMMANDS,
            scope={"type": "chat", "chat_id": ADMIN_ID},
        )
    except Exception as e:
        logger.warning("Could not set admin command scope: %s", e)
    logger.info("Bot commands registered.")


# ── Chat message interceptor ───────────────────────────────────────────────────

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Global error handler — catches all exceptions raised inside handlers.

    • Conflict (409): another bot instance is polling. Log clearly and exit so
      this duplicate kills itself instead of spamming retries.
    • NetworkError / TimedOut: transient connectivity issue, PTB retries automatically.
    • Anything else: log the full traceback so we can debug it.
    """
    err = context.error

    if isinstance(err, Conflict):
        logger.critical(
            "409 CONFLICT — another bot instance is already running. "
            "Stop all other instances (Replit workflow, AWS server, local) "
            "and keep only ONE running. Shutting this instance down."
        )
        sys.exit(1)

    if isinstance(err, (NetworkError, TimedOut)):
        logger.warning("Transient network error (will retry): %s", err)
        return

    # For all other errors: log the full traceback
    tb = "".join(traceback.format_exception(type(err), err, err.__traceback__))
    logger.error("Unhandled exception in handler:\n%s", tb)

    # Notify user that something went wrong (if the error came from a user action)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "⚠️ An internal error occurred. Please try again or type /start."
            )
        except Exception:
            pass


class _HasPendingAdminStep(MessageFilter):
    """Matches only when the sender has an active admin pending-input step."""

    def filter(self, message):
        user = message.from_user
        return bool(user) and has_pending(user.id)


class _HasPendingRatingComment(MessageFilter):
    """Matches only when the sender just rated an order and may add a comment."""

    def filter(self, message):
        user = message.from_user
        return bool(user) and has_pending_comment(user.id)


# ── Chat message interceptor ───────────────────────────────────────────────────

async def _maybe_forward_chat(update, context):
    """
    If the sender is in chat mode, forward their message to their partner.
    This handler sits at group=1, so the ConversationHandler (group=0) takes
    priority — if the user is mid-order they won't accidentally trigger chat.
    Skip forwarding if the admin has a pending input step (e.g. editing a
    menu emoji) to avoid the message going to both the pending handler and chat.
    """
    if update.message and is_in_chat(update.effective_user.id):
        if has_pending(update.effective_user.id):
            return
        await forward_chat_message(update, context)


# ── Main ───────────────────────────────────────────────────────────────────────

def build_application():
    """Build the Telegram application for webhook or local polling."""
    from persistence import PostgresPersistence
    logger.info("Building Telegram application …")
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .persistence(PostgresPersistence())
        .build()
    )
    # ── Global error handler ───────────────────────────────────────────────────
    app.add_error_handler(error_handler)

    # ── Group 0: admin handlers (most specific patterns first) ─────────────────
    for handler in get_admin_handlers():
        app.add_handler(handler, group=0)

    # ── Group 0: payment callbacks ─────────────────────────────────────────────
    app.add_handler(
        CallbackQueryHandler(handle_payment_callback, pattern=r"^pay:(upi|cod):\d+$"),
        group=0,
    )

    # ── Group 0: chat callbacks ────────────────────────────────────────────────
    app.add_handler(
        CallbackQueryHandler(
            handle_chat_callback,
            pattern=r"^chat:(start|reply_to_admin|reply_to_customer|stop)(?::\d+)?$",
        ),
        group=0,
    )

    # ── Group 0: group-join verification button ────────────────────────────────
    app.add_handler(
        CallbackQueryHandler(handle_check_joined, pattern=r"^check_joined$"),
        group=0,
    )

    # ── Group 0: admin menu/fee/coupon/block management callbacks ──────────────
    app.add_handler(CallbackQueryHandler(handle_menu_callback,   pattern=r"^amenu:"), group=0)
    app.add_handler(CallbackQueryHandler(handle_fee_callback,    pattern=r"^afee:"),  group=0)
    app.add_handler(CallbackQueryHandler(handle_coupon_callback, pattern=r"^acoup:"), group=0)
    app.add_handler(CallbackQueryHandler(handle_block_callback,  pattern=r"^ablk:"),  group=0)

    # ── Group 0: post-delivery rating callbacks ─────────────────────────────────
    app.add_handler(CallbackQueryHandler(handle_rating_callback, pattern=r"^rate:(star|skip):"), group=0)

    # ── Group 0: admin pending-text dispatcher ──────────────────────────────────
    # Only fires when the admin has an active pending step (see admin_state.py),
    # so it never intercepts updates meant for the customer ordering flow below.
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & _HasPendingAdminStep(), handle_pending_text),
        group=0,
    )

    # ── Group 0: post-delivery rating comment dispatcher ────────────────────────
    # Only fires for a customer who just tapped a star rating and may add a
    # free-text comment next — never intercepts normal ordering messages.
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & _HasPendingRatingComment(), handle_rating_comment_text),
        group=0,
    )

    # ── Group 0: user ordering ConversationHandler ─────────────────────────────
    app.add_handler(build_user_conversation(), group=0)

    # ── Group 1: chat message forwarder (lower priority — catches text + attachments) ──
    _CHAT_MEDIA = (
        filters.TEXT & ~filters.COMMAND
        | filters.PHOTO
        | filters.Document.ALL
        | filters.VOICE
        | filters.VIDEO
        | filters.VIDEO_NOTE
        | filters.Sticker.ALL
        | filters.AUDIO
    )
    app.add_handler(
        MessageHandler(_CHAT_MEDIA, _maybe_forward_chat),
        group=1,
    )

    return app


def main() -> None:
    logger.info("Initialising database …")
    init_db()
    app = build_application()
    logger.info("Starting polling …")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    # Python 3.10+ no longer auto-creates an event loop via get_event_loop();
    # Python 3.14 raises RuntimeError if none exists. Create one explicitly so
    # python-telegram-bot's internal asyncio.get_event_loop() call always works.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    main()
