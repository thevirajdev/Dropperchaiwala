"""Durable small-state storage shared by Vercel serverless invocations."""
import json
from pgcompat import connect

def get_state(namespace, key, default=None):
    with _connection() as conn:
        row = conn.execute("SELECT value FROM bot_state WHERE namespace = %s AND state_key = %s", (namespace, str(key))).fetchone()
        return row["value"] if row else default

def set_state(namespace, key, value):
    payload = json.dumps(value, ensure_ascii=False)
    with _connection() as conn:
        conn.execute("""INSERT INTO bot_state(namespace,state_key,value) VALUES (%s,%s,%s::jsonb)
        ON CONFLICT(namespace,state_key) DO UPDATE SET value=EXCLUDED.value, updated_at=CURRENT_TIMESTAMP""",
        (namespace, str(key), payload))

def delete_state(namespace, key):
    with _connection() as conn:
        conn.execute("DELETE FROM bot_state WHERE namespace=%s AND state_key=%s", (namespace, str(key)))

def get_all_state(namespace):
    with _connection() as conn:
        rows = conn.execute("SELECT state_key,value FROM bot_state WHERE namespace=%s", (namespace,)).fetchall()
        return {r["state_key"]: r["value"] for r in rows}

def _connection():
    return connect()
