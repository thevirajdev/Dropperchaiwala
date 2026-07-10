"""
database.py — SQLite database layer for DROPPER Chai Wala.
All tables are created automatically on first run.
"""

import sqlite3
import logging
from contextlib import contextmanager
from datetime import date
# typing.Optional removed in favour of X | None (Python 3.10+ / 3.14 preferred)

from config import DB_PATH, DEFAULT_KITCHEN_OPEN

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
                user_id     INTEGER PRIMARY KEY,
                username    TEXT,
                first_name  TEXT,
                last_name   TEXT,
                created_at  TEXT DEFAULT (datetime('now','localtime'))
            );

            CREATE TABLE IF NOT EXISTS orders (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id        INTEGER NOT NULL,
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
                user_id   INTEGER NOT NULL,
                item_key  TEXT    NOT NULL,
                item_name TEXT    NOT NULL,
                UNIQUE(user_id, item_key),
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)

        # Add payment_method column to existing DBs that pre-date this column
        try:
            conn.execute("ALTER TABLE orders ADD COLUMN payment_method TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass  # Column already exists

        # Seed default settings
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            ("kitchen_open", "1" if DEFAULT_KITCHEN_OPEN else "0"),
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
                 room_number: str, special_note: str = "") -> int:
    """
    Insert a new order with multiple line items and return the order id.

    cart format:
        [{"item_key": str, "item": {"name": str, "price": int, ...}, "qty": int}, ...]
    """
    total = sum(entry["qty"] * entry["item"]["price"] for entry in cart)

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
                 total, room_number, special_note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (user_id, item_key, item_name, quantity, price_each,
              total, room_number, special_note))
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
                COUNT(*)                                               AS total,
                COALESCE(SUM(total), 0)                                AS revenue,
                SUM(CASE WHEN status = 'pending'   THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN status = 'delivered' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status = 'rejected'  THEN 1 ELSE 0 END) AS rejected
              FROM orders
             WHERE date(created_at) = ?
        """, (today,)).fetchone()

        top_row = conn.execute("""
            SELECT oi.item_name, SUM(oi.quantity) AS qty
              FROM order_items oi
              JOIN orders o ON oi.order_id = o.id
             WHERE date(o.created_at) = ?
             GROUP BY oi.item_key
             ORDER BY qty DESC
             LIMIT 1
        """, (today,)).fetchone()

    return {
        "total":     row["total"]     or 0,
        "revenue":   row["revenue"]   or 0,
        "pending":   row["pending"]   or 0,
        "completed": row["completed"] or 0,
        "rejected":  row["rejected"]  or 0,
        "top_item":  top_row["item_name"] if top_row else "N/A",
        "top_qty":   top_row["qty"]       if top_row else 0,
    }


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
