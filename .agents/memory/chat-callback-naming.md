---
name: Chat callback naming convention
description: Why chat reply callbacks use reply_to_admin / reply_to_customer and not the inverse
---

# Chat callback naming

## Rule
Use `chat:reply_to_admin:<id>` and `chat:reply_to_customer:<id>`.
The name describes the **target** (who the message goes TO), not the sender.

## Why
An earlier version used `reply_admin` / `reply_customer` meaning "the admin/customer is replying", which caused:
- Customer receiving a button with `reply_customer` → handler had `if user_id != ADMIN_ID: return` → customer was blocked from replying
- Admin receiving `reply_admin` → handler set admin into "customer" role targeting themselves

## How to apply
- Message sent admin→customer: attach `chat:reply_to_admin:<id>` button (customer presses it to reply TO admin)
- Message sent customer→admin: attach `chat:reply_to_customer:<id>` button (admin presses it to reply TO customer)
- Handler for `reply_to_admin`: verify `user_id == order.user_id` (ownership check)
- Handler for `reply_to_customer`: verify `user_id == ADMIN_ID`
