# ☕ DROPPER Chai Wala — Telegram Ordering Bot

A production-ready Telegram bot that lets hostel students order tea, coffee, and snacks directly via Telegram, with instant admin notifications and full order lifecycle management.

---

## Features

| Feature | Description |
|---|---|
| 📦 Ordering flow | Product → Quantity → Room → Note → Confirm |
| 🛎 Admin notifications | Instant alert with Accept / Reject / Deliver buttons |
| 📜 My Orders | Customers see all order history with status |
| 🔁 Repeat Last Order | One-tap reorder |
| ⭐ Favorites | Save preferred items |
| 🟢/🔴 Kitchen Toggle | Admin can open/close the kitchen at any time |
| 🎛 Admin Dashboard | Today's stats, revenue, pending orders, sales report |
| 🚫 Spam prevention | One active order per user at a time |
| ✅ Room validation | Regex-based room number check |

---

## Project Structure

```
telegram-bot/
├── bot.py           # Entry point — start the bot here
├── handlers.py      # ConversationHandler (user ordering flow)
├── admin.py         # Admin commands and order management
├── database.py      # SQLite layer (auto-creates tables)
├── config.py        # Menu items, settings, env vars
├── utils.py         # Formatting and validation helpers
├── requirements.txt
├── .env.example
└── README.md
```

---

## Setup

### 1. Create a Telegram bot

1. Message [@BotFather](https://t.me/BotFather) on Telegram.
2. Send `/newbot` and follow the prompts.
3. Copy the **Bot Token**.

### 2. Get your Telegram User ID

Message [@userinfobot](https://t.me/userinfobot) — it replies with your numeric user ID.

### 3. Configure environment variables

```bash
cp .env.example .env
# Edit .env and fill in BOT_TOKEN and ADMIN_ID
```

### 4. Install dependencies

```bash
cd telegram-bot
pip install -r requirements.txt
```

### 5. Run the bot

```bash
python bot.py
```

The SQLite database (`orders.db`) is created automatically on first run.

---

## Deployment

### Replit

1. Add `BOT_TOKEN` and `ADMIN_ID` to **Secrets** (not `.env`).
2. Set the **Run command** to `cd telegram-bot && python bot.py`.
3. Enable **Always On** to keep the bot running.

### Render / Railway

1. Add environment variables in the dashboard.
2. Set build command: `pip install -r telegram-bot/requirements.txt`
3. Set start command: `cd telegram-bot && python bot.py`

---

## Adding / Editing Menu Items

Open `config.py` and edit `MENU_ITEMS`:

```python
MENU_ITEMS = {
    "tea": {"name": "Tea ☕", "price": 15, "emoji": "☕"},
    # Add a new item:
    "samosa": {"name": "Samosa 🥟", "price": 12, "emoji": "🥟"},
}
```

No other file needs to change.

---

## Admin Commands

| Command | Description |
|---|---|
| `/admin` | Open admin dashboard |
| Accept button | Mark order as accepted, notify customer |
| Reject button | Cancel order, notify customer |
| Delivered button | Mark as delivered, send thank-you message |
| Kitchen toggle | Open/close the kitchen for new orders |

---

## Environment Variables

| Variable | Description |
|---|---|
| `BOT_TOKEN` | Telegram Bot Token from @BotFather |
| `ADMIN_ID` | Your Telegram numeric user ID |

---

## Business Rules

- **Room delivery only** — no home delivery.
- **One active order per user** — prevents order spam.
- **Room number validation** — 2–6 alphanumeric characters.
- **Kitchen open/closed mode** — admin can toggle at runtime.

---

## License

MIT — build freely, deliver hot. ☕
