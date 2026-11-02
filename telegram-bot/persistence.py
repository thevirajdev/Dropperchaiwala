"""Neon-backed python-telegram-bot persistence for serverless webhooks."""
import json
from collections import defaultdict
from telegram.ext import BasePersistence, PersistenceInput
from state_store import get_state, set_state, delete_state, get_all_state

class PostgresPersistence(BasePersistence):
    def __init__(self):
        super().__init__(
            store_data=PersistenceInput(bot_data=True, chat_data=True, user_data=True, callback_data=False),
            update_interval=30,
        )

    async def get_user_data(self):
        return defaultdict(dict, {int(k): v for k, v in get_all_state("ptb_user").items()})

    async def get_chat_data(self):
        return defaultdict(dict, {int(k): v for k, v in get_all_state("ptb_chat").items()})

    async def get_bot_data(self):
        return get_state("ptb_bot", "global", {}) or {}

    async def get_callback_data(self):
        return None

    async def get_conversations(self, name):
        result = {}
        for key, state in get_all_state("ptb_conversation:" + name).items():
            try:
                result[tuple(json.loads(key))] = state
            except (ValueError, TypeError):
                continue
        return result

    async def update_conversation(self, name, key, new_state):
        storage_key = json.dumps(list(key), separators=(",", ":"))
        namespace = "ptb_conversation:" + name
        if new_state is None:
            delete_state(namespace, storage_key)
        else:
            set_state(namespace, storage_key, new_state)

    async def update_user_data(self, user_id, data):
        set_state("ptb_user", user_id, dict(data))

    async def update_chat_data(self, chat_id, data):
        set_state("ptb_chat", chat_id, dict(data))

    async def update_bot_data(self, data):
        set_state("ptb_bot", "global", dict(data))

    async def update_callback_data(self, data):
        return None

    async def drop_chat_data(self, chat_id):
        delete_state("ptb_chat", chat_id)

    async def drop_user_data(self, user_id):
        delete_state("ptb_user", user_id)

    async def refresh_bot_data(self, bot_data):
        return None

    async def refresh_chat_data(self, chat_id, chat_data):
        return None

    async def refresh_user_data(self, user_id, user_data):
        return None

    async def flush(self):
        return None
