"""Telegram webhook entrypoint for Vercel.

Keep one PTB Application per warm serverless instance. Rebuilding it for every
callback made Telegram callback queries expire before they could be answered.
"""
import asyncio
import hmac
import logging
import os
from time import perf_counter

from fastapi import FastAPI, HTTPException, Request
from telegram import Update

from bot import build_application
from database import init_db
from pgcompat import connect

logger = logging.getLogger(__name__)
# httpx logs request URLs at INFO; Telegram bot tokens are part of those URLs.
# Never emit those request lines into Vercel runtime logs.
for _name in ("httpx", "httpcore", "telegram.request"):
    logging.getLogger(_name).setLevel(logging.WARNING)

app = FastAPI()
_application = None
_application_lock = asyncio.Lock()
_update_lock = asyncio.Lock()
_db_initialized = False


async def _get_application():
    """Initialize the Telegram application once per warm Python instance."""
    global _application
    if _application is not None:
        return _application
    async with _application_lock:
        if _application is None:
            started = perf_counter()
            logger.warning("Bot cold start: initializing application")
            instance = build_application()
            await instance.initialize()
            # Application.initialize() does NOT invoke PTB's post_init hook.
            # Vercel calls process_update directly instead of run_polling().
            # Register scoped /admin command explicitly on each cold instance.
            if instance.post_init:
                await instance.post_init(instance)
            await instance.start()
            _application = instance
            logger.warning("Bot application ready in %.0f ms", (perf_counter() - started) * 1000)
    return _application


@app.get("/")
async def health():
    return {"ok": True, "service": "dropperchaiwala-webhook"}


@app.post("/")
async def telegram_webhook(request: Request):
    global _db_initialized
    request_started = perf_counter()
    stage = request_started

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

    async with _update_lock:
        try:
            if not _db_initialized:
                init_db()
                _db_initialized = True
            db_init_ms = (perf_counter() - stage) * 1000
            stage = perf_counter()

            with connect() as conn:
                inserted = conn.execute(
                    "INSERT INTO telegram_updates(update_id, processed_at) "
                    "VALUES (%s, NULL) ON CONFLICT DO NOTHING RETURNING update_id",
                    (update_id,),
                ).fetchone()
                if not inserted:
                    return {"ok": True, "duplicate": True}

            dedupe_ms = (perf_counter() - stage) * 1000
            stage = perf_counter()

            application = await _get_application()
            update = Update.de_json(payload, application.bot)
            await application.process_update(update)
            await application.update_persistence()

            handler_ms = (perf_counter() - stage) * 1000
            stage = perf_counter()

            with connect() as conn:
                conn.execute(
                    "UPDATE telegram_updates SET processed_at=CURRENT_TIMESTAMP "
                    "WHERE update_id=%s",
                    (update_id,),
                )

            total_ms = (perf_counter() - request_started) * 1000
            logger.warning(
                "Update %s timings: db_init=%.0fms dedupe=%.0fms handler=%.0fms "
                "finalize=%.0fms total=%.0fms",
                update_id, db_init_ms, dedupe_ms, handler_ms,
                (perf_counter() - stage) * 1000, total_ms,
            )
            return {"ok": True}
        except Exception:
            try:
                with connect() as conn:
                    conn.execute(
                        "DELETE FROM telegram_updates "
                        "WHERE update_id=%s AND processed_at IS NULL",
                        (update_id,),
                    )
            except Exception:
                logger.exception("Could not release failed update %s", update_id)
            logger.exception("Telegram update %s failed", update_id)
            raise HTTPException(status_code=500, detail="Update processing failed")
