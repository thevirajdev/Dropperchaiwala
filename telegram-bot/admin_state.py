"""
admin_state.py — lightweight per-admin "pending input" state machine.

The customer ordering flow already owns a PTB ConversationHandler across the
whole chat, so we can't add another ConversationHandler for admin menu/fee/
coupon management without the two colliding in the same handler group. This
module instead tracks a single "what is the admin currently typing for"
pending step in memory, and admin_extras.py's MessageHandler only fires when
a step is pending — so it never intercepts messages meant for anything else.
"""

from state_store import get_state, set_state, delete_state

_NAMESPACE = "admin_pending"


def set_pending(admin_id: int, step: str, **extra) -> None:
    set_state(_NAMESPACE, admin_id, {"step": step, **extra})


def get_pending(admin_id: int) -> dict | None:
    return get_state(_NAMESPACE, admin_id)


def clear_pending(admin_id: int) -> None:
    delete_state(_NAMESPACE, admin_id)


def has_pending(admin_id: int) -> bool:
    return get_state(_NAMESPACE, admin_id) is not None
