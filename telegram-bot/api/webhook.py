"""Telegram webhook entrypoint for Vercel."""
import hmac
import logging
import os
from fastapi import FastAPI, Request, HTTPException
from telegram import Bot, Update
from bot import build_application
from database import init_db
from pgcompat import connect

logger = logging.getLogger(__name__)
app = FastAPI()

@app.get("/")
async def health():
    return {"ok": True, "service": "dropperchaiwala-webhook"}


@app.post("/setup-webhook")
async def setup_webhook(request: Request):
    secret = os.environ.get("WEBHOOK_SECRET", "")
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(secret, supplied):
        raise HTTPException(status_code=403, detail="Forbidden")
    base_url = os.environ.get("WEBHOOK_URL", "").rstrip("/")
    if not base_url:
        raise HTTPException(status_code=503, detail="WEBHOOK_URL is not configured")
    bot = Bot(os.environ["BOT_TOKEN"])
    await bot.initialize()
    try:
        result = await bot.set_webhook(
            url=base_url,
            secret_token=secret,
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=False,
        )
        return {"ok": bool(result), "url": base_url}
    finally:
        await bot.shutdown()

@app.post("/")
async def telegram_webhook(request: Request):
    secret = os.environ.get("WEBHOOK_SECRET", "")
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(secret, supplied):
        raise HTTPException(status_code=403, detail="Forbidden")

    if not os.environ.get("BOT_TOKEN") or not os.environ.get("ADMIN_ID"):
        raise HTTPException(status_code=503, detail="Bot credentials are not configured")

    payload = await request.json()
    update_id = payload.get("update_id")
    if not isinstance(update_id, int):
        raise HTTPException(status_code=400, detail="Invalid Telegram update")

    init_db()
    with connect() as conn:
        inserted = conn.execute(
            "INSERT INTO telegram_updates(update_id, processed_at) VALUES (%s, NULL) ON CONFLICT DO NOTHING RETURNING update_id",
            (update_id,),
        ).fetchone()
        if not inserted:
            return {"ok": True, "duplicate": True}

    application = build_application()
    started = False
    try:
        await application.initialize()
        await application.start()
        started = True
        update = Update.de_json(payload, application.bot)
        await application.process_update(update)
        await application.update_persistence()
        with connect() as conn:
            conn.execute("UPDATE telegram_updates SET processed_at=CURRENT_TIMESTAMP WHERE update_id=%s", (update_id,))
        return {"ok": True}
    except Exception:
        with connect() as conn:
            conn.execute("DELETE FROM telegram_updates WHERE update_id=%s AND processed_at IS NULL", (update_id,))
        logger.exception("Telegram update %s failed", update_id)
        raise HTTPException(status_code=500, detail="Update processing failed")
    finally:
        try:
            if started:
                await application.stop()
            await application.shutdown()
        except Exception:
            logger.exception("Application shutdown failed")
