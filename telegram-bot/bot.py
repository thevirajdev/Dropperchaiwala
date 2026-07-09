"""
bot.py — Entry point for DROPPER Chai Wala Telegram bot.

Run:
    python bot.py
"""

import logging
import sys

from telegram import BotCommand
from telegram.ext import Application

from config import BOT_TOKEN
from database import init_db
from handlers import build_user_conversation
from admin import get_admin_handlers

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


# ── Bot commands (shown in the Telegram menu) ──────────────────────────────────

USER_COMMANDS = [
    BotCommand("start",  "Open main menu"),
    BotCommand("cancel", "Cancel current action"),
]

ADMIN_COMMANDS = USER_COMMANDS + [
    BotCommand("admin",  "Open admin dashboard"),
]


# ── Post-init: set command list ────────────────────────────────────────────────

async def post_init(application: Application) -> None:
    from config import ADMIN_ID
    await application.bot.set_my_commands(USER_COMMANDS)
    # Set a richer command list for the admin
    try:
        await application.bot.set_my_commands(
            ADMIN_COMMANDS,
            scope={"type": "chat", "chat_id": ADMIN_ID},
        )
    except Exception as e:
        logger.warning("Could not set admin command scope: %s", e)
    logger.info("Bot commands registered.")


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

    # Register handlers (order matters — more specific first)
    for handler in get_admin_handlers():
        app.add_handler(handler)

    app.add_handler(build_user_conversation())

    logger.info("Starting polling …")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
