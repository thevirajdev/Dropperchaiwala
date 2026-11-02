"""Register the Telegram webhook after deploying to Vercel."""
import asyncio
import os
from telegram import Bot, Update

async def main():
    token = os.environ["BOT_TOKEN"]
    secret = os.environ["WEBHOOK_SECRET"]
    base_url = os.environ["WEBHOOK_URL"].rstrip("/")
    bot = Bot(token)
    await bot.initialize()
    try:
        result = await bot.set_webhook(
            url=base_url + "/api/webhook",
            secret_token=secret,
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=False,
        )
        print("Webhook registered:", result)
    finally:
        await bot.shutdown()

if __name__ == "__main__":
    asyncio.run(main())
