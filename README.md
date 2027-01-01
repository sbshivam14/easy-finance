# Easy Finance

Self-hosted, black-and-green money tracker: income and expenses, budgets, net worth, alerts, Apple Pay,
and split bills with friends (with optional two-way Splitwise sync).
It runs as one small Docker container (about 70 MB of memory) and keeps everything in one SQLite file on your own server.

In the steps below, replace `<server-ip>` with the address of the machine that runs Docker (for example `192.168.1.50`).

| What | Value |
|---|---|
| Port | **8082** (change it in `compose.yml` if it's taken) |
| Data | Docker volume `easy-finance_easy-finance-data` (one SQLite file) |
| Memory | about 70 MB, capped at 256 MB |
| Health check | `http://<server-ip>:8082/health` |

---

## 1. Install (about 5 minutes)

You need a Linux machine (or VM) with **Docker** and **Docker Compose**.

1. Get the code:
   ```bash
   git clone https://github.com/sbshivam14/easy-finance.git
   cd easy-finance
   ```
2. *(Optional, recommended)* Turn on a login:
   ```bash
   cp .env.example .env
   nano .env
   ```
   Set `APP_USER=` and `APP_PASSWORD=` (use a new password, not one you use elsewhere). Save with **Ctrl+O, Enter, Ctrl+X**.
   If the password contains a `$`, write it as `$$`.
   You'll get a sign-in page (not a browser pop-up). "Keep me signed in" lasts 90 days per device;
   **Settings → Sign out** signs that device out. Changing the password in `.env` signs every device out.
3. Set your time zone: in `compose.yml`, change `TZ: America/Toronto` to yours
   (e.g. `Europe/London`, `Asia/Kolkata`). Bills and reminders use it.
4. Build and start it (the first build takes 1–2 minutes):
   ```bash
   docker compose up -d --build
   ```
5. Check it's running – after about 20 seconds STATUS should say **healthy**:
   ```bash
   docker compose ps
   ```
6. Open **http://`<server-ip>`:8082** in your browser.

> If `docker compose` says "permission denied", add your user to the `docker` group and log in again,
> or put `sudo` in front.

---

## 2. Optional extras

- **Nice name instead of an IP:** point a local DNS name (e.g. `finance.home`) at your reverse proxy
  (Nginx Proxy Manager, Caddy, Traefik) and forward it to `<server-ip>:8082`.
- **Uptime monitor:** watch `http://<server-ip>:8082/health` (returns `ok`).
- **Dashboard tile:** add it to Homarr, Homepage or similar with the same address.

---

## 3. On your iPhone

1. In Safari open **http://`<server-ip>`:8082** → **Share** → **Add to Home Screen**. It opens full screen like an app.
2. Away from home: use a VPN to your home network (e.g. Tailscale or WireGuard) and the number address.
3. Apple Pay: in the app go to **Settings → Apple Pay → Easy Finance** and follow the 6 steps
   (about 2 minutes in the Shortcuts app).

---

## 4. First things to set up in the app

1. **Accounts** – rename Chequing / Credit Card / Cash, add your other cards. For each card set the
   **Payment due day** and **Name in Apple Wallet**.
2. **Categories** – add your own; drag one onto another to make it a sub-category.
3. **Budgets** – type a monthly amount next to each category.
4. **Recurring** – rent, phone, subscriptions, paycheque (monthly or every 7/14/28/any days).
5. **Net Worth** – add gold (grams × price), stocks, savings, loans.
6. **Friends & Splits** – add the friends you share bills with (or connect Splitwise, below).

---

## Split bills with friends

Paid $100 for dinner but only $25 was yours? In the ＋ sheet enter **100**, pick the category and turn on
**Split with friends**. Pick your friends (or add one right there) and tap **Split equally**, or type each part.

- Your card goes down by **$100**, which is what actually left your account.
- Budgets, charts and reports count only **your $25**.
- The other $75 shows on **Friends & Splits** as money your friends owe you.

**A friend paid?** Under *Who paid?* pick the friend and enter your share. Your share counts as spending,
nothing leaves your accounts, and Friends shows that you owe them.

**Settle up:** on Friends & Splits tap **Settle up** when someone pays you back (or you pay them). The money
moves in or out of the account you pick, but it isn't counted as income or spending.

### Splitwise (optional)

Easy Finance keeps your bills in step with Splitwise, both ways.

1. On a computer, open **secure.splitwise.com/apps** and sign in.
2. Click **Register your application**. Name: *Easy Finance*, Homepage URL: *http://localhost*. Save.
3. Under **API keys**, click **Create API key** and copy it.
4. In Easy Finance: **Settings → Splitwise**, paste the key, pick the account your Splitwise bills are paid
   from and the date to start from, then **Connect & sync**.

Each Splitwise bill comes in once: what you paid leaves that account, only your share counts as spending,
and each friend's balance matches Splitwise. Payments in Splitwise become settle-ups, and edits and deletes
in Splitwise follow along. It syncs when you open the app (at most every 15 minutes) or when you tap **Sync now**.

Bills you add in Easy Finance go to Splitwise too: split a bill with a friend marked **Splitwise** (or record
a settle-up with them) and it appears in Splitwise right away. Edits and deletes follow. Friends you added only in
Easy Finance stay here. If Splitwise can't be reached, the change waits and is sent on the next sync. You can
turn this off in **Settings → Splitwise → Send bills I add here to Splitwise**.
Pick the currency bills are sent in on **Friends & Splits → Splitwise currency** (by default, your Splitwise account's currency).

The server needs internet access to reach Splitwise; your key is stored only in your own database.

---

## Backups

- **In the app:** **Settings → Your data → Download backup** saves one `.db` file (friends, splits and
  Splitwise settings included).
- **Restore:** **Settings → Restore backup**. A safety copy of your current data is saved first, so you can undo it.
- **Whole machine:** back up the VM or the Docker volume with your usual backup tool.

---

## Updating to a new version

Your data is in the Docker volume, so updating the code never touches it.

```bash
cd easy-finance
git pull
docker compose up -d --build
```
Your `.env` file is kept. Older databases are upgraded automatically on start.

---

## Handy commands (run inside the `easy-finance` folder)

| Task | Command |
|---|---|
| See if it's running | `docker compose ps` |
| Show the log | `docker compose logs --tail 50` |
| Restart | `docker compose restart` |
| Stop | `docker compose down` (data is kept) |
| Start again | `docker compose up -d` |
| Where the data is | `docker volume inspect easy-finance_easy-finance-data` |

**Never run `docker compose down -v`** – the `-v` deletes the data volume.

## Troubleshooting

- **Port 8082 already in use:** change the left number in `compose.yml` (`"8083:8000"`), then `docker compose up -d`.
- **Page won't load:** `docker compose logs --tail 50` and look at the last lines.
- **Wrong dates on bills/reminders:** check `TZ` in `compose.yml`.
- **Forgot the login:** edit `.env`, then `docker compose up -d`. To turn the login off, delete `.env` and run `docker compose up -d`.
- **Too many wrong passwords:** the sign-in page makes you wait a little longer after each try past five. Restarting the container (`docker compose restart`) clears it.
