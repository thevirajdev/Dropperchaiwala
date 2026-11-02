"""
config.py — Central configuration for DROPPER Chai Wala bot.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# ── Bot credentials ────────────────────────────────────────────────────────────
BOT_TOKEN: str = os.environ.get("BOT_TOKEN", "")
ADMIN_ID: int  = int(os.environ.get("ADMIN_ID", "0"))

# ── UPI Payment ────────────────────────────────────────────────────────────────
# Set UPI_ID in Replit Secrets (e.g. yourname@upi or phone@paytm).
# If left blank, QR code is skipped and only COD is shown.
UPI_ID:   str = os.environ.get("UPI_ID",   "aditya65156@okhdfcbank")
UPI_NAME: str = os.environ.get("UPI_NAME", "DROPPER Chai Wala")

# ── Menu items (seed data only) ──────────────────────────────────────────────────
# NOTE: The live menu is now stored in the database and managed entirely from
# Telegram (Admin Dashboard → 🍽 Manage Menu). This dict is ONLY used once, to
# seed the `menu_items` table the very first time the bot starts against a
# fresh database. After that, editing this dict has no effect — use the bot.
# Key  : short slug (kept for the seed row's item_key; new items get auto-slugged)
# name : display name shown to customer
# price: price in ₹ (integer)

MENU_ITEMS: dict[str, dict] = {
    "tea": {
        "name": "Tea",
        "price": 15,
        "emoji": "☕"
    },
    "coffee": {
        "name": "Coffee",
        "price": 20,
        "emoji": "☕"
    },
    "special_biscuit": {
        "name": "Special Biscuit",
        "price": 10,
        "emoji": "🍪"
    },
    "good_day": {
        "name": "Good Day",
        "price": 6,
        "emoji": "🍪"
    },
    "maggie": {
        "name": "Maggie",
        "price": 35,
        "emoji": "🍜"
    },
    "cheese_macaroni": {
        "name": "Cheese Macaroni",
        "price": 49,
        "emoji": "🧀"
    }
}

# ── Order settings ─────────────────────────────────────────────────────────────
# Quick-select buttons shown for quantity
QUANTITY_OPTIONS: list[int] = [1, 2, 3, 4, 5]

# Maximum quantity a user can type manually
MAX_QTY: int = 5

# Regex pattern for valid room numbers (e.g. 101A, 309C, 12B, G05)
ROOM_NUMBER_PATTERN: str = r"^[A-Za-z0-9]{2,6}$"

# Max active (pending/accepted) orders per user at any time
MAX_ACTIVE_ORDERS_PER_USER: int = 3

# ── Paths ──────────────────────────────────────────────────────────────────────
DB_PATH: str = "orders.db"

# ── Kitchen status ─────────────────────────────────────────────────────────────
# This flag is toggled by admin at runtime and stored in the DB.
# Default on first launch is OPEN.
DEFAULT_KITCHEN_OPEN: bool = True
