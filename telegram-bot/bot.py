"""
bot.py — Entry point for DROPPER Chai Wala Telegram bot.

Run:
    python bot.py
"""

import asyncio
import logging
import sys

from telegram import BotCommand
from telegram.ext import (
    Application, MessageHandler, CallbackQueryHandler, filters,
)

from config import BOT_TOKEN
from database import init_db
from handlers import build_user_conversation
from admin import get_admin_handlers
from chat import handle_chat_callback, forward_chat_message, is_in_chat
from payment import handle_payment_callback

# ── Logging ────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level    = logging.INFO,
    format   = "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers = [
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("bot.log", encoding="utf-8"),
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

async def _maybe_forward_chat(update, context):
    """
    If the sender is in chat mode, forward their message to their partner.
    This handler sits at group=1, so the ConversationHandler (group=0) takes
    priority — if the user is mid-order they won't accidentally trigger chat.
    """
    if update.message and is_in_chat(update.effective_user.id):
        await forward_chat_message(update, context)


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    logger.info("Initialising database …")
    init_db()

    logger.info("Building Telegram application …")
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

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

    # ── Group 0: user ordering ConversationHandler ─────────────────────────────
    app.add_handler(build_user_conversation(), group=0)

    # ── Group 1: chat message forwarder (lower priority — catches everything) ──
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, _maybe_forward_chat),
        group=1,
    )

    logger.info("Starting polling …")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    # Python 3.10+ no longer auto-creates an event loop via get_event_loop();
    # Python 3.14 raises RuntimeError if none exists. Create one explicitly so
    # python-telegram-bot's internal asyncio.get_event_loop() call always works.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    main()
