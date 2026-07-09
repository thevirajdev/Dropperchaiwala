# DROPPER Chai Wala

A production-ready Telegram ordering bot for a hostel tea service. Students order tea, coffee, and snacks via Telegram; orders reach the admin instantly with Accept / Reject / Delivered controls.

## Run & Operate

- **Bot workflow**: `DROPPER Chai Wala Bot` — `cd telegram-bot && python3 bot.py`
- Required secrets: `BOT_TOKEN` (from @BotFather), `ADMIN_ID` (your Telegram numeric user ID)
- Database: SQLite at `telegram-bot/orders.db` — created automatically on first run

## Stack

- Python 3.11, python-telegram-bot 21.x (async/polling)
- SQLite (WAL mode, parameterised queries)
- python-dotenv for env vars

## Where things live

```
telegram-bot/
├── bot.py         Entry point — registers handlers, runs polling
├── handlers.py    ConversationHandler for the full ordering flow
├── admin.py       /admin dashboard + Accept/Reject/Delivered callbacks
├── database.py    SQLite layer (auto-creates tables on first run)
├── config.py      MENU_ITEMS dict — edit here to add/change products
├── utils.py       Formatting, Markdown escaping, room validation
├── requirements.txt
├── .env.example
└── README.md
```

## Architecture decisions

- Menu items are config-only (`config.py / MENU_ITEMS`) — no code changes needed to add products.
- Kitchen open/closed flag is stored in the `settings` SQLite table so it survives restarts.
- Active-order cap is re-validated at confirm time (not just at the start of the flow) to prevent race conditions.
- User-controlled strings (name, note, username) are escaped before Markdown output to prevent parse errors.
- ConversationHandler uses `per_message=False`; specific callback patterns are registered before catch-all handlers to avoid routing bugs.

## Product

- Students: Order Now → product → quantity → room number → optional note → confirm
- Students: My Orders (history with status), Repeat Last Order, Favourites
- Admin: `/admin` dashboard with today's stats, pending list, revenue, kitchen toggle
- Admin: inline buttons on every order to Accept / Reject / Deliver; customer gets notified each time

## User preferences

_Populate as you build — explicit user instructions worth remembering across sessions._

## Gotchas

- If the bot can't set the admin command scope on first launch it logs a warning ("Chat not found") — harmless, resolves once the admin has messaged the bot.
- `orders.db` is created relative to the working directory (`telegram-bot/`); don't run `python3 bot.py` from the repo root or the DB lands in the wrong place.
- After adding a new menu item in `config.py`, restart the bot workflow — no migration needed.

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
