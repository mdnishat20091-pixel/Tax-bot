# Telegram Task Automation Bot

Python 3.12+ · aiogram 3 · Telethon · SQLAlchemy (async) · PostgreSQL · openpyxl · cryptography

## Row workflow (per Excel row)
1. Selected Telegram account sends `/start` to the Target Bot
2. Taps the **Task Menu** button
3. Taps the **Task Name** button
4. Taps the **Task Type** button
5. Sends the value from column **A** (exact copy)
6. Sends the value from column **B** (exact copy)
7. Taps the **Final Option** button
8. Reads the reply → success / failed / manual review → saves → next row (again from step 1)

All button names and column letters are configured inside the bot (Target Bot Settings → Task Configuration).
CAPTCHA / OTP / 2FA / security prompts are **never bypassed**: the row is marked *Manual Review*.

## Project structure
```
main.py  config.py  database.py  requirements.txt  .env.example
handlers/    start members sessions target excel task history settings
services/    sessions (Telethon) · workflow (row engine) · runner (task control) · monitor · history
keyboards/   inline keyboards          middleware/  access control + permissions
models/      11 SQLAlchemy tables      utils/       crypto · excel · ui · log
```
Tables: admins, members, telegram_sessions, target_bots, task_configurations, excel_files, excel_rows,
task_sessions, task_results, task_history, error_logs (created automatically on first start).

## Setup
1. Create the bot with @BotFather → `BOT_TOKEN`
2. Get `API_ID` / `API_HASH` from https://my.telegram.org
3. `cp .env.example .env` and fill it in
4. Generate the encryption key and paste it into `ENCRYPTION_KEY`:
   `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
   ⚠️ Back this key up. Without it saved sessions cannot be decrypted.
5. Put your numeric Telegram ID in `ADMIN_IDS`

```bash
python3.12 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Using the bot
1. **Target Bot Settings** → add `@target_bot` → *Add Task Configuration* (Task Name, Menu label, Task Type, Final option, columns, keywords)
2. **Telegram Sessions** → Add Session → phone → code (type with dashes, e.g. `1-2-3-4-5`) → 2FA if asked
3. **Upload Excel** → send `.xlsx`
4. **Start Task** → 7 steps → Confirm → 🚀 Start
5. Control with ⏸ Pause · ▶️ Resume · ⏹ Stop · 🔁 Retry Failed Rows. Results are in **Task History** (CSV export).

Access: admins (from `ADMIN_IDS` / admins table) see everything. Members get permissions
(Excel, Sessions, Tasks, History) from **Allow Member**. Allow Member, Target Bot Settings and Settings are admin-only.

## Termux testing guide (SQLite, no PostgreSQL)
```bash
pkg update && pkg install python git rust clang libffi openssl
git clone <your-copy> taskbot && cd taskbot      # or copy the folder
python -m venv venv && source venv/bin/activate
pip install aiogram Telethon openpyxl "SQLAlchemy[asyncio]" aiosqlite cryptography python-dotenv
cp .env.example .env && nano .env
#   DATABASE_URL=sqlite+aiosqlite:///data/test.db
python main.py
```
(`asyncpg` is only needed for PostgreSQL and is not required for this test.)
Test order: /start → add target bot + configuration → upload a 2–3 row Excel → add session → run a task with a
test bot you own.

## VPS deployment (Ubuntu/Debian, systemd)
```bash
sudo apt update && sudo apt install -y python3.12 python3.12-venv postgresql git
sudo -u postgres psql -c "CREATE USER taskbot WITH PASSWORD 'strongpassword';"
sudo -u postgres psql -c "CREATE DATABASE taskbot OWNER taskbot;"
sudo useradd -m -s /bin/bash taskbot
sudo -u taskbot -i
git clone <your-copy> app && cd app
python3.12 -m venv venv && ./venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env && chmod 600 .env
exit
```
`/etc/systemd/system/taskbot.service`
```ini
[Unit]
Description=Telegram Task Automation Bot
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
User=taskbot
WorkingDirectory=/home/taskbot/app
ExecStart=/home/taskbot/app/venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload && sudo systemctl enable --now taskbot
journalctl -u taskbot -f
```
### Docker alternative
```bash
cp .env.example .env && nano .env      # use DATABASE_URL=postgresql+asyncpg://taskbot:strongpassword@db:5432/taskbot
docker compose up -d --build
```

## Security notes
- Secrets only in `.env` (never commit it). Session strings are Fernet-encrypted in the database.
- OTP and 2FA messages are deleted immediately and never stored or logged. Delete Session also logs the session out on Telegram.
- Uploads: `.xlsx` only, size limited (`MAX_FILE_MB`), validated by opening with openpyxl; originals are read-only.
- Audit log: `data/logs/audit.log`. For a remote PostgreSQL use `?ssl=require` in `DATABASE_URL`.

## Railway deployment (GitHub)
1. Push this folder to a GitHub repository (`.env` is git-ignored — never commit it).
2. Railway → **New Project → Deploy from GitHub repo** → select the repo (builds with the included `Dockerfile` / `railway.toml`).
3. In the same project: **+ New → Database → PostgreSQL**.
4. Bot service → **Variables**:
   - `BOT_TOKEN`, `API_ID`, `API_HASH`, `ENCRYPTION_KEY`, `ADMIN_IDS`
   - `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` (use your database service name instead of `Postgres` if different).
     `postgresql://` URLs are converted to `postgresql+asyncpg://` automatically.
   - Optional: `MAX_FILE_MB`, `STEP_TIMEOUT`, `STEP_DELAY`, `ROW_DELAY`
5. Bot service → **Settings → Volumes → Add Volume**, mount path `/app/data` (keeps Excel files and logs across redeploys).
6. No domain / port is needed (the bot uses polling). Keep replicas at **1**.
7. Check **Deployments → Logs** for `Bot started`.
