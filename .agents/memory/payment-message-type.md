---
name: Payment message type tracking
description: Why the payment module tracks which orders got a photo vs text message
---

# Payment message type tracking

## Rule
`payment.py` maintains `_PHOTO_ORDERS: set[int]` — add order_id when QR photo is sent, skip when text is sent.
In the callback, check membership to decide `edit_message_caption` (photo) vs `edit_message_text` (text).

## Why
When UPI_ID is not configured (or QR generation fails), the payment request is sent as a plain text message.
`edit_message_caption` on a text message raises `BadRequest` at runtime, crashing the COD/UPI confirmation silently.

## How to apply
Always check `order_id in _PHOTO_ORDERS` in `handle_payment_callback` before choosing the edit method.
Discard from the set after handling so memory doesn't grow indefinitely.
