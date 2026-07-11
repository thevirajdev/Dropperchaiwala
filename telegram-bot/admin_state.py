"""
admin_state.py — lightweight per-admin "pending input" state machine.

The customer ordering flow already owns a PTB ConversationHandler across the
whole chat, so we can't add another ConversationHandler for admin menu/fee/
coupon management without the two colliding in the same handler group. This
module instead tracks a single "what is the admin currently typing for"
pending step in memory, and admin_extras.py's MessageHandler only fires when
a step is pending — so it never intercepts messages meant for anything else.
"""

_pending: dict[int, dict] = {}  # admin_id -> {"step": str, **extra}


def set_pending(admin_id: int, step: str, **extra) -> None:
    _pending[admin_id] = {"step": step, **extra}


def get_pending(admin_id: int) -> dict | None:
    return _pending.get(admin_id)


def clear_pending(admin_id: int) -> None:
    _pending.pop(admin_id, None)


def has_pending(admin_id: int) -> bool:
    return admin_id in _pending
