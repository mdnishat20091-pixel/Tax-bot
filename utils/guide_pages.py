"""Pages of the in-bot "How to use" guide. Pure text, so it is easy to test."""


def build_pages(perms: set) -> list[tuple[str, str]]:
    overview = ("Overview", "This bot repeats the same steps in another Telegram bot for every row of an Excel file, "
                "using your own Telegram account.\n\n"
                "Just tap the buttons in order. You can reopen this guide any time with <b>❓ How to use</b> "
                "on the Home screen or <code>/help</code>.")
    wallet = ("Wallet & Plans", "Open <b>💰 Wallet & Plans</b>.\n\n"
              "1️⃣ <b>Deposit</b> → choose a payment method → send the money as shown → tap or type the amount "
              "→ send the TrxID.\n"
              "2️⃣ The admin approves it and the balance is added.\n"
              "3️⃣ <b>Buy Plan</b> (for example 7 or 15 days) from your balance.\n\n"
              "While your plan is active every feature is unlocked. You get a message 24 hours before it ends.")
    session = ("Telegram session", "Open <b>📱 Telegram Sessions → ➕ Add Session</b>.\n\n"
               "1️⃣ Send your <b>API ID</b> and <b>API Hash</b> (from my.telegram.org).\n"
               "2️⃣ Send the phone number, then the login code (and the 2FA password if you use one).\n\n"
               "The session is stored encrypted. One session = one Telegram account.")
    target = ("Target bot", "Open <b>🤖 Target Bot Settings → ➕ Add Bot</b> and send the @username of the bot to automate.\n\n"
              "Then open it and add a <b>configuration</b>: the exact text of each button the bot must tap "
              "(emoji and spaces included) and the Excel columns to read.\n"
              "For three values per row use <b>🧾 Tax → ⚙️ Tax Configurations</b>.")
    excel = ("Excel file", "Open <b>📤 Upload Excel</b> and send your <code>.xlsx</code> file.\n\n"
             "Every row becomes one job: column A and B (and C for Tax) are the values sent to the bot. "
             "Rows with an empty cell are skipped. Open the file to preview and validate the rows first.")
    start = ("Start a task", "Tap <b>▶️ Start Task</b> (or <b>🧾 Tax</b> for three values per row).\n\n"
             "Pick the session → bot → Excel file → sheet → configuration → starting row, then confirm.\n\n"
             "Speed (1x–5x) and the pause between rows are in <b>⚙️ Settings</b>.")
    monitor = ("Watch the result", "The live monitor shows progress, success / failed / review counts and the bot's last reply.\n\n"
               "You can pause, resume or stop the task, and retry the failed rows.\n"
               "<b>📜 Task History</b> keeps every run and lets you export the rows as CSV.")
    admin = ("Admin tools", "<b>👥 Allow Member</b> adds free members.\n"
             "<b>💳 Plans & Deposits</b>: create plans and payment methods, approve or reject deposits, "
             "and manage each user's balance and plan.")

    pages = [overview]
    wallet_first = "wallet" in perms and "task" not in perms
    if wallet_first:
        pages.append(wallet)
    pages += [session, target, excel, start, monitor]
    if "wallet" in perms and not wallet_first:
        pages.append(wallet)
    if "admin" in perms:
        pages.append(admin)
    return pages
