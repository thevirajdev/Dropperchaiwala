# DROPPER Chai Wala — Deployment Guide

This is a long-running Python process (Telegram bot polling). It is **not** a web app, so Vercel/Netlify do not apply. The best free hosts are **Railway** or **Render** (background worker mode).

---

## Prerequisites

| Item | Where to get it |
|------|-----------------|
| `BOT_TOKEN` | [@BotFather](https://t.me/BotFather) → create bot |
| `ADMIN_ID` | Your Telegram numeric ID — send `/start` to [@userinfobot](https://t.me/userinfobot) |
| `UPI_ID` | Your UPI address (e.g. `name@upi`) — for payment QR |
| `UPI_NAME` | Display name shown in QR (default: `DROPPER Chai Wala`) |

---

## Option 1 — Railway (Recommended, free tier available)

1. Go to [railway.app](https://railway.app) and sign in with GitHub.
2. Click **New Project → Deploy from GitHub repo** → select `Dropperchaiwala`.
3. Railway detects Python automatically. In **Settings → Service**:
   - **Start command:** `cd telegram-bot && python3 bot.py`
   - **Root directory:** `/` (leave default)
4. Go to **Variables** and add:
   ```
   BOT_TOKEN=your_token_here
   ADMIN_ID=your_telegram_id
   UPI_ID=aditya65156@okhdfcbank
   UPI_NAME=DROPPER Chai Wala
   ```
5. Click **Deploy**. Railway keeps the process alive 24/7.

> **Note:** Railway's free tier provides ~500 hours/month. For a hostel service that runs during daytime only, this is more than enough.

---

## Option 2 — Render (Free background worker)

1. Go to [render.com](https://render.com) and connect your GitHub account.
2. Click **New → Background Worker**.
3. Select the `Dropperchaiwala` repo.
4. Set:
   - **Name:** `dropper-chaiwala-bot`
   - **Runtime:** `Python 3`
   - **Build command:** `pip install -r telegram-bot/requirements.txt`
   - **Start command:** `cd telegram-bot && python3 bot.py`
5. Add environment variables under **Environment**:
   ```
   BOT_TOKEN=your_token_here
   ADMIN_ID=your_telegram_id
   UPI_ID=aditya65156@okhdfcbank
   UPI_NAME=DROPPER Chai Wala
   ```
6. Click **Create Background Worker**.

> **Note:** Render's free tier spins down after inactivity. Use **Starter** plan (≈ $7/mo) for 24/7 uptime, or Railway for a free always-on option.

---

## Option 3 — VPS / Any Linux server

```bash
# 1. Clone repo
git clone https://github.com/thevirajdev/Dropperchaiwala.git
cd Dropperchaiwala

# 2. Install dependencies
pip3 install -r telegram-bot/requirements.txt

# 3. Create environment file
cat > telegram-bot/.env << EOF
BOT_TOKEN=your_token_here
ADMIN_ID=your_telegram_id
UPI_ID=aditya65156@okhdfcbank
UPI_NAME=DROPPER Chai Wala
EOF

# 4. Run with systemd (keeps it alive on reboot)
sudo tee /etc/systemd/system/chaiwala.service << EOF
[Unit]
Description=DROPPER Chai Wala Bot
After=network.target

[Service]
User=$USER
WorkingDirectory=$(pwd)/telegram-bot
ExecStart=/usr/bin/python3 bot.py
Restart=always
RestartSec=10
EnvironmentFile=$(pwd)/telegram-bot/.env

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable chaiwala
sudo systemctl start chaiwala
sudo systemctl status chaiwala
```

---

## requirements.txt

Already present at `telegram-bot/requirements.txt`. Contents:
```
python-telegram-bot==21.10
python-dotenv==1.0.1
qrcode[pil]==8.0
```

---

## Admin commands (once deployed)

| Command | Action |
|---------|--------|
| `/admin` | Open dashboard (today's stats, kitchen toggle, sales report) |
| `/clearorders` | Cancel all stuck pending/accepted orders |
| `/start` | (Admin must run this once so the bot can send you notifications) |

---

## Important notes

- **⚠️ Run only ONE instance at a time.** Telegram allows exactly one polling connection per bot. If you start the bot on AWS while it is also running on Replit (or vice versa), you will get:
  ```
  telegram.error.Conflict: terminated by other getUpdates request
  ```
  **Stop the Replit workflow first**, then start on your server — or vice versa. The bot now auto-exits with a clear message if it detects a conflict.

- The bot uses **SQLite** (`orders.db` in the `telegram-bot/` directory). On Railway/Render free tier, the filesystem is ephemeral — the DB resets on redeploy. For persistent data, mount a volume (Railway: **Volumes** tab, Render: **Disks**) and point `DB_PATH` env var to the mounted path (e.g. `/data/orders.db`).
- The admin **must send `/start` to the bot at least once** before the first order so Telegram opens the chat — otherwise "Chat not found" errors occur on first notification.
