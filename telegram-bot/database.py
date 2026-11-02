"""
database.py — SQLite database layer for DROPPER Chai Wala.
All tables are created automatically on first run.
"""

import pgcompat as sqlite3
import logging
from contextlib import contextmanager
from datetime import date
# typing.Optional removed in favour of X | None (Python 3.10+ / 3.14 preferred)

from config import DB_PATH, DEFAULT_KITCHEN_OPEN, MENU_ITEMS as SEED_MENU_ITEMS

logger = logging.getLogger(__name__)


# ── Connection helper ──────────────────────────────────────────────────────────

@contextmanager
def get_conn():
    """Yield a thread-safe SQLite connection with WAL mode enabled."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema ─────────────────────────────────────────────────────────────────────

def init_db() -> None:
    """Create all tables and columns if they don't exist yet."""
    with get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id      BIGINT PRIMARY KEY,
                username     TEXT,
                first_name   TEXT,
                last_name    TEXT,
                group_joined INTEGER NOT NULL DEFAULT 0,
                created_at   TEXT DEFAULT (datetime('now','localtime'))
            );

            CREATE TABLE IF NOT EXISTS orders (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id        BIGINT NOT NULL,
                item_key       TEXT    NOT NULL,
                item_name      TEXT    NOT NULL,
                quantity       INTEGER NOT NULL,
                price_each     INTEGER NOT NULL,
                total          INTEGER NOT NULL,
                room_number    TEXT    NOT NULL,
                special_note   TEXT    DEFAULT '',
                status         TEXT    DEFAULT 'pending',
                payment_method TEXT    DEFAULT '',
                created_at     TEXT    DEFAULT (datetime('now','localtime')),
                updated_at     TEXT    DEFAULT (datetime('now','localtime')),
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id    INTEGER NOT NULL,
                item_key    TEXT    NOT NULL,
                item_name   TEXT    NOT NULL,
                quantity    INTEGER NOT NULL,
                price_each  INTEGER NOT NULL,
                subtotal    INTEGER NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(id)
            );

            CREATE TABLE IF NOT EXISTS favorites (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id   BIGINT NOT NULL,
                item_key  TEXT    NOT NULL,
                item_name TEXT    NOT NULL,
                UNIQUE(user_id, item_key),
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS menu_items (
                item_key   TEXT PRIMARY KEY,
                name       TEXT    NOT NULL,
                price      INTEGER NOT NULL,
                emoji      TEXT    NOT NULL DEFAULT '🍽',
                active     INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS extra_fees (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                name    TEXT    NOT NULL,
                amount  INTEGER NOT NULL,
                reason  TEXT    NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS coupons (
                code                  TEXT PRIMARY KEY,
                discount_type         TEXT    NOT NULL,   -- 'percent' | 'amount'
                discount_value        INTEGER NOT NULL,
                min_order_value       INTEGER NOT NULL DEFAULT 0,
                active_until          TEXT,               -- NULL = never expires
                active                INTEGER NOT NULL DEFAULT 1,
                max_uses_total        INTEGER NOT NULL DEFAULT 0,  -- 0 = unlimited
                max_uses_per_customer INTEGER NOT NULL DEFAULT 0,  -- 0 = unlimited
                created_at            TEXT DEFAULT (datetime('now','localtime'))
            );

            CREATE TABLE IF NOT EXISTS coupon_usage (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                code       TEXT    NOT NULL,
                user_id    BIGINT NOT NULL,
                used_count INTEGER NOT NULL DEFAULT 0,
                UNIQUE(code, user_id)
            );

            CREATE TABLE IF NOT EXISTS ratings (
                order_id   INTEGER PRIMARY KEY,
                user_id    BIGINT NOT NULL,
                stars      INTEGER NOT NULL,
                comment    TEXT    DEFAULT '',
                created_at TEXT    DEFAULT (datetime('now','localtime')),
                FOREIGN KEY (order_id) REFERENCES orders(id)
            );

            CREATE TABLE IF NOT EXISTS telegram_updates (
                update_id BIGINT PRIMARY KEY,
                processed_at TIMESTAMPTZ
            );

            CREATE TABLE IF NOT EXISTS bot_state (
                namespace TEXT NOT NULL,
                state_key TEXT NOT NULL,
                value JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (namespace, state_key)
            );

            CREATE TABLE IF NOT EXISTS blocked_users (
                user_id       BIGINT PRIMARY KEY,
                reason        TEXT    NOT NULL DEFAULT '',
                blocked_until TEXT,
                blocked_at    TEXT    DEFAULT (datetime('now','localtime'))
            );
        """)

        # Add columns to existing DBs that pre-date them
        for stmt in (
            "ALTER TABLE orders ADD COLUMN payment_method TEXT DEFAULT ''",
            "ALTER TABLE orders ADD COLUMN subtotal INTEGER DEFAULT 0",
            "ALTER TABLE orders ADD COLUMN extra_fee_total INTEGER DEFAULT 0",
            "ALTER TABLE orders ADD COLUMN discount_total INTEGER DEFAULT 0",
            "ALTER TABLE orders ADD COLUMN coupon_code TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN group_joined INTEGER NOT NULL DEFAULT 0",
        ):
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass  # Column already exists

        # Backfill subtotal for legacy rows (subtotal = total when never set)
        conn.execute("UPDATE orders SET subtotal = total WHERE subtotal IS NULL OR subtotal = 0")

        # Seed default settings
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            ("kitchen_open", "1" if DEFAULT_KITCHEN_OPEN else "0"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('cod_enabled', '1')",
        )
        # Seed UPI_ID from env/config only on first run (can be overridden via admin)
        from config import UPI_ID as _DEFAULT_UPI_ID
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('upi_id', ?)",
            (_DEFAULT_UPI_ID,),
        )

        # Seed menu items from config.py on first run only — after this, the
        # menu lives entirely in the DB and is managed via /admin.
        existing = conn.execute("SELECT COUNT(*) AS c FROM menu_items").fetchone()
        if existing["c"] == 0:
            for i, (key, item) in enumerate(SEED_MENU_ITEMS.items()):
                conn.execute(
                    "INSERT INTO menu_items (item_key, name, price, emoji, active, sort_order) "
                    "VALUES (?, ?, ?, ?, 1, ?)",
                    (key, item["name"], item["price"], item.get("emoji", "🍽"), i),
                )
    logger.info("Database initialised at %s", DB_PATH)


# ── User helpers ───────────────────────────────────────────────────────────────

def upsert_user(user_id: int, username: str | None,
                first_name: str | None, last_name: str | None) -> None:
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO users (user_id, username, first_name, last_name)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username   = excluded.username,
                first_name = excluded.first_name,
                last_name  = excluded.last_name
        """, (user_id, username, first_name, last_name))


# ── Order helpers ──────────────────────────────────────────────────────────────

def create_order(user_id: int, cart: list[dict],
                 room_number: str, special_note: str = "",
                 extra_fee_total: int = 0, discount_total: int = 0,
                 coupon_code: str = "") -> int:
    """
    Insert a new order with multiple line items and return the order id.

    cart format:
        [{"item_key": str, "item": {"name": str, "price": int, ...}, "qty": int}, ...]

    total = subtotal (cart) + extra_fee_total - discount_total (never below 0)
    """
    subtotal = sum(entry["qty"] * entry["item"]["price"] for entry in cart)
    total    = max(subtotal + extra_fee_total - discount_total, 0)

    # Build summary columns for the orders header row
    if len(cart) == 1:
        item_key   = cart[0]["item_key"]
        item_name  = cart[0]["item"]["name"]
        quantity   = cart[0]["qty"]
        price_each = cart[0]["item"]["price"]
    else:
        item_key   = "multi"
        parts      = [f"{e['item']['name']} ×{e['qty']}" for e in cart]
        item_name  = ", ".join(parts[:2]) + (f" +{len(parts)-2} more" if len(parts) > 2 else "")
        quantity   = sum(e["qty"] for e in cart)
        price_each = 0

    with get_conn() as conn:
        cursor = conn.execute("""
            INSERT INTO orders
                (user_id, item_key, item_name, quantity, price_each,
                 total, room_number, special_note, subtotal, extra_fee_total,
                 discount_total, coupon_code)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (user_id, item_key, item_name, quantity, price_each,
              total, room_number, special_note, subtotal, extra_fee_total,
              discount_total, coupon_code))
        order_id = cursor.lastrowid

        for entry in cart:
            conn.execute("""
                INSERT INTO order_items
                    (order_id, item_key, item_name, quantity, price_each, subtotal)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                order_id,
                entry["item_key"],
                entry["item"]["name"],
                entry["qty"],
                entry["item"]["price"],
                entry["qty"] * entry["item"]["price"],
            ))

        return order_id


def get_order(order_id: int) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM orders WHERE id = ?", (order_id,)
        ).fetchone()


def get_order_items(order_id: int) -> list[sqlite3.Row]:
    """Return all line items for an order (falls back to header row for legacy orders)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id",
            (order_id,),
        ).fetchall()
        if not rows:
            order = conn.execute(
                "SELECT item_key, item_name, quantity, price_each, total AS subtotal "
                "FROM orders WHERE id = ?", (order_id,)
            ).fetchone()
            return [order] if order else []
        return rows


def update_order_status(order_id: int, status: str) -> None:
    with get_conn() as conn:
        conn.execute("""
            UPDATE orders
               SET status = ?, updated_at = datetime('now','localtime')
             WHERE id = ?
        """, (status, order_id))


def cancel_all_active_orders() -> int:
    """Cancel every pending/accepted order — used by admin to clear stuck orders."""
    with get_conn() as conn:
        cursor = conn.execute("""
            UPDATE orders
               SET status = 'cancelled', updated_at = datetime('now','localtime')
             WHERE status IN ('pending', 'accepted')
        """)
        return cursor.rowcount


def set_payment_method(order_id: int, method: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE orders SET payment_method = ? WHERE id = ?",
            (method, order_id),
        )


def get_user_orders(user_id: int, limit: int = 10) -> list[sqlite3.Row]:
    with get_conn() as conn:
        return conn.execute("""
            SELECT * FROM orders
             WHERE user_id = ?
             ORDER BY created_at DESC
             LIMIT ?
        """, (user_id, limit)).fetchall()


def get_user_last_order(user_id: int) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute("""
            SELECT * FROM orders
             WHERE user_id = ?
             ORDER BY created_at DESC
             LIMIT 1
        """, (user_id,)).fetchone()


def count_active_orders(user_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS cnt FROM orders
             WHERE user_id = ? AND status IN ('pending', 'accepted')
        """, (user_id,)).fetchone()
        return row["cnt"] if row else 0


def get_pending_orders() -> list[sqlite3.Row]:
    with get_conn() as conn:
        return conn.execute("""
            SELECT o.*, u.username, u.first_name, u.last_name
              FROM orders o
              JOIN users  u ON o.user_id = u.user_id
             WHERE o.status = 'pending'
             ORDER BY o.created_at ASC
        """).fetchall()


def get_accepted_orders() -> list[sqlite3.Row]:
    """Accepted orders not yet delivered — the admin's 'to be delivered' queue."""
    with get_conn() as conn:
        return conn.execute("""
            SELECT o.*, u.username, u.first_name, u.last_name
              FROM orders o
              JOIN users  u ON o.user_id = u.user_id
             WHERE o.status = 'accepted'
             ORDER BY o.created_at ASC
        """).fetchall()


def get_today_orders() -> list[sqlite3.Row]:
    today = date.today().isoformat()
    with get_conn() as conn:
        return conn.execute("""
            SELECT o.*, u.username, u.first_name, u.last_name
              FROM orders o
              JOIN users  u ON o.user_id = u.user_id
             WHERE date(o.created_at) = ?
             ORDER BY o.created_at DESC
        """, (today,)).fetchall()


def get_today_stats() -> dict:
    today = date.today().isoformat()
    with get_conn() as conn:
        row = conn.execute("""
            SELECT
                COUNT(*)                                                                    AS total,
                COALESCE(SUM(CASE WHEN status = 'delivered' THEN total ELSE 0 END), 0)     AS revenue,
                SUM(CASE WHEN status = 'pending'   THEN 1 ELSE 0 END)                      AS pending,
                SUM(CASE WHEN status = 'delivered' THEN 1 ELSE 0 END)                      AS completed,
                SUM(CASE WHEN status = 'rejected'  THEN 1 ELSE 0 END)                      AS rejected,
                COALESCE(SUM(CASE WHEN payment_method = 'cod' AND status = 'delivered' THEN total ELSE 0 END), 0) AS cash_revenue,
                COALESCE(SUM(CASE WHEN payment_method = 'upi' AND status = 'delivered' THEN total ELSE 0 END), 0) AS online_revenue
              FROM orders
             WHERE date(created_at) = ?
        """, (today,)).fetchone()

        top_row = conn.execute("""
            SELECT oi.item_name, SUM(oi.quantity) AS qty
              FROM order_items oi
              JOIN orders o ON oi.order_id = o.id
             WHERE date(o.created_at) = ?
             GROUP BY oi.item_key, oi.item_name
             ORDER BY qty DESC
             LIMIT 1
        """, (today,)).fetchone()

    return {
        "total":          row["total"]          or 0,
        "revenue":        row["revenue"]        or 0,
        "pending":        row["pending"]        or 0,
        "completed":      row["completed"]      or 0,
        "rejected":       row["rejected"]       or 0,
        "cash_revenue":   row["cash_revenue"]   or 0,
        "online_revenue": row["online_revenue"] or 0,
        "top_item":       top_row["item_name"]  if top_row else "N/A",
        "top_qty":        top_row["qty"]        if top_row else 0,
    }


def get_all_time_stats() -> dict:
    """Returns all-time order stats with COD vs UPI payment breakdown."""
    with get_conn() as conn:
        row = conn.execute("""
            SELECT
                COUNT(*)                                                                AS total,
                COALESCE(SUM(CASE WHEN status = 'delivered' THEN total ELSE 0 END), 0) AS revenue,
                SUM(CASE WHEN status = 'delivered' THEN 1 ELSE 0 END)                  AS completed,
                COALESCE(SUM(CASE WHEN payment_method = 'cod' AND status = 'delivered' THEN total ELSE 0 END), 0) AS cash_revenue,
                COALESCE(SUM(CASE WHEN payment_method = 'upi' AND status = 'delivered' THEN total ELSE 0 END), 0) AS online_revenue
              FROM orders
        """).fetchone()

        top_row = conn.execute("""
            SELECT oi.item_name, SUM(oi.quantity) AS qty
              FROM order_items oi
              JOIN orders o ON oi.order_id = o.id
             GROUP BY oi.item_key, oi.item_name
             ORDER BY qty DESC
             LIMIT 1
        """).fetchone()

    return {
        "total":          row["total"]          or 0,
        "revenue":        row["revenue"]        or 0,
        "completed":      row["completed"]      or 0,
        "cash_revenue":   row["cash_revenue"]   or 0,
        "online_revenue": row["online_revenue"] or 0,
        "top_item":       top_row["item_name"]  if top_row else "N/A",
        "top_qty":        top_row["qty"]        if top_row else 0,
    }


# ── Blocked users ──────────────────────────────────────────────────────────────

def block_user(user_id: int, reason: str, duration_code: str) -> None:
    """Block a user. duration_code: '1h','6h','24h','7d','30d','perm'"""
    from datetime import datetime, timedelta
    delta_map = {
        "1h":   timedelta(hours=1),
        "6h":   timedelta(hours=6),
        "24h":  timedelta(hours=24),
        "7d":   timedelta(days=7),
        "30d":  timedelta(days=30),
        "perm": None,
    }
    delta = delta_map.get(duration_code)
    blocked_until = (datetime.now() + delta).isoformat() if delta else None
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO blocked_users (user_id, reason, blocked_until) VALUES (?, ?, ?)",
            (user_id, reason, blocked_until),
        )


def unblock_user(user_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM blocked_users WHERE user_id = ?", (user_id,))


def is_user_blocked(user_id: int) -> "dict | None":
    """Returns block record if user is currently blocked, else None."""
    from datetime import datetime
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM blocked_users WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row:
            return None
        if row["blocked_until"]:
            if datetime.now() > datetime.fromisoformat(row["blocked_until"]):
                conn.execute("DELETE FROM blocked_users WHERE user_id = ?", (user_id,))
                return None
        return dict(row)


def get_blocked_users() -> list:
    with get_conn() as conn:
        return conn.execute("""
            SELECT b.user_id, b.reason, b.blocked_until, b.blocked_at,
                   u.username, u.first_name
              FROM blocked_users b
              LEFT JOIN users u ON b.user_id = u.user_id
             ORDER BY b.blocked_at DESC
        """).fetchall()


# ── Group membership ───────────────────────────────────────────────────────────

def has_joined_group(user_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT group_joined FROM users WHERE user_id = ?", (user_id,)
        ).fetchone()
        return bool(row["group_joined"]) if row else False


def set_group_joined(user_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE users SET group_joined = 1 WHERE user_id = ?", (user_id,)
        )


# ── Favorites ──────────────────────────────────────────────────────────────────

def add_favorite(user_id: int, item_key: str, item_name: str) -> bool:
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO favorites (user_id, item_key, item_name) VALUES (?, ?, ?)",
                (user_id, item_key, item_name),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def remove_favorite(user_id: int, item_key: str) -> bool:
    with get_conn() as conn:
        cursor = conn.execute(
            "DELETE FROM favorites WHERE user_id = ? AND item_key = ?",
            (user_id, item_key),
        )
        return cursor.rowcount > 0


def get_favorites(user_id: int) -> list[sqlite3.Row]:
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM favorites WHERE user_id = ? ORDER BY item_name",
            (user_id,),
        ).fetchall()


# ── Kitchen settings ───────────────────────────────────────────────────────────

def is_kitchen_open() -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = 'kitchen_open'"
        ).fetchone()
        return row["value"] == "1" if row else DEFAULT_KITCHEN_OPEN


def set_kitchen_open(open_: bool) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('kitchen_open', ?)",
            ("1" if open_ else "0",),
        )


def get_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (key, value),
        )


def get_upi_id() -> str:
    return get_setting("upi_id", "")


def set_upi_id(upi_id: str) -> None:
    set_setting("upi_id", upi_id.strip())


def is_cod_enabled() -> bool:
    return get_setting("cod_enabled", "1") == "1"


def set_cod_enabled(enabled: bool) -> None:
    set_setting("cod_enabled", "1" if enabled else "0")


# ── Menu items (fully admin-managed, no code edits needed) ─────────────────────

def get_menu_items() -> dict[str, dict]:
    """Active menu items as {key: {name, price, emoji}} — used by the customer flow."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM menu_items WHERE active = 1 ORDER BY sort_order, rowid"
        ).fetchall()
    return {r["item_key"]: {"name": r["name"], "price": r["price"], "emoji": r["emoji"]} for r in rows}


def get_all_menu_items() -> list[sqlite3.Row]:
    """All menu items (active + inactive) — used by the admin management screens."""
    with get_conn() as conn:
        return conn.execute("SELECT * FROM menu_items ORDER BY sort_order, rowid").fetchall()


def get_menu_item(item_key: str) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM menu_items WHERE item_key = ?", (item_key,)).fetchone()


def _slugify(name: str) -> str:
    import re
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return slug or "item"


def add_menu_item(name: str, price: int, emoji: str = "🍽") -> str:
    """Create a new menu item, auto-generating a unique key from the name. Returns the key."""
    base_key = _slugify(name)
    key = base_key
    with get_conn() as conn:
        n = 1
        while conn.execute("SELECT 1 FROM menu_items WHERE item_key = ?", (key,)).fetchone():
            n += 1
            key = f"{base_key}_{n}"
        max_sort = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS m FROM menu_items"
        ).fetchone()["m"]
        conn.execute(
            "INSERT INTO menu_items (item_key, name, price, emoji, active, sort_order) "
            "VALUES (?, ?, ?, ?, 1, ?)",
            (key, name, price, emoji, max_sort + 1),
        )
    return key


def update_menu_item(item_key: str, *, name: str | None = None,
                     price: int | None = None, emoji: str | None = None) -> None:
    fields, values = [], []
    if name is not None:
        fields.append("name = ?");  values.append(name)
    if price is not None:
        fields.append("price = ?"); values.append(price)
    if emoji is not None:
        fields.append("emoji = ?"); values.append(emoji)
    if not fields:
        return
    values.append(item_key)
    with get_conn() as conn:
        conn.execute(f"UPDATE menu_items SET {', '.join(fields)} WHERE item_key = ?", values)


def set_menu_item_active(item_key: str, active: bool) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE menu_items SET active = ? WHERE item_key = ?",
            (1 if active else 0, item_key),
        )


def delete_menu_item(item_key: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM menu_items WHERE item_key = ?", (item_key,))


# ── Extra fees (time-based surcharges, e.g. late-night delivery charge) ────────

def get_extra_fees() -> list[sqlite3.Row]:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM extra_fees ORDER BY id").fetchall()


def get_enabled_extra_fees() -> list[sqlite3.Row]:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM extra_fees WHERE enabled = 1 ORDER BY id").fetchall()


def get_extra_fee(fee_id: int) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM extra_fees WHERE id = ?", (fee_id,)).fetchone()


def add_extra_fee(name: str, amount: int, reason: str = "") -> int:
    with get_conn() as conn:
        cursor = conn.execute(
            "INSERT INTO extra_fees (name, amount, reason, enabled) VALUES (?, ?, ?, 0)",
            (name, amount, reason or name),
        )
        return cursor.lastrowid


def update_extra_fee(fee_id: int, *, name: str | None = None,
                     amount: int | None = None, reason: str | None = None) -> None:
    fields, values = [], []
    if name is not None:
        fields.append("name = ?");   values.append(name)
    if amount is not None:
        fields.append("amount = ?"); values.append(amount)
    if reason is not None:
        fields.append("reason = ?"); values.append(reason)
    if not fields:
        return
    values.append(fee_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE extra_fees SET {', '.join(fields)} WHERE id = ?", values)


def set_extra_fee_enabled(fee_id: int, enabled: bool) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE extra_fees SET enabled = ? WHERE id = ?", (1 if enabled else 0, fee_id))


def delete_extra_fee(fee_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM extra_fees WHERE id = ?", (fee_id,))


# ── Coupons ──────────────────────────────────────────────────────────────────

def create_coupon(code: str, discount_type: str, discount_value: int,
                  min_order_value: int = 0, active_until: str | None = None,
                  max_uses_total: int = 0, max_uses_per_customer: int = 0) -> None:
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO coupons
                (code, discount_type, discount_value, min_order_value,
                 active_until, active, max_uses_total, max_uses_per_customer)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
        """, (code.upper(), discount_type, discount_value, min_order_value,
              active_until, max_uses_total, max_uses_per_customer))


def get_coupon(code: str) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM coupons WHERE code = ?", (code.upper(),)).fetchone()


def get_all_coupons() -> list[sqlite3.Row]:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM coupons ORDER BY created_at DESC").fetchall()


def update_coupon(code: str, **fields) -> None:
    """fields may include: discount_type, discount_value, min_order_value,
    active_until, max_uses_total, max_uses_per_customer"""
    allowed = {
        "discount_type", "discount_value", "min_order_value",
        "active_until", "max_uses_total", "max_uses_per_customer",
    }
    sets, values = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k} = ?")
            values.append(v)
    if not sets:
        return
    values.append(code.upper())
    with get_conn() as conn:
        conn.execute(f"UPDATE coupons SET {', '.join(sets)} WHERE code = ?", values)


def set_coupon_active(code: str, active: bool) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE coupons SET active = ? WHERE code = ?", (1 if active else 0, code.upper()))


def delete_coupon(code: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM coupons WHERE code = ?", (code.upper(),))
        conn.execute("DELETE FROM coupon_usage WHERE code = ?", (code.upper(),))


def get_coupon_usage_count(code: str, user_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT used_count FROM coupon_usage WHERE code = ? AND user_id = ?",
            (code.upper(), user_id),
        ).fetchone()
        return row["used_count"] if row else 0


def get_coupon_total_usage(code: str) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(used_count), 0) AS total FROM coupon_usage WHERE code = ?",
            (code.upper(),),
        ).fetchone()
        return row["total"] if row else 0


def record_coupon_usage(code: str, user_id: int) -> None:
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO coupon_usage (code, user_id, used_count)
            VALUES (?, ?, 1)
            ON CONFLICT(code, user_id) DO UPDATE SET used_count = used_count + 1
        """, (code.upper(), user_id))


def add_rating(order_id: int, user_id: int, stars: int, comment: str = "") -> None:
    with get_conn() as conn:
        conn.execute("""
            INSERT INTO ratings (order_id, user_id, stars, comment)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(order_id) DO UPDATE SET
                stars   = excluded.stars,
                comment = excluded.comment
        """, (order_id, user_id, stars, comment))


def set_rating_comment(order_id: int, comment: str) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE ratings SET comment = ? WHERE order_id = ?", (comment, order_id))


def get_rating(order_id: int) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute("SELECT * FROM ratings WHERE order_id = ?", (order_id,)).fetchone()


def validate_coupon(code: str, user_id: int, order_subtotal: int) -> tuple[bool, str, int]:
    """
    Validate a coupon for a given customer & order subtotal.
    Returns (ok, message, discount_amount). discount_amount is 0 when not ok.
    """
    from datetime import datetime as _dt

    coupon = get_coupon(code)
    if not coupon:
        return False, "⚠️ Invalid coupon code.", 0
    if not coupon["active"]:
        return False, "⚠️ This coupon is no longer active.", 0
    if coupon["active_until"]:
        try:
            expiry = _dt.fromisoformat(coupon["active_until"])
            if _dt.now() > expiry:
                return False, "⚠️ This coupon has expired.", 0
        except ValueError:
            pass
    if order_subtotal < coupon["min_order_value"]:
        return False, f"⚠️ Minimum order value for this coupon is ₹{coupon['min_order_value']}.", 0
    if coupon["max_uses_per_customer"] > 0:
        used = get_coupon_usage_count(code, user_id)
        if used >= coupon["max_uses_per_customer"]:
            return False, "⚠️ You've already used this coupon the maximum number of times.", 0
    if coupon["max_uses_total"] > 0:
        total_used = get_coupon_total_usage(code)
        if total_used >= coupon["max_uses_total"]:
            return False, "⚠️ This coupon has reached its usage limit.", 0

    if coupon["discount_type"] == "percent":
        discount = (order_subtotal * coupon["discount_value"]) // 100
    else:
        discount = coupon["discount_value"]
    discount = min(discount, order_subtotal)
    return True, "✅ Coupon applied!", discount
