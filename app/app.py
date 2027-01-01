"""Easy Finance - a small self-hosted income & expense tracker.

Flask + SQLite. Amounts are stored as integer cents.
"""
import csv
import hmac
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Flask, Response, g, jsonify, redirect, request, send_file, send_from_directory, session

DATA_DIR = os.environ.get("DATA_DIR", "/data")
# "today" is your local day (set TZ in compose.yml), not the server's UTC day
try:
    LOCAL_TZ = ZoneInfo(os.environ.get("TZ") or "America/Toronto")
except ZoneInfoNotFoundError:
    LOCAL_TZ = ZoneInfo("UTC")


def local_today():
    return datetime.now(LOCAL_TZ).date()
DB_PATH = os.path.join(DATA_DIR, "easy-finance.db")
APP_USER = os.environ.get("APP_USER", "")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # largest backup file accepted for restore
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0  # always serve the newest page after an update
LOGIN_ON = bool(APP_USER and APP_PASSWORD)
app.config.update(SESSION_COOKIE_NAME="ef_session", SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "") == "1",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=90))


def load_secret_key():
    """A random key kept next to the database, so sign-ins survive restarts and updates."""
    path = os.path.join(DATA_DIR, "secret.key")
    try:
        with open(path) as f:
            key = f.read().strip()
        if key:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(key)
        os.chmod(path, 0o600)
    except OSError:
        pass  # read-only data folder: sign-ins last until the next restart
    return key


app.secret_key = load_secret_key()
SAFETY_DIR = os.path.join(DATA_DIR, "safety-copies")
KEEP_SAFETY_COPIES = 5

# ---------------------------------------------------------------- database

TX_TABLE = """CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('expense','income','transfer','settle')),
  amount_cents INTEGER NOT NULL,
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
  description TEXT DEFAULT '',
  tags TEXT DEFAULT '',
  recurring_id INTEGER,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  to_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
  share_cents INTEGER,
  splitwise_id TEXT,
  sw_dirty INTEGER DEFAULT 0,
  sw_full INTEGER DEFAULT 0
);"""

# Friends you split bills with. A transaction's split rows say, per friend, how much of it they
# owe you (positive) or you owe them (negative). A friend's balance is the sum of their rows.
FRIENDS_SCHEMA = """
CREATE TABLE IF NOT EXISTS friends (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  color TEXT DEFAULT '#22c55e',
  splitwise_id TEXT,
  opening_cents INTEGER DEFAULT 0,
  archived INTEGER DEFAULT 0,
  sw_other TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tx_splits (
  tx_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  friend_id INTEGER NOT NULL REFERENCES friends(id) ON DELETE CASCADE,
  amount_cents INTEGER NOT NULL,
  PRIMARY KEY (tx_id, friend_id)
);
CREATE INDEX IF NOT EXISTS idx_splits_friend ON tx_splits(friend_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tx_splitwise ON transactions(splitwise_id) WHERE splitwise_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS sw_deleted (splitwise_id TEXT PRIMARY KEY);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('expense','income')),
  icon TEXT DEFAULT '',
  color TEXT DEFAULT '#22c55e',
  budget_cents INTEGER DEFAULT 0,
  sort INTEGER DEFAULT 0,
  parent_id INTEGER
);
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT DEFAULT 'bank',
  color TEXT DEFAULT '#22c55e',
  opening_cents INTEGER DEFAULT 0,
  limit_cents INTEGER DEFAULT 0,
  sort INTEGER DEFAULT 0,
  due_day INTEGER DEFAULT 0,
  wallet_name TEXT DEFAULT ''
);
""" + TX_TABLE + """
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
CREATE TABLE IF NOT EXISTS recurring (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL CHECK (type IN ('expense','income')),
  amount_cents INTEGER NOT NULL,
  category_id INTEGER,
  account_id INTEGER,
  description TEXT DEFAULT '',
  day INTEGER NOT NULL DEFAULT 1,
  start_month TEXT NOT NULL,
  last_month TEXT DEFAULT '',
  active INTEGER DEFAULT 1,
  freq TEXT DEFAULT 'monthly',
  every_days INTEGER DEFAULT 0,
  next_date TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS goals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  icon TEXT DEFAULT '🎯',
  target_cents INTEGER NOT NULL,
  saved_cents INTEGER DEFAULT 0,
  deadline TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tabs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  icon TEXT DEFAULT '📁',
  filter TEXT DEFAULT '{}',
  budget_cents INTEGER DEFAULT 0,
  sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS holdings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'other',
  quantity REAL DEFAULT 0,
  unit TEXT DEFAULT '',
  unit_price_cents INTEGER DEFAULT 0,
  value_cents INTEGER DEFAULT 0,
  cost_cents INTEGER DEFAULT 0,
  note TEXT DEFAULT '',
  sort INTEGER DEFAULT 0,
  updated_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS holding_values (
  holding_id INTEGER NOT NULL,
  date TEXT NOT NULL,
  value_cents INTEGER NOT NULL,
  PRIMARY KEY (holding_id, date)
);
"""

DEFAULT_CATEGORIES = [
    ("Housing", "expense", "🏠", "#16a34a"),
    ("Groceries", "expense", "🛒", "#22c55e"),
    ("Dining Out", "expense", "🍔", "#4ade80"),
    ("Car", "expense", "🚗", "#86efac"),
    ("Transit", "expense", "🚌", "#bbf7d0"),
    ("Utilities", "expense", "💡", "#15803d"),
    ("Phone & Internet", "expense", "📱", "#10b981"),
    ("Subscriptions", "expense", "📺", "#34d399"),
    ("Shopping", "expense", "🛍️", "#a3e635"),
    ("Health", "expense", "💊", "#65a30d"),
    ("Entertainment", "expense", "🎮", "#84cc16"),
    ("Home Lab", "expense", "🖥️", "#059669"),
    ("Travel", "expense", "✈️", "#6ee7b7"),
    ("Other", "expense", "📦", "#6b7280"),
    ("Salary", "income", "💼", "#22c55e"),
    ("Freelance", "income", "💻", "#4ade80"),
    ("Gifts", "income", "🎁", "#86efac"),
    ("Other Income", "income", "💰", "#16a34a"),
]
DEFAULT_SUBCATEGORIES = {
    "Car": [("Gas", "⛽"), ("Maintenance", "🔧"), ("Car Payment (EMI)", "🏦"), ("Insurance", "🛡️")],
}
DEFAULT_ACCOUNTS = [("Chequing", "bank"), ("Credit Card", "credit"), ("Cash", "cash")]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(SCHEMA)
    migrate(db)
    if db.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        for i, (n, t, ic, c) in enumerate(DEFAULT_CATEGORIES):
            db.execute(
                "INSERT INTO categories(name,type,icon,color,sort) VALUES (?,?,?,?,?)",
                (n, t, ic, c, i),
            )
        for parent, subs in DEFAULT_SUBCATEGORIES.items():
            pid, ptype, pcolor = db.execute(
                "SELECT id, type, color FROM categories WHERE name=?", (parent,)).fetchone()
            for j, (n, ic) in enumerate(subs):
                db.execute(
                    "INSERT INTO categories(name,type,icon,color,sort,parent_id) VALUES (?,?,?,?,?,?)",
                    (n, ptype, ic, pcolor, j, pid),
                )
        for n, k in DEFAULT_ACCOUNTS:
            db.execute("INSERT INTO accounts(name,kind) VALUES (?,?)", (n, k))
        db.execute("INSERT OR IGNORE INTO settings VALUES ('currency','$')")
    db.commit()
    db.close()


def migrate(db):
    """Add columns introduced after the first version."""
    def cols(t):
        return {r[1] for r in db.execute(f"PRAGMA table_info({t})")}
    if "parent_id" not in cols("categories"):
        db.execute("ALTER TABLE categories ADD COLUMN parent_id INTEGER")
    tx_sql = db.execute("SELECT sql FROM sqlite_master WHERE name='transactions'").fetchone()[0]
    if "'settle'" not in tx_sql:  # rebuild to allow new types (SQLite can't alter a CHECK)
        keep = ",".join(c for c in ("id", "date", "type", "amount_cents", "category_id", "account_id",
                                    "description", "tags", "recurring_id", "created_at", "to_account_id",
                                    "share_cents", "splitwise_id", "sw_dirty", "sw_full") if c in cols("transactions"))
        db.commit()
        db.execute("PRAGMA legacy_alter_table=ON")  # don't repoint other tables at the old copy
        db.execute("ALTER TABLE transactions RENAME TO transactions_old")
        db.executescript(TX_TABLE)
        db.executescript(
            f"INSERT INTO transactions({keep}) SELECT {keep} FROM transactions_old;"
            "DROP TABLE transactions_old;"
            "CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);")
        db.execute("PRAGMA legacy_alter_table=OFF")
    tc = cols("transactions")
    for name in ("sw_dirty", "sw_full"):
        if name not in tc:
            db.execute(f"ALTER TABLE transactions ADD COLUMN {name} INTEGER DEFAULT 0")
    db.executescript(FRIENDS_SCHEMA)
    if "sw_other" not in cols("friends"):
        db.execute("ALTER TABLE friends ADD COLUMN sw_other TEXT DEFAULT ''")
    ac = cols("accounts")
    if "limit_cents" not in ac:
        db.execute("ALTER TABLE accounts ADD COLUMN limit_cents INTEGER DEFAULT 0")
    if "sort" not in ac:
        db.execute("ALTER TABLE accounts ADD COLUMN sort INTEGER DEFAULT 0")
    if "due_day" not in ac:
        db.execute("ALTER TABLE accounts ADD COLUMN due_day INTEGER DEFAULT 0")
    if "wallet_name" not in ac:
        db.execute("ALTER TABLE accounts ADD COLUMN wallet_name TEXT DEFAULT ''")
    rc = cols("recurring")
    for name, ddl in (("freq", "TEXT DEFAULT 'monthly'"), ("every_days", "INTEGER DEFAULT 0"),
                      ("next_date", "TEXT DEFAULT ''")):
        if name not in rc:
            db.execute(f"ALTER TABLE recurring ADD COLUMN {name} {ddl}")


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------- helpers

def month_of(d=None):
    return (d or local_today()).strftime("%Y-%m")


def shift_month(m, n):
    y, mo = map(int, m.split("-"))
    idx = y * 12 + (mo - 1) + n
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def months_back(end, count):
    return [shift_month(end, -i) for i in range(count - 1, -1, -1)]


def days_in_month(m):
    y, mo = map(int, m.split("-"))
    nxt = date(y + (mo == 12), mo % 12 + 1, 1)
    return (nxt - date(y, mo, 1)).days


def to_cents(v):
    if v is None or v == "":
        return 0
    s = str(v).replace("$", "").replace(",", "").strip()
    return int(round(float(s) * 100))


def valid_month(m):
    try:
        datetime.strptime(m, "%Y-%m")
        return m
    except (TypeError, ValueError):
        return month_of()


def apply_recurring(db):
    """Create transactions for recurring items that have come due."""
    today = local_today()
    cur_m = month_of(today)
    # take the write lock first, so two requests at the same moment can't add the same bill twice
    db.execute("BEGIN IMMEDIATE")
    for r in rows(db.execute("SELECT * FROM recurring WHERE active=1")):
        if r["freq"] == "days":
            nd, step = r["next_date"], max(1, r["every_days"] or 1)
            if not nd:
                continue
            start = nd
            while nd <= today.isoformat():
                db.execute(
                    "INSERT INTO transactions(date,type,amount_cents,category_id,account_id,description,recurring_id)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (nd, r["type"], r["amount_cents"], r["category_id"], r["account_id"],
                     r["description"], r["id"]),
                )
                nd = (date.fromisoformat(nd) + timedelta(days=step)).isoformat()
            if nd != start:
                db.execute("UPDATE recurring SET next_date=? WHERE id=?", (nd, r["id"]))
            continue
        m = shift_month(r["last_month"], 1) if r["last_month"] else r["start_month"]
        last = r["last_month"]
        while m <= cur_m:
            day = min(r["day"], days_in_month(m))
            d = f"{m}-{day:02d}"
            if d > today.isoformat():
                break
            db.execute(
                "INSERT INTO transactions(date,type,amount_cents,category_id,account_id,description,recurring_id)"
                " VALUES (?,?,?,?,?,?,?)",
                (d, r["type"], r["amount_cents"], r["category_id"], r["account_id"],
                 r["description"], r["id"]),
            )
            last = m
            m = shift_month(m, 1)
        if last != r["last_month"]:
            db.execute("UPDATE recurring SET last_month=? WHERE id=?", (last, r["id"]))
    db.commit()


def next_dates(r, after, until):
    """Dates (ISO) a recurring rule will fire after `after` up to and including `until`."""
    out = []
    if r["freq"] == "days":
        if not r["next_date"]:
            return out
        d, step = date.fromisoformat(r["next_date"]), max(1, r["every_days"] or 1)
        while d <= until:
            if d > after:
                out.append(d.isoformat())
            d += timedelta(days=step)
        return out
    m = shift_month(r["last_month"], 1) if r["last_month"] else r["start_month"]
    while m <= month_of(until):
        d = date.fromisoformat(f"{m}-{min(r['day'], days_in_month(m)):02d}")
        if after < d <= until:
            out.append(d.isoformat())
        m = shift_month(m, 1)
    return out


def build_filter(f, alias="t"):
    """Turn a tab/transaction filter dict into a SQL WHERE fragment."""
    where, args = [], []
    if f.get("type") in ("expense", "income", "transfer", "settle"):
        where.append(f"{alias}.type = ?")
        args.append(f["type"])
    cats = [int(c) for c in f.get("category_ids") or []]
    if cats:
        q = ",".join("?" * len(cats))
        where.append(f"({alias}.category_id IN ({q}) OR {alias}.category_id IN"
                     f" (SELECT id FROM categories WHERE parent_id IN ({q})))")
        args += cats + cats
    accs = [int(a) for a in f.get("account_ids") or []]
    if accs:
        q = ",".join("?" * len(accs))
        where.append(f"({alias}.account_id IN ({q}) OR {alias}.to_account_id IN ({q}))")
        args += accs + accs
    if f.get("tag"):
        where.append(f"(',' || REPLACE(LOWER({alias}.tags),' ','') || ',') LIKE ?")
        args.append(f"%,{f['tag'].lower().replace(' ', '')},%")
    if f.get("q"):
        where.append(f"LOWER({alias}.description) LIKE ?")
        args.append(f"%{f['q'].lower()}%")
    return where, args


def amt(a="t."):
    """What a transaction counts as in reports: for a split expense only your share."""
    return (f"(CASE WHEN {a}type='expense' THEN COALESCE({a}share_cents,{a}amount_cents)"
            f" ELSE {a}amount_cents END)")


# only these count as earning or spending (transfers and settle-ups just move money)
REAL = "IN ('expense','income')"

# join that maps each transaction to its main (top-level) category as "c"
ROLLUP_JOIN = (" LEFT JOIN categories sc ON sc.id=t.category_id"
               " LEFT JOIN categories c ON c.id=COALESCE(sc.parent_id, sc.id)")


def summarize(db, month, flt=None):
    """Totals, category split, daily series and 12-month trend for a filter."""
    flt = flt or {}
    w, a = build_filter(flt)
    base = (" AND " + " AND ".join(w)) if w else ""

    def totals(m):
        r = db.execute(
            "SELECT COALESCE(SUM(CASE WHEN type='income' THEN amount_cents END),0) inc,"
            " COALESCE(SUM(CASE WHEN type='expense' THEN " + amt() + " END),0) exp,"
            " COUNT(CASE WHEN type " + REAL + " THEN 1 END) n FROM transactions t WHERE substr(date,1,7)=?" + base,
            [m] + a,
        ).fetchone()
        return {"income": r["inc"], "expense": r["exp"], "net": r["inc"] - r["exp"], "count": r["n"]}

    cur = totals(month)
    prev = totals(shift_month(month, -1))

    by_cat = rows(db.execute(
        "SELECT t.type, c.id, COALESCE(c.name,'Uncategorized') name, COALESCE(c.icon,'') icon,"
        " COALESCE(c.color,'#6b7280') color, COALESCE(c.budget_cents,0) budget_cents,"
        " SUM(" + amt() + ") total FROM transactions t" + ROLLUP_JOIN +
        " WHERE substr(t.date,1,7)=? AND t.type " + REAL + base + " GROUP BY t.type, c.id ORDER BY total DESC",
        [month] + a,
    ))

    daily_rows = db.execute(
        "SELECT CAST(substr(date,9,2) AS INTEGER) d, type, SUM(" + amt() + ") s FROM transactions t"
        " WHERE substr(date,1,7)=? AND type " + REAL + base + " GROUP BY d, type",
        [month] + a,
    ).fetchall()
    n_days = days_in_month(month)
    daily = [{"day": i + 1, "income": 0, "expense": 0} for i in range(n_days)]
    for r in daily_rows:
        daily[r["d"] - 1][r["type"]] = r["s"]

    trend_months = months_back(month, 12)
    trend_rows = db.execute(
        "SELECT substr(date,1,7) m, type, SUM(" + amt() + ") s FROM transactions t"
        " WHERE substr(date,1,7) BETWEEN ? AND ? AND type " + REAL + base + " GROUP BY m, type",
        [trend_months[0], trend_months[-1]] + a,
    ).fetchall()
    tmap = {m: {"month": m, "income": 0, "expense": 0} for m in trend_months}
    for r in trend_rows:
        tmap[r["m"]][r["type"]] = r["s"]
    trend = [dict(v, net=v["income"] - v["expense"]) for v in tmap.values()]

    return {
        "month": month,
        "totals": cur,
        "previous": prev,
        "by_category": by_cat,
        "daily": daily,
        "trend": trend,
    }


def list_transactions(db, flt, month=None, date_from=None, date_to=None, limit=2000):
    w, a = build_filter(flt)
    if month:
        w.append("substr(t.date,1,7)=?")
        a.append(month)
    if date_from:
        w.append("t.date >= ?")
        a.append(date_from)
    if date_to:
        w.append("t.date <= ?")
        a.append(date_to)
    sql = (
        "SELECT t.*, c.name category, COALESCE(NULLIF(c.icon,''), pc.icon) icon, c.color color,"
        " pc.name parent_category, ac.name account, ta.name to_account"
        " FROM transactions t LEFT JOIN categories c ON c.id=t.category_id"
        " LEFT JOIN categories pc ON pc.id=c.parent_id"
        " LEFT JOIN accounts ac ON ac.id=t.account_id"
        " LEFT JOIN accounts ta ON ta.id=t.to_account_id"
        + (" WHERE " + " AND ".join(w) if w else "")
        + " ORDER BY t.date DESC, t.id DESC LIMIT ?"
    )
    return attach_splits(db, rows(db.execute(sql, a + [limit])))


def attach_splits(db, items):
    """Add each transaction's split rows (friend, amount) and, for bills a friend paid, who paid."""
    ids = [t["id"] for t in items]
    by_tx = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in db.execute(
                "SELECT s.tx_id, s.friend_id, s.amount_cents, f.name FROM tx_splits s"
                " JOIN friends f ON f.id=s.friend_id WHERE s.tx_id IN (" + ",".join("?" * len(chunk)) + ")"
                " ORDER BY f.name", chunk):
            by_tx.setdefault(r["tx_id"], []).append(
                {"friend_id": r["friend_id"], "name": r["name"], "amount_cents": r["amount_cents"]})
    for t in items:
        t["splits"] = by_tx.get(t["id"], [])
        payer = [x for x in t["splits"] if x["amount_cents"] < 0]
        t["paid_by"] = payer[0] if t["type"] == "expense" and not t["account_id"] and payer else None
    return items


# ---------------------------------------------------------------- auth

_fails = {}  # ip -> (failed tries, time of the last one); slows down password guessing
OPEN_PATHS = ("/health", "/manifest.webmanifest", "/login", "/api/login", "/api/logout")


def signed_in():
    return not LOGIN_ON or (session.get("user") == APP_USER and session.get("v") == login_version())


def login_version():
    # changing the user or password in .env signs everyone out
    return hmac.new(app.secret_key.encode(), (APP_USER + "\0" + APP_PASSWORD).encode(), "sha256").hexdigest()[:16]


@app.before_request
def auth_and_recurring():
    p = request.path
    open_ = p in OPEN_PATHS or p.startswith("/static/icon-") or p in ("/static/login.css", "/static/login.js")
    if not open_ and not signed_in():
        if p.startswith("/api/"):
            return jsonify({"error": "Please sign in", "login": True}), 401
        nxt = request.full_path if request.query_string else p
        return redirect("/login" + ("?next=" + urllib.parse.quote(nxt, safe="") if p != "/" else ""))
    if p.startswith("/api/") and p not in OPEN_PATHS:
        apply_recurring(get_db())
    return None


@app.get("/login")
def login_page():
    if signed_in():
        return redirect(safe_next(request.args.get("next")))
    return send_from_directory(app.static_folder, "login.html")


def safe_next(nxt):
    # only go back to a page of this app, never to another site
    if nxt and nxt.startswith("/") and not nxt.startswith("//") and not nxt.startswith("/\\"):
        return nxt
    return "/"


@app.post("/api/login")
def login():
    if not LOGIN_ON:
        return {"ok": True}
    ip = request.remote_addr or ""  # behind a proxy this is the proxy: fine for one household
    tries, last = _fails.get(ip, (0, 0.0))
    wait = int(min(300, 2 ** (tries - 4) * 15) - (time.time() - last)) if tries >= 5 else 0
    if wait > 0:
        return jsonify({"error": f"Too many tries. Wait {wait} seconds and try again."}), 429
    b = request.get_json(silent=True) or {}
    user, pw = str(b.get("username", "")), str(b.get("password", ""))
    ok = hmac.compare_digest(user.encode(), APP_USER.encode()) & hmac.compare_digest(pw.encode(), APP_PASSWORD.encode())
    if not ok:
        _fails[ip] = (tries + 1, time.time())
        time.sleep(0.4)
        return jsonify({"error": "That username or password isn't right."}), 401
    _fails.pop(ip, None)
    session.clear()
    session["user"], session["v"] = APP_USER, login_version()
    session.permanent = bool(b.get("remember", True))
    return {"ok": True, "next": safe_next(b.get("next"))}


@app.post("/api/logout")
def logout():
    session.clear()
    return {"ok": True}


# ---------------------------------------------------------------- pages

@app.get("/")
@app.get("/add")  # opened by the iPhone Apple Pay automation; the page reads the details from the link
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/manifest.webmanifest")
def manifest():
    return send_from_directory(app.static_folder, "manifest.webmanifest",
                               mimetype="application/manifest+json")


@app.get("/health")
def health():
    get_db().execute("SELECT 1")
    return {"status": "ok"}


# ---------------------------------------------------------------- read APIs

@app.get("/api/bootstrap")
def bootstrap():
    db = get_db()
    tabs = rows(db.execute("SELECT * FROM tabs ORDER BY sort, id"))
    for t in tabs:
        t["filter"] = json.loads(t["filter"] or "{}")
    return jsonify({
        "categories": rows(db.execute("SELECT * FROM categories ORDER BY type, sort, name")),
        "accounts": rows(db.execute("SELECT * FROM accounts ORDER BY sort, id")),
        "tabs": tabs,
        "settings": public_settings(db),
        "friends": rows(db.execute("SELECT id, name, color, archived, splitwise_id FROM friends ORDER BY name")),
        "today": local_today().isoformat(),
    })


def public_settings(db):
    out = {r["key"]: r["value"] for r in db.execute("SELECT * FROM settings")}
    key = out.pop(SW_KEY, "")
    out["splitwise_connected"] = "1" if key else ""
    out["splitwise_key_hint"] = ("••••" + key[-4:]) if key else ""
    maybe_auto_sync(key, out.get("splitwise_last_sync", ""))
    out["login_on"] = "1" if LOGIN_ON else ""
    return out


@app.get("/api/dashboard")
def dashboard():
    db = get_db()
    month = valid_month(request.args.get("month"))
    data = summarize(db, month)
    data["recent"] = list_transactions(db, {}, limit=8)
    data["goals"] = rows(db.execute("SELECT * FROM goals ORDER BY id"))
    data["accounts"] = account_stats(db, month)
    data["wealth"] = wealth_summary(db, month)
    data["budgets"] = [c for c in category_spending(db, month, "expense") if c["budget_cents"] > 0]
    data["friends"] = friends_summary(db)
    # upcoming recurring items until the end of this month
    today = local_today()
    end = date.fromisoformat(f"{month_of(today)}-{days_in_month(month_of(today)):02d}")
    upcoming = []
    for r in rows(db.execute(
            "SELECT r.*, c.name category, c.icon icon FROM recurring r"
            " LEFT JOIN categories c ON c.id=r.category_id WHERE r.active=1")):
        for due in next_dates(r, today, end):
            upcoming.append(dict(r, due=due))
    upcoming.sort(key=lambda r: r["due"])
    data["upcoming"] = upcoming
    return jsonify(data)


TREND_RANGES = ("1m", "3m", "6m", "1y", "3y")


def trend_buckets(db, month, rng):
    """Earnings/expenses for a period ending with `month`, grouped so the chart stays readable:
    1m by day, 3m by week, 6m and 1y by month, 3y by quarter."""
    end = min(date.fromisoformat(f"{month}-{days_in_month(month):02d}"), local_today())  # no future days
    months = {"1m": 1, "3m": 3, "6m": 6, "1y": 12, "3y": 36}[rng]
    start = date.fromisoformat(f"{shift_month(month, -(months - 1))}-01")
    if rng == "3y":  # 12 whole quarters, ending with the quarter `month` is in
        y, m = int(month[:4]), int(month[5:7])
        q_first = f"{y}-{(m - 1) // 3 * 3 + 1:02d}"
        start = date.fromisoformat(f"{shift_month(q_first, -33)}-01")
    daily = {}
    for r in db.execute(
            "SELECT date, type, SUM(" + amt("") + ") s FROM transactions WHERE date BETWEEN ? AND ?"
            " AND type " + REAL + " GROUP BY date, type", (start.isoformat(), end.isoformat())):
        daily.setdefault(r["date"], {"income": 0, "expense": 0})[r["type"]] = r["s"]

    def key(d):
        if rng == "1m":
            return d.isoformat()
        if rng == "3m":
            return (d - timedelta(days=d.weekday())).isoformat()  # week starting Monday
        if rng == "3y":
            return f"{d.year}-Q{(d.month - 1) // 3 + 1}"
        return d.strftime("%Y-%m")

    buckets, d = {}, start
    while d <= end:
        k = key(d)
        b = buckets.setdefault(k, {"key": k, "start": d.isoformat(), "end": d.isoformat(), "income": 0, "expense": 0})
        b["end"] = d.isoformat()
        day = daily.get(d.isoformat())
        if day:
            b["income"] += day["income"]
            b["expense"] += day["expense"]
        d += timedelta(days=1)
    out = list(buckets.values())
    for b in out:
        b["net"] = b["income"] - b["expense"]
    return out


@app.get("/api/trend")
def trend():
    db = get_db()
    rng = request.args.get("range") if request.args.get("range") in TREND_RANGES else "3y"
    return jsonify({"range": rng, "unit": {"1m": "day", "3m": "week", "3y": "quarter"}.get(rng, "month"),
                    "buckets": trend_buckets(db, valid_month(request.args.get("month")), rng)})


ALERT_DEFAULTS = {"alert_budget_on": "1", "alert_budget_pct": "80", "alert_bills_on": "1",
                  "alert_bill_days": "3", "alert_cards_on": "1", "alert_card_days": "5"}


def setting(db, key):
    r = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r and r["value"] not in (None, "") else ALERT_DEFAULTS.get(key, "")


def when_text(days):
    return "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"


def build_alerts(db):
    """Things that need attention right now: budgets near/over, bills due soon, card payments due."""
    today = local_today()
    month = month_of(today)
    cur = (db.execute("SELECT value FROM settings WHERE key='currency'").fetchone() or {"value": "$"})["value"] or "$"

    def m(c):
        return f"{cur}{c / 100:,.2f}"

    out = []
    if setting(db, "alert_budget_on") == "1":
        pct_limit = max(1, min(100, int(setting(db, "alert_budget_pct") or 80)))
        for c in category_spending(db, month, "expense"):
            if not c["budget_cents"]:
                continue
            pct = c["spent"] * 100 / c["budget_cents"]
            if c["spent"] > c["budget_cents"]:
                out.append({"id": f"budget:{c['id']}:{month}:over", "type": "budget", "level": "danger",
                            "icon": c["icon"] or "🎯", "title": f"Over budget: {c['name']}",
                            "body": f"Spent {m(c['spent'])} of {m(c['budget_cents'])} this month "
                                    f"({pct:.0f}%), {m(c['spent'] - c['budget_cents'])} over.",
                            "link": "#budgets", "sort": 0})
            elif pct >= pct_limit:
                out.append({"id": f"budget:{c['id']}:{month}:near", "type": "budget", "level": "warn",
                            "icon": c["icon"] or "🎯", "title": f"{c['name']} is at {pct:.0f}% of its budget",
                            "body": f"{m(c['budget_cents'] - c['spent'])} left of {m(c['budget_cents'])} for this month.",
                            "link": "#budgets", "sort": 1})
    if setting(db, "alert_bills_on") == "1":
        ahead = max(0, min(31, int(setting(db, "alert_bill_days") or 3)))
        for r in rows(db.execute(
                "SELECT r.*, c.name category, c.icon icon, a.name account FROM recurring r"
                " LEFT JOIN categories c ON c.id=r.category_id LEFT JOIN accounts a ON a.id=r.account_id"
                " WHERE r.active=1 AND r.type='expense'")):
            for due in next_dates(r, today - timedelta(days=1), today + timedelta(days=ahead)):
                days = (date.fromisoformat(due) - today).days
                out.append({"id": f"bill:{r['id']}:{due}", "type": "bill", "level": "warn" if days <= 1 else "info",
                            "icon": r["icon"] or "🔁", "title": f"{r['description'] or r['category']} is due {when_text(days)}",
                            "body": m(r["amount_cents"]) + (f" from {r['account']}" if r["account"] else "")
                                    + f" · {date.fromisoformat(due).strftime('%b %-d')}",
                            "link": "#recurring", "sort": 2, "date": due})
    if setting(db, "alert_cards_on") == "1":
        ahead = max(0, min(31, int(setting(db, "alert_card_days") or 5)))
        for a in account_stats(db, month):
            if a["kind"] != "credit" or not a["due_day"]:
                continue
            owed = -a["balance"]
            due = date(today.year, today.month, min(a["due_day"], days_in_month(month)))
            if due < today:
                nm = shift_month(month, 1)
                due = date.fromisoformat(f"{nm}-{min(a['due_day'], days_in_month(nm)):02d}")
            days = (due - today).days
            if owed > 0 and days <= ahead:
                out.append({"id": f"card:{a['id']}:{due.isoformat()}", "type": "card",
                            "level": "danger" if days <= 1 else "warn", "icon": "💳",
                            "title": f"{a['name']}: payment due {when_text(days)}",
                            "body": f"{m(owed)} owed · due {due.strftime('%b %-d')}",
                            "link": "#accounts", "sort": 1, "date": due.isoformat()})
    out.sort(key=lambda x: ({"danger": 0, "warn": 1, "info": 2}[x["level"]], x.get("date", ""), x["sort"]))
    return out


@app.get("/api/alerts")
def alerts():
    db = get_db()
    items = build_alerts(db)
    try:
        dismissed = set(json.loads(setting(db, "dismissed_alerts") or "[]"))
    except ValueError:
        dismissed = set()
    active = {a["id"] for a in items}
    if dismissed - active:  # forget dismissals for alerts that no longer apply
        db.execute("INSERT OR REPLACE INTO settings VALUES ('dismissed_alerts', ?)",
                   (json.dumps(sorted(dismissed & active)),))
        db.commit()
    return jsonify([a for a in items if a["id"] not in dismissed])


@app.post("/api/alerts/dismiss")
def dismiss_alerts():
    db = get_db()
    ids = body().get("ids") or []
    try:
        dismissed = set(json.loads(setting(db, "dismissed_alerts") or "[]"))
    except ValueError:
        dismissed = set()
    dismissed |= {str(i) for i in ids}
    db.execute("INSERT OR REPLACE INTO settings VALUES ('dismissed_alerts', ?)", (json.dumps(sorted(dismissed)),))
    db.commit()
    return {"ok": True}


def normalize_merchant(m):
    """'PETRO-CANADA #1234' and 'Petro-Canada' should match: lower case, no store numbers or punctuation."""
    m = re.sub(r"#\s*\d+|\bstore\s*\d+|\d{3,}", " ", (m or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", m).strip()


CARD_WORDS = {"card", "the", "credit", "debit", "payment"}


def card_key(name):
    """'American Express Cobalt® Card' -> 'amex cobalt': no symbols, capitals or filler words."""
    t = re.sub(r"[^a-z0-9+]+", " ", (name or "").lower().replace("american express", "amex"))
    return " ".join(w for w in t.split() if w not in CARD_WORDS)


@app.get("/api/suggest")
def suggest():
    """For a payment from Apple Pay: which account the card is, which category was used last time,
    and whether the same payment was already entered today."""
    db = get_db()
    merchant, card = request.args.get("merchant", ""), request.args.get("card", "").strip().lower()
    out = {"account_id": None, "category_id": None, "last": None, "duplicate": None}
    if card:
        accts = rows(db.execute("SELECT * FROM accounts ORDER BY sort, id"))
        c = card_key(card)
        cw = set(c.split())

        def has(name):  # every word of the name appears in what Wallet sent (or the other way round)
            k = card_key(name)
            return bool(k) and (k in c or c in k or set(k.split()) <= cw)

        exact = [a for a in accts if c and card_key(a["wallet_name"]) == c]
        by_wallet = [a for a in accts if has(a["wallet_name"])]
        by_name = [a for a in accts if has(a["name"])]
        pick = (exact or by_wallet or by_name or [None])[0]
        out["account_id"] = pick["id"] if pick else None
    key = normalize_merchant(merchant)
    if key:
        recent = rows(db.execute(
            "SELECT t.*, c.name category FROM transactions t LEFT JOIN categories c ON c.id=t.category_id"
            " WHERE t.type='expense' AND t.category_id IS NOT NULL AND t.description!=''"
            " ORDER BY t.date DESC, t.id DESC LIMIT 2000"))
        for t in recent:
            if normalize_merchant(t["description"]) == key:
                out["category_id"], out["last"] = t["category_id"], {"date": t["date"], "category": t["category"]}
                break
    amount = request.args.get("amount")
    if amount and key:
        try:
            cents = abs(to_cents(amount))
        except ValueError:
            cents = 0
        for t in rows(db.execute("SELECT * FROM transactions WHERE date=? AND amount_cents=?",
                                 (local_today().isoformat(), cents))):
            if normalize_merchant(t["description"]) == key:
                out["duplicate"] = t["id"]
    return jsonify(out)


@app.get("/api/transactions")
def get_transactions():
    db = get_db()
    args = request.args
    flt = {
        "type": args.get("type"),
        "category_ids": [c for c in args.get("category_id", "").split(",") if c],
        "account_ids": [c for c in args.get("account_id", "").split(",") if c],
        "tag": args.get("tag"),
        "q": args.get("q"),
    }
    month = args.get("month") or None
    items = list_transactions(db, flt, month=month, date_from=args.get("from"),
                              date_to=args.get("to"))
    inc = sum(i["amount_cents"] for i in items if i["type"] == "income")
    exp = sum(i["share_cents"] if i["share_cents"] is not None else i["amount_cents"]
              for i in items if i["type"] == "expense")
    return jsonify({"items": items, "income": inc, "expense": exp})


@app.get("/api/tabs/<int:tid>/data")
def tab_data(tid):
    db = get_db()
    tab = db.execute("SELECT * FROM tabs WHERE id=?", (tid,)).fetchone()
    if not tab:
        return {"error": "not found"}, 404
    flt = json.loads(tab["filter"] or "{}")
    month = valid_month(request.args.get("month"))
    data = summarize(db, month, flt)
    data["transactions"] = list_transactions(db, flt, month=month)
    data["tab"] = dict(tab, filter=flt)
    return jsonify(data)


@app.get("/api/year")
def year_report():
    db = get_db()
    y = request.args.get("year") or str(local_today().year)
    months = [f"{y}-{m:02d}" for m in range(1, 13)]
    out = {m: {"month": m, "income": 0, "expense": 0} for m in months}
    for r in db.execute(
            "SELECT substr(date,1,7) m, type, SUM(" + amt("") + ") s FROM transactions"
            " WHERE substr(date,1,4)=? AND type " + REAL + " GROUP BY m, type", (y,)):
        out[r["m"]][r["type"]] = r["s"]
    cats = rows(db.execute(
        "SELECT t.type, COALESCE(c.name,'Uncategorized') name, COALESCE(c.icon,'') icon,"
        " COALESCE(c.color,'#6b7280') color, SUM(" + amt() + ") total FROM transactions t"
        + ROLLUP_JOIN + " WHERE substr(t.date,1,4)=? AND t.type " + REAL +
        " GROUP BY t.type, c.id ORDER BY total DESC", (y,)))
    return jsonify({"year": y, "months": [dict(v, net=v["income"] - v["expense"]) for v in out.values()],
                    "categories": cats})


def category_spending(db, month, type_=None):
    """Each category with what was spent/earned in it this month (own) and with its subs (total)."""
    return rows(db.execute(
        "SELECT c.*,"
        " COALESCE((SELECT SUM(" + amt() + ") FROM transactions t WHERE t.category_id=c.id"
        "   AND substr(t.date,1,7)=?),0) own,"
        " COALESCE((SELECT SUM(" + amt() + ") FROM transactions t WHERE (t.category_id=c.id OR"
        "   t.category_id IN (SELECT id FROM categories s WHERE s.parent_id=c.id))"
        "   AND substr(t.date,1,7)=?),0) spent,"
        " (SELECT COUNT(*) FROM transactions t WHERE t.category_id=c.id) uses"
        " FROM categories c" + (" WHERE c.type=?" if type_ else "") +
        " ORDER BY COALESCE(c.parent_id, c.id), c.parent_id IS NOT NULL, c.sort, c.name",
        (month, month) + ((type_,) if type_ else ())))


ACCOUNT_KINDS = ("bank", "savings", "credit", "cash", "investment", "other")
# things you own (or owe) that aren't bank accounts; values are updated by hand
ASSET_KINDS = ("gold", "stocks", "retirement", "crypto", "property", "vehicle", "other")
DEBT_KINDS = ("loan", "mortgage", "debt")
# how holdings and accounts are grouped on the Net Worth page
WEALTH_GROUP = {
    "bank": "cash", "savings": "cash", "cash": "cash", "other": "other",
    "investment": "investments", "stocks": "investments", "retirement": "investments",
    "crypto": "investments", "gold": "gold", "property": "property", "vehicle": "property",
}


def holding_value(b):
    """Gold-style holdings are quantity x price; everything else is a plain value."""
    q, p = float(b.get("quantity") or 0), int(b.get("unit_price_cents") or 0)
    return int(round(q * p)) if q and p else int(b.get("value_cents") or 0)


def record_value(db, hid, value, day=None):
    """Save a dated value, then make the holding show its most recent value."""
    db.execute("INSERT OR REPLACE INTO holding_values VALUES (?,?,?)",
               (hid, day or local_today().isoformat(), value))
    latest = db.execute("SELECT date, value_cents FROM holding_values WHERE holding_id=?"
                        " ORDER BY date DESC LIMIT 1", (hid,)).fetchone()
    db.execute("UPDATE holdings SET value_cents=?, updated_at=? WHERE id=?",
               (latest["value_cents"], latest["date"], hid))


def balances_at(db, day):
    """Every account's balance at the end of `day` (ISO date)."""
    return {r["id"]: r for r in rows(db.execute(
        "SELECT a.id, a.kind, a.name, a.opening_cents"
        " + COALESCE((SELECT SUM(CASE WHEN t.type IN ('income','settle') THEN t.amount_cents"
        "   ELSE -t.amount_cents END) FROM transactions t WHERE t.account_id=a.id AND t.date<=?),0)"
        " + COALESCE((SELECT SUM(amount_cents) FROM transactions t WHERE t.type='transfer'"
        "   AND t.to_account_id=a.id AND t.date<=?),0) balance FROM accounts a", (day, day)))}


def holdings_at(db, day):
    """Each holding's last recorded value on or before `day`."""
    return {r["id"]: r for r in rows(db.execute(
        "SELECT h.id, h.kind, h.name, COALESCE((SELECT value_cents FROM holding_values v"
        "  WHERE v.holding_id=h.id AND v.date<=? ORDER BY v.date DESC LIMIT 1),0) value"
        " FROM holdings h", (day,)))}


def wealth_at(db, day):
    groups = {"cash": 0, "investments": 0, "gold": 0, "property": 0, "other": 0}
    debts = {"cards": 0, "loans": 0}
    for a in balances_at(db, day).values():
        if a["kind"] == "credit":
            if a["balance"] < 0:
                debts["cards"] += -a["balance"]
            else:
                groups["cash"] += a["balance"]
        else:
            groups[WEALTH_GROUP.get(a["kind"], "other")] += a["balance"]
    for h in holdings_at(db, day).values():
        if h["kind"] in DEBT_KINDS:
            debts["loans"] += h["value"]
        else:
            groups[WEALTH_GROUP.get(h["kind"], "other")] += h["value"]
    assets, owed = sum(groups.values()), sum(debts.values())
    return {"groups": groups, "debts": debts, "assets": assets, "liabilities": owed,
            "net": assets - owed}


def month_end(m):
    end = f"{m}-{days_in_month(m):02d}"
    return min(end, local_today().isoformat())


def wealth_summary(db, month):
    now = wealth_at(db, month_end(month))
    prev = wealth_at(db, month_end(shift_month(month, -1)))
    history = [dict(month=m, **{k: v for k, v in wealth_at(db, month_end(m)).items()
                                if k in ("assets", "liabilities", "net")})
               for m in months_back(month, 12)]
    return {**now, "previous_net": prev["net"], "history": history}


@app.get("/api/wealth")
def wealth():
    db = get_db()
    month = valid_month(request.args.get("month"))
    data = wealth_summary(db, month)
    data["accounts"] = account_stats(db, month)
    data["holdings"] = rows(db.execute(
        "SELECT h.*, (SELECT MIN(date) FROM holding_values v WHERE v.holding_id=h.id) since"
        " FROM holdings h ORDER BY h.kind IN ('loan','mortgage','debt'), h.sort, h.id"))
    return jsonify(data)


@app.post("/api/holdings/<int:hid>/value")
def update_holding_value(hid):
    """Quick update: a new total value, or a new price per unit (gold)."""
    db = get_db()
    h = db.execute("SELECT * FROM holdings WHERE id=?", (hid,)).fetchone()
    if not h:
        return {"error": "not found"}, 404
    b = body()
    h = dict(h)
    if b.get("quantity") not in (None, ""):
        h["quantity"] = abs(float(b["quantity"]))
    if b.get("unit_price") not in (None, ""):      # new price per gram/ounce/share
        h["unit_price_cents"] = abs(to_cents(b["unit_price"]))
    elif b.get("value") not in (None, ""):         # new total value
        h["value_cents"] = abs(to_cents(b["value"]))
        h["unit_price_cents"] = round(h["value_cents"] / h["quantity"]) if h["quantity"] else 0
    else:
        return {"error": "enter a value or a price"}, 400
    h["value_cents"] = holding_value(h)
    day = b.get("date") or local_today().isoformat()
    datetime.strptime(day, "%Y-%m-%d")
    db.execute("UPDATE holdings SET quantity=?, unit_price_cents=? WHERE id=?",
                (h["quantity"], h["unit_price_cents"], hid))
    record_value(db, hid, h["value_cents"], day)
    db.commit()
    return {"ok": True, "value_cents": h["value_cents"]}


def account_stats(db, month):
    """Each account with its all-time balance and this month's money in/out."""
    return rows(db.execute(
        "SELECT a.*, a.opening_cents + COALESCE((SELECT SUM(CASE WHEN t.type IN ('income','settle')"
        "   THEN t.amount_cents ELSE -t.amount_cents END) FROM transactions t WHERE t.account_id=a.id),0)"
        " + COALESCE((SELECT SUM(amount_cents) FROM transactions t WHERE t.type='transfer'"
        "   AND t.to_account_id=a.id),0) balance,"
        " COALESCE((SELECT SUM(amount_cents) FROM transactions t WHERE t.account_id=a.id"
        "   AND t.type='income' AND substr(t.date,1,7)=?),0) month_in,"
        " COALESCE((SELECT SUM(amount_cents) FROM transactions t WHERE t.account_id=a.id"
        "   AND t.type='expense' AND substr(t.date,1,7)=?),0) month_out,"
        " (SELECT COUNT(*) FROM transactions t WHERE t.account_id=a.id OR t.to_account_id=a.id) uses"
        " FROM accounts a ORDER BY a.sort, a.id", (month, month)))


@app.get("/api/account-stats")
def get_account_stats():
    return jsonify(account_stats(get_db(), valid_month(request.args.get("month"))))


@app.get("/api/budgets")
def budgets():
    return jsonify(category_spending(get_db(), valid_month(request.args.get("month")), "expense"))


@app.get("/api/category-stats")
def category_stats():
    return jsonify(category_spending(get_db(), valid_month(request.args.get("month"))))


# ---------------------------------------------------------------- write APIs

def body():
    return request.get_json(force=True, silent=True) or {}


def friend_ids(db):
    return {r[0] for r in db.execute("SELECT id FROM friends")}


def split_values(db, b, t, amt):
    """Work out (account_id, share_cents, [(friend_id, cents)]) for a transaction.
    Expense split: friends' parts are what they owe you; your share is the rest.
    Paid by a friend: no money leaves your accounts; you owe them your share.
    Settle-up: money moves between you and a friend (in = they paid you)."""
    known = friend_ids(db)
    acc = b.get("account_id") or None
    if t == "settle":
        fid = int(b.get("friend_id") or 0)
        if fid not in known:
            raise ValueError("pick who you settled up with")
        signed = amt if b.get("direction", "in") == "in" else -amt
        return acc, None, [(fid, -signed)], signed
    if t != "expense":
        return acc, None, [], amt
    paid_by = int(b.get("paid_by") or 0)
    share = b.get("share")
    if paid_by:
        if paid_by not in known:
            raise ValueError("pick who paid")
        mine = amt if share in (None, "") else abs(to_cents(share))
        if mine > amt:
            raise ValueError("your share can't be more than the total")
        return None, mine, [(paid_by, -mine)], amt
    parts = []
    for x in b.get("splits") or []:
        fid, c = int(x.get("friend_id") or 0), abs(to_cents(x.get("amount")))
        if fid not in known:
            raise ValueError("unknown friend in the split")
        if c:
            parts.append((fid, c))
    if len({f for f, _ in parts}) != len(parts):
        raise ValueError("each friend can only be in a split once")
    if not parts:
        return acc, None, [], amt
    theirs = sum(c for _, c in parts)
    mine = amt - theirs if share in (None, "") else abs(to_cents(share))
    if mine < 0 or mine + theirs != amt:
        raise ValueError("your share and your friends' shares must add up to the total")
    return acc, mine, parts, amt


def tx_values(b, db=None):
    t = b.get("type", "expense")
    if t not in ("expense", "income", "transfer", "settle"):
        raise ValueError("type must be expense, income, transfer or settle")
    to_acc = None
    if t == "transfer":
        to_acc = b.get("to_account_id") or None
        if not b.get("account_id") or not to_acc:
            raise ValueError("pick both accounts for a transfer")
        if str(to_acc) == str(b.get("account_id")):
            raise ValueError("pick two different accounts")
        b["category_id"] = None
    amt = abs(to_cents(b.get("amount")))
    if amt == 0:
        raise ValueError("amount is required")
    d = b.get("date") or local_today().isoformat()
    datetime.strptime(d, "%Y-%m-%d")
    tags = ",".join(x.strip() for x in str(b.get("tags", "")).split(",") if x.strip())
    acc, share, parts, stored = split_values(db or get_db(), b, t, amt)
    cat = None if t == "settle" else b.get("category_id") or None
    return (d, t, stored, cat, acc, (b.get("description") or "").strip(), tags, to_acc, share), parts


def save_splits(db, tid, parts):
    db.execute("DELETE FROM tx_splits WHERE tx_id=?", (tid,))
    db.executemany("INSERT INTO tx_splits(tx_id,friend_id,amount_cents) VALUES (?,?,?)",
                   [(tid, f, c) for f, c in parts])


@app.post("/api/transactions")
def add_tx():
    db = get_db()
    try:
        v, parts = tx_values(body(), db)
    except (ValueError, TypeError) as e:
        return {"error": str(e)}, 400
    cur = db.execute(
        "INSERT INTO transactions(date,type,amount_cents,category_id,account_id,description,tags,"
        "to_account_id,share_cents) VALUES (?,?,?,?,?,?,?,?,?)", v)
    save_splits(db, cur.lastrowid, parts)
    queued = sw_mark(db, cur.lastrowid)
    db.commit()
    return {"id": cur.lastrowid, "splitwise": sw_push_now(db, cur.lastrowid) if queued else None}, 201


@app.put("/api/transactions/<int:tid>")
def edit_tx(tid):
    db = get_db()
    try:
        v, parts = tx_values(body(), db)
    except (ValueError, TypeError) as e:
        return {"error": str(e)}, 400
    db.execute(
        "UPDATE transactions SET date=?,type=?,amount_cents=?,category_id=?,account_id=?,"
        "description=?,tags=?,to_account_id=?,share_cents=? WHERE id=?", v + (tid,))
    save_splits(db, tid, parts)
    queued = sw_mark(db, tid)
    db.commit()
    return {"ok": True, "splitwise": sw_push_now(db, tid) if queued else None}


@app.delete("/api/transactions/<int:tid>")
def del_tx(tid):
    db = get_db()
    r = db.execute("SELECT splitwise_id FROM transactions WHERE id=?", (tid,)).fetchone()
    queued = bool(r and r[0] and sw_push_on(db))
    if queued:
        db.execute("INSERT OR IGNORE INTO sw_deleted VALUES (?)", (r[0],))
    db.execute("DELETE FROM transactions WHERE id=?", (tid,))
    db.commit()
    return {"ok": True, "splitwise": sw_push_now(db, None) if queued else None}


# ---------------------------------------------------------------- friends (split bills)

def friend_rows(db, include_archived=True):
    return rows(db.execute(
        "SELECT f.*, f.opening_cents + COALESCE((SELECT SUM(amount_cents) FROM tx_splits s"
        "  WHERE s.friend_id=f.id),0) balance,"
        " (SELECT MAX(t.date) FROM tx_splits s JOIN transactions t ON t.id=s.tx_id"
        "  WHERE s.friend_id=f.id) last_date,"
        " (SELECT COUNT(*) FROM tx_splits s WHERE s.friend_id=f.id) uses"
        " FROM friends f" + ("" if include_archived else " WHERE f.archived=0") +
        " ORDER BY f.archived, ABS(balance) DESC, f.name"))


def friends_summary(db):
    fs = friend_rows(db)
    return {"owed_to_me": sum(f["balance"] for f in fs if f["balance"] > 0),
            "i_owe": -sum(f["balance"] for f in fs if f["balance"] < 0),
            "people": [f for f in fs if f["balance"]][:5]}


@app.get("/api/friends")
def list_friends():
    db = get_db()
    return jsonify({"friends": friend_rows(db), **friends_summary(db)})


@app.post("/api/friends")
def add_friend():
    b = body()
    name = (b.get("name") or "").strip()
    if not name:
        return {"error": "name is required"}, 400
    db = get_db()
    cur = db.execute("INSERT INTO friends(name,color) VALUES (?,?)", (name, b.get("color") or "#22c55e"))
    db.commit()
    return {"id": cur.lastrowid}, 201


@app.put("/api/friends/<int:fid>")
def edit_friend(fid):
    b, db = body(), get_db()
    data = {}
    if "name" in b:
        if not str(b["name"]).strip():
            return {"error": "name is required"}, 400
        data["name"] = str(b["name"]).strip()
    if "color" in b:
        data["color"] = b["color"]
    if "archived" in b:
        data["archived"] = 1 if b["archived"] in (True, 1, "1") else 0
    if data:
        db.execute(f"UPDATE friends SET {','.join(k + '=?' for k in data)} WHERE id=?",
                   list(data.values()) + [fid])
        db.commit()
    return {"ok": True}


@app.delete("/api/friends/<int:fid>")
def delete_friend(fid):
    """Removes the friend and what they owe; your own spending and settle-ups stay as they are."""
    db = get_db()
    db.execute("DELETE FROM tx_splits WHERE friend_id=?", (fid,))
    db.execute("DELETE FROM friends WHERE id=?", (fid,))
    db.commit()
    return {"ok": True}


@app.get("/api/friends/<int:fid>")
def friend_detail(fid):
    db = get_db()
    f = next((x for x in friend_rows(db) if x["id"] == fid), None)
    if not f:
        return {"error": "not found"}, 404
    ids = [r[0] for r in db.execute("SELECT tx_id FROM tx_splits WHERE friend_id=?", (fid,))]
    items = []
    if ids:
        items = list_transactions(db, {}, limit=10_000_000)
        items = [dict(t, their=next(x["amount_cents"] for x in t["splits"] if x["friend_id"] == fid))
                 for t in items if t["id"] in set(ids)]
    return jsonify({"friend": f, "items": items})


@app.post("/api/friends/<int:fid>/settle")
def settle_friend(fid):
    """Record a payment between you and a friend. direction 'in' = they paid you."""
    b = dict(body(), type="settle", friend_id=fid)
    if not b.get("description"):
        name = (get_db().execute("SELECT name FROM friends WHERE id=?", (fid,)).fetchone() or ["friend"])[0]
        b["description"] = f"{name} paid you" if b.get("direction", "in") == "in" else f"You paid {name}"
    db = get_db()
    try:
        v, parts = tx_values(b, db)
    except (ValueError, TypeError) as e:
        return {"error": str(e)}, 400
    cur = db.execute(
        "INSERT INTO transactions(date,type,amount_cents,category_id,account_id,description,tags,"
        "to_account_id,share_cents) VALUES (?,?,?,?,?,?,?,?,?)", v)
    save_splits(db, cur.lastrowid, parts)
    queued = sw_mark(db, cur.lastrowid)
    db.commit()
    return {"id": cur.lastrowid, "splitwise": sw_push_now(db, cur.lastrowid) if queued else None}, 201


# Generic CRUD for the simple tables
TABLES = {
    "categories": {
        "fields": ["name", "type", "icon", "color", "budget_cents", "sort", "parent_id"],
        "money": ["budget"],
    },
    "accounts": {"fields": ["name", "kind", "color", "opening_cents", "limit_cents", "sort", "due_day",
                              "wallet_name"],
                 "money": ["opening", "limit"]},
    "goals": {"fields": ["name", "icon", "target_cents", "saved_cents", "deadline"],
              "money": ["target", "saved"]},
    "tabs": {"fields": ["name", "icon", "filter", "budget_cents", "sort"], "money": ["budget"]},
    "holdings": {"fields": ["name", "kind", "quantity", "unit", "unit_price_cents", "value_cents",
                             "cost_cents", "note", "sort"],
                  "money": ["unit_price", "value", "cost"]},
    "recurring": {
        "fields": ["type", "amount_cents", "category_id", "account_id", "description", "day",
                   "start_month", "active", "freq", "every_days", "next_date"],
        "money": ["amount"],
    },
}


def clean(table, b):
    spec = TABLES[table]
    for m in spec["money"]:
        if m in b:
            b[f"{m}_cents"] = abs(to_cents(b.pop(m)))
    if table == "tabs" and "filter" in b and not isinstance(b["filter"], str):
        b["filter"] = json.dumps(b["filter"])
    if table == "holdings":
        if "kind" in b and b["kind"] not in ASSET_KINDS + DEBT_KINDS:
            raise ValueError("unknown asset type")
        if "quantity" in b:
            b["quantity"] = abs(float(b["quantity"] or 0))
    if table == "accounts" and "kind" in b and b["kind"] not in ACCOUNT_KINDS:
        raise ValueError("unknown account type")
    if table == "accounts" and "due_day" in b:
        b["due_day"] = int(b["due_day"] or 0)
        if not 0 <= b["due_day"] <= 31:
            raise ValueError("due day must be 1 to 31")
    if table == "categories" and "parent_id" in b:
        b["parent_id"] = int(b["parent_id"]) if b["parent_id"] not in (None, "", 0, "0") else None
    if table == "recurring":
        if b.get("freq") not in (None, "monthly", "days"):
            raise ValueError("freq must be monthly or days")
        if b.get("freq") == "days":
            b["every_days"] = int(b.get("every_days") or 0)
            if not 1 <= b["every_days"] <= 366:
                raise ValueError("repeat every 1 to 366 days")
            start = b.get("start_date") or local_today().isoformat()
            datetime.strptime(start, "%Y-%m-%d")
            b["next_date"] = start
            b["start_month"] = start[:7]
        if "day" in b:
            b["day"] = max(1, min(31, int(b["day"] or 1)))
        if b.get("start_month"):
            b["start_month"] = valid_month(b["start_month"])
    data = {k: b[k] for k in spec["fields"] if k in b}
    if "name" in spec["fields"] and "name" in data and not str(data["name"]).strip():
        raise ValueError("name is required")
    return data


def check_parent(db, data, rid=None):
    """Sub-categories are one level deep and share their main category's type."""
    pid = data.get("parent_id")
    if not pid:
        return None
    if pid == rid:
        return "a category can't be its own parent"
    p = db.execute("SELECT * FROM categories WHERE id=?", (pid,)).fetchone()
    if not p:
        return "main category not found"
    if p["parent_id"]:
        return "sub-categories can't have their own sub-categories"
    if rid and db.execute("SELECT 1 FROM categories WHERE parent_id=?", (rid,)).fetchone():
        return "this category has sub-categories, so it can't become one"
    data["type"] = p["type"]
    return None


@app.post("/api/<table>")
def create_row(table):
    if table not in TABLES:
        return {"error": "unknown"}, 404
    try:
        data = clean(table, body())
    except (ValueError, TypeError) as e:
        return {"error": str(e)}, 400
    if table == "recurring":
        data.setdefault("start_month", month_of())
        if not data.get("amount_cents"):
            return {"error": "amount is required"}, 400
        data.setdefault("freq", "monthly")
    if table == "goals" and not data.get("target_cents"):
        return {"error": "target is required"}, 400
    db = get_db()
    if table == "categories":
        err = check_parent(db, data)
        if err:
            return {"error": err}, 400
    if table == "holdings":
        data["value_cents"] = holding_value(data)
        data["updated_at"] = local_today().isoformat()
    cols = ",".join(data)
    cur = db.execute(f"INSERT INTO {table}({cols}) VALUES ({','.join('?' * len(data))})",
                     list(data.values()))
    if table == "holdings":
        record_value(db, cur.lastrowid, data["value_cents"])
    db.commit()
    return {"id": cur.lastrowid}, 201


@app.get("/api/<table>")
def list_rows(table):
    if table not in TABLES:
        return {"error": "unknown"}, 404
    db = get_db()
    if table == "recurring":
        out = rows(db.execute(
            "SELECT r.*, c.name category, c.icon icon, a.name account FROM recurring r"
            " LEFT JOIN categories c ON c.id=r.category_id LEFT JOIN accounts a ON a.id=r.account_id"
            " ORDER BY r.type, r.freq, r.day, r.next_date"))
        today = local_today()
        for r in out:
            nxt = next_dates(r, today, today + timedelta(days=400))
            r["next_due"] = nxt[0] if nxt else None
        return jsonify(out)
    return jsonify(rows(db.execute(f"SELECT * FROM {table} ORDER BY id")))


@app.put("/api/<table>/<int:rid>")
def update_row(table, rid):
    if table not in TABLES:
        return {"error": "unknown"}, 404
    try:
        data = clean(table, body())
    except (ValueError, TypeError) as e:
        return {"error": str(e)}, 400
    if not data:
        return {"ok": True}
    db = get_db()
    if table == "categories":
        err = check_parent(db, data, rid)
        if err:
            return {"error": err}, 400
        if data.get("type"):  # sub-categories follow their main category's type
            db.execute("UPDATE categories SET type=? WHERE parent_id=?", (data["type"], rid))
    if table == "holdings":
        cur_row = db.execute("SELECT * FROM holdings WHERE id=?", (rid,)).fetchone()
        if not cur_row:
            return {"error": "not found"}, 404
        merged = {**dict(cur_row), **data}
        new_value = holding_value(merged)
        data.pop("value_cents", None)
    if data:
        db.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in data)} WHERE id=?",
                   list(data.values()) + [rid])
    if table == "holdings" and new_value != cur_row["value_cents"]:
        record_value(db, rid, new_value)
    db.commit()
    return {"ok": True}


@app.delete("/api/<table>/<int:rid>")
def delete_row(table, rid):
    if table not in TABLES:
        return {"error": "unknown"}, 404
    db = get_db()
    if table == "holdings":
        db.execute("DELETE FROM holding_values WHERE holding_id=?", (rid,))
    if table == "categories":  # its sub-categories become main categories
        db.execute("UPDATE categories SET parent_id=NULL WHERE parent_id=?", (rid,))
    db.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
    db.commit()
    return {"ok": True}


@app.put("/api/settings")
def save_settings():
    db = get_db()
    for k, v in body().items():
        if k in ("splitwise_connected", "splitwise_key_hint", "login_on"):
            continue
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, str(v).strip() if k == SW_KEY else str(v)))
        if k in (SW_KEY, "splitwise_since"):  # new key or start date: next sync starts over
            db.execute("DELETE FROM settings WHERE key IN ('splitwise_cursor','splitwise_last_sync')")
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- Splitwise sync
#
# Uses your personal Splitwise API key (Splitwise > Your account > Your apps > Register).
# Expenses come in with what you paid as the amount and your share as what you spent; the
# rest becomes what each friend owes you (or what you owe them). Payments become settle-ups.

SW_URL = os.environ.get("SPLITWISE_URL", "https://secure.splitwise.com/api/v3.0").rstrip("/")
SW_KEY = "splitwise_key"
SW_AUTO_MINUTES = 15
_sw_lock = threading.Lock()

# Splitwise category name -> Easy Finance category name
SW_CATEGORIES = {
    "dining out": "Dining Out", "liquor": "Dining Out", "groceries": "Groceries",
    "gas/fuel": "Gas", "parking": "Car", "car": "Car", "taxi": "Transit", "bus/train": "Transit",
    "rent": "Housing", "mortgage": "Housing", "household supplies": "Shopping",
    "electricity": "Utilities", "heat/gas": "Utilities", "water": "Utilities", "trash": "Utilities",
    "tv/phone/internet": "Phone & Internet", "movies": "Entertainment", "games": "Entertainment",
    "music": "Entertainment", "sports": "Entertainment", "clothing": "Shopping",
    "electronics": "Shopping", "gifts": "Shopping", "medical expenses": "Health",
    "hotel": "Travel", "plane": "Travel", "general": "Other",
}


class SplitwiseError(Exception):
    pass


def sw_get(key, path, params=None):
    return sw_call(key, path, params)


def sw_call(key, path, params=None, data=None, ok404=False):
    """GET (or POST when data is given) to Splitwise; returns the JSON answer."""
    url = SW_URL + path + ("?" + urllib.parse.urlencode(params) if params else "")
    headers = {"Authorization": f"Bearer {key}", "User-Agent": "EasyFinance/1.0"}
    payload = None
    if data is not None:
        payload = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 404 and ok404:
            return {"not_found": True}
        if e.code in (400, 422) and data is not None:
            try:
                msg = sw_errors(json.loads(e.read().decode("utf-8")))
            except ValueError:
                msg = ""
            raise SplitwiseError(f"Splitwise didn't accept it: {msg or 'error ' + str(e.code)}") from e
        if e.code in (401, 403):
            raise SplitwiseError("Splitwise didn't accept the API key. Check it and try again.") from e
        raise SplitwiseError(f"Splitwise answered with error {e.code}. Try again later.") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SplitwiseError("Couldn't reach Splitwise. Check the server's internet connection.") from e
    except ValueError as e:
        raise SplitwiseError("Splitwise sent something unexpected.") from e


def cents(v):
    try:
        return int(round(float(v or 0) * 100))
    except (TypeError, ValueError):
        return 0


def sw_name(u):
    return " ".join(x for x in ((u or {}).get("first_name"), (u or {}).get("last_name")) if x).strip() or "Friend"


def sw_friend(db, sid, name, cache):
    sid = str(sid)
    if sid in cache:
        return cache[sid]
    r = db.execute("SELECT id FROM friends WHERE splitwise_id=?", (sid,)).fetchone()
    if r:
        fid = r[0]
    else:
        same = db.execute("SELECT id FROM friends WHERE splitwise_id IS NULL AND LOWER(name)=LOWER(?)",
                          (name,)).fetchone()
        if same:  # someone you already added by hand
            fid = same[0]
            db.execute("UPDATE friends SET splitwise_id=? WHERE id=?", (sid, fid))
        else:
            fid = db.execute("INSERT INTO friends(name,splitwise_id) VALUES (?,?)", (name, sid)).lastrowid
    cache[sid] = fid
    return fid


def sw_local_date(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(LOCAL_TZ).date().isoformat()
    except ValueError:
        return local_today().isoformat()


def sw_category(db, e):
    name = ((e.get("category") or {}).get("name") or "").strip().lower()
    target = SW_CATEGORIES.get(name, name)
    for n in (target, "Other"):
        r = db.execute("SELECT id FROM categories WHERE type='expense' AND LOWER(name)=LOWER(?)"
                       " ORDER BY parent_id IS NULL DESC LIMIT 1", (n,)).fetchone()
        if r:
            return r[0]
    return None


def sw_apply(db, e, me, cfg, cache, counts):
    sid = str(e["id"])
    if db.execute("SELECT 1 FROM sw_deleted WHERE splitwise_id=?", (sid,)).fetchone():
        return None  # deleted here; the delete is on its way to Splitwise
    old = db.execute("SELECT id, sw_dirty, category_id, account_id, tags FROM transactions"
                     " WHERE splitwise_id=?", (sid,)).fetchone()
    if old and old["sw_dirty"]:
        return None  # edited here and not sent yet: the local version wins

    def drop():
        if old:
            db.execute("DELETE FROM transactions WHERE id=?", (old[0],))
            counts["removed"] += 1

    if e.get("deleted_at"):
        return drop()
    users = e.get("users") or []
    mine = next((u for u in users if str(u.get("user_id") or (u.get("user") or {}).get("id")) == me), None)
    if not mine:
        return drop()
    paid, owed = cents(mine.get("paid_share")), cents(mine.get("owed_share"))
    day = sw_local_date(e.get("date"))
    if not old and day < cfg["since"]:
        return None
    names = {str(u.get("user_id") or (u.get("user") or {}).get("id")): sw_name(u.get("user")) for u in users}
    parts = {}
    for r in e.get("repayments") or []:
        frm, to, a = str(r.get("from")), str(r.get("to")), cents(r.get("amount"))
        if to == me and frm != me:
            fid = sw_friend(db, frm, names.get(frm, "Friend"), cache)
            parts[fid] = parts.get(fid, 0) + a
        elif frm == me and to != me:
            fid = sw_friend(db, to, names.get(to, "Friend"), cache)
            parts[fid] = parts.get(fid, 0) - a
    desc = (e.get("description") or "Splitwise").strip()
    cur = (e.get("currency_code") or "").upper()
    if cur and cur != cfg["currency"]:
        desc += f" ({cur})"
    if e.get("payment"):
        typ, amount, share, cat = "settle", owed - paid, None, None
        acc = cfg["account"]
        if not amount:
            return drop()
    else:
        if not paid and not owed:
            return drop()
        typ, cat = "expense", sw_category(db, e)
        if paid:
            amount, share, acc = paid, owed, cfg["account"]
        else:  # someone else paid: nothing left your accounts
            amount, share, acc = cents(e.get("cost")) or owed, owed, None
    cost = cents(e.get("cost"))
    # Easy Finance knows every share (so edits here can change amounts in Splitwise) when it's
    # just you and one friend, or you paid the whole bill and everyone else is in the split.
    full = 1 if (len(users) == 2 and paid in (0, cost)) or (paid == cost and len(parts) == len(users) - 1) else 0
    tags = "splitwise"
    if old:  # keep what you chose here: category, account and tags
        cat = old["category_id"] if old["category_id"] and typ == "expense" else cat
        if acc and old["account_id"]:
            acc = old["account_id"]
        tags = old["tags"] or tags
    vals = (day, typ, amount, cat, acc, desc, tags, share, full)
    if old:
        tid = old["id"]
        db.execute("UPDATE transactions SET date=?,type=?,amount_cents=?,category_id=?,account_id=?,"
                   "description=?,tags=?,share_cents=?,sw_full=? WHERE id=?", vals + (tid,))
        counts["updated"] += 1
    else:
        tid = db.execute("INSERT INTO transactions(date,type,amount_cents,category_id,account_id,"
                         "description,tags,share_cents,sw_full,splitwise_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         vals + (sid,)).lastrowid
        counts["added"] += 1
    save_splits(db, tid, [(f, c) for f, c in parts.items() if c])
    return None


def splitwise_sync(db):
    """Bring Splitwise expenses and payments up to date. Returns counts; raises SplitwiseError."""
    key = (db.execute("SELECT value FROM settings WHERE key=?", (SW_KEY,)).fetchone() or [""])[0]
    if not key:
        raise SplitwiseError("Add your Splitwise API key first.")
    me_user = (sw_get(key, "/get_current_user") or {}).get("user") or {}
    me = str(me_user.get("id") or "")
    if not me:
        raise SplitwiseError("Splitwise didn't say who you are.")
    db.execute("INSERT OR REPLACE INTO settings VALUES ('splitwise_user_id', ?)", (me,))
    db.commit()
    pushed = sw_push_pending(db, key, me, me_user.get("default_currency"))
    acc = setting(db, "splitwise_account_id")
    cfg = {"since": setting(db, "splitwise_since") or f"{local_today().year}-01-01",
           "currency": (setting(db, "splitwise_currency") or me_user.get("default_currency") or "CAD").upper(),
           "account": int(acc) if acc and db.execute("SELECT 1 FROM accounts WHERE id=?", (acc,)).fetchone()
           else None}
    cursor = setting(db, "splitwise_cursor")
    friends = (sw_get(key, "/get_friends") or {}).get("friends") or []
    pages, offset, newest = [], 0, cursor
    while True:
        params = {"limit": 100, "offset": offset}
        if cursor:
            params["updated_after"] = cursor
        else:
            params["dated_after"] = cfg["since"]
        batch = (sw_get(key, "/get_expenses", params) or {}).get("expenses") or []
        pages += batch
        for e in batch:
            u = e.get("updated_at") or ""
            if u > (newest or ""):
                newest = u
        if len(batch) < 100 or offset > 50_000:
            break
        offset += 100
    counts = {"added": 0, "updated": 0, "removed": 0, "friends": 0, "sent": pushed["sent"]}
    cache = {}
    db.execute("BEGIN IMMEDIATE")
    try:
        for f in friends:
            sw_friend(db, f["id"], sw_name(f), cache)
        for e in sorted(pages, key=lambda x: x.get("updated_at") or ""):
            sw_apply(db, e, me, cfg, cache, counts)
        # make each Splitwise friend's balance match Splitwise (older history, other currencies)
        for f in friends:
            fid = cache[str(f["id"])]
            target = sum(cents(b.get("amount")) for b in f.get("balance") or []
                         if (b.get("currency_code") or cfg["currency"]).upper() == cfg["currency"])
            synced = db.execute("SELECT COALESCE(SUM(s.amount_cents),0) FROM tx_splits s JOIN transactions t"
                                " ON t.id=s.tx_id WHERE s.friend_id=? AND t.splitwise_id IS NOT NULL",
                                (fid,)).fetchone()[0]
            # balances in other currencies can't be added to this one: keep them to show next to the friend
            other = {}
            for b in f.get("balance") or []:
                c, a = (b.get("currency_code") or "").upper(), cents(b.get("amount"))
                if c and c != cfg["currency"] and a:
                    other[c] = other.get(c, 0) + a
            db.execute("UPDATE friends SET opening_cents=?, sw_other=? WHERE id=?",
                       (target - synced, json.dumps(other) if other else "", fid))
        counts["friends"] = len(friends)
        now = datetime.now(LOCAL_TZ).isoformat(timespec="seconds")
        for k, v in (("splitwise_cursor", newest or ""), ("splitwise_last_sync", now),
                     ("splitwise_last_error", pushed["error"] and "Couldn't send a bill to Splitwise: " + pushed["error"]),
                     ("splitwise_account_currency", (me_user.get("default_currency") or "").upper()), ("splitwise_user", sw_name(me_user)),
                     ("splitwise_last_result", json.dumps(counts))):
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, v))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return counts


# ---- sending bills made here to Splitwise

def sw_errors(res):
    """Splitwise reports problems as {"errors": {...}} even on success codes; flatten to text."""
    err = (res or {}).get("errors") or {}
    if isinstance(err, dict):
        out = []
        for v in err.values():
            out += v if isinstance(v, list) else [v]
        return "; ".join(str(x) for x in out if x)
    if isinstance(err, list):
        return "; ".join(str(x) for x in err if x)
    return str(err)


def sw_push_on(db):
    return bool(setting(db, SW_KEY)) and setting(db, "splitwise_push") != "0"


def sw_mark(db, tid):
    """After a save: mark the bill to be sent if it involves a Splitwise friend (or came from there)."""
    if not sw_push_on(db):
        return False
    t = db.execute("SELECT type, splitwise_id FROM transactions WHERE id=?", (tid,)).fetchone()
    linked = db.execute("SELECT 1 FROM tx_splits s JOIN friends f ON f.id=s.friend_id"
                        " WHERE s.tx_id=? AND f.splitwise_id IS NOT NULL LIMIT 1", (tid,)).fetchone()
    if not t or not (t["splitwise_id"] or (linked and t["type"] in ("expense", "settle"))):
        return False
    db.execute("UPDATE transactions SET sw_dirty=1 WHERE id=?", (tid,))
    return True


def money_str(c):
    return f"{c / 100:.2f}"


def sw_plan(db, t, me, currency):
    """Splitwise fields for a bill made here, or None if it has no Splitwise friend in it."""
    linked = [(int(r["splitwise_id"]), r["amount_cents"]) for r in db.execute(
        "SELECT f.splitwise_id, s.amount_cents FROM tx_splits s JOIN friends f ON f.id=s.friend_id"
        " WHERE s.tx_id=? AND f.splitwise_id IS NOT NULL AND s.amount_cents<>0", (t["id"],))]
    if not linked:
        return None
    me = int(me)
    if t["type"] == "settle":
        sid, c = linked[0]
        cost = abs(c)
        users = [(sid, cost, 0), (me, 0, cost)] if c < 0 else [(me, cost, 0), (sid, 0, cost)]
    elif t["type"] == "expense":
        cost = t["amount_cents"]
        payers = [x for x in linked if x[1] < 0]
        if payers:  # a friend paid; you owe them your share
            sid, c = payers[0]
            mine = -c
            users = [(sid, cost, cost - mine), (me, 0, mine)]
        else:  # you paid; friends owe you their part (friends not on Splitwise count as yours there)
            theirs = sum(c for _, c in linked)
            users = [(me, cost, cost - theirs)] + [(sid, 0, c) for sid, c in linked]
    else:
        return None
    if cost <= 0:
        return None
    y, m, d = (int(x) for x in t["date"].split("-"))
    cat = db.execute("SELECT name FROM categories WHERE id=?", (t["category_id"],)).fetchone() if t["category_id"] else None
    desc = (t["description"] or (cat[0] if cat else "") or ("Payment" if t["type"] == "settle" else "Expense")).strip()
    plan = {"cost": money_str(cost), "description": desc[:200], "currency_code": currency,
            "date": datetime(y, m, d, 12, tzinfo=LOCAL_TZ).isoformat(), "group_id": 0,
            "payment": t["type"] == "settle"}
    for i, (uid, paid, owed) in enumerate(users):
        plan[f"users__{i}__user_id"] = uid
        plan[f"users__{i}__paid_share"] = money_str(paid)
        plan[f"users__{i}__owed_share"] = money_str(owed)
    return plan


def sw_push_one(db, key, me, currency, tid):
    t = db.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
    if not t:
        return
    plan = sw_plan(db, t, me, currency)
    sid = t["splitwise_id"]
    if sid and not t["sw_full"]:
        # a bigger Splitwise bill: only the wording and date change from here; amounts come back on sync
        plan = {"description": (t["description"] or "Expense")[:200],
                "date": datetime(*(int(x) for x in t["date"].split("-")), 12, tzinfo=LOCAL_TZ).isoformat()}
    if plan is None:
        if sid:  # no Splitwise friend left in it: take it off Splitwise
            sw_call(key, f"/delete_expense/{sid}", data={}, ok404=True)
            db.execute("UPDATE transactions SET splitwise_id=NULL, sw_full=0, tags=TRIM(REPLACE(tags,'splitwise',''),',')"
                       " WHERE id=?", (tid,))
        db.execute("UPDATE transactions SET sw_dirty=0 WHERE id=?", (tid,))
        db.commit()
        return
    if sid:
        res = sw_call(key, f"/update_expense/{sid}", data=plan, ok404=True)
        if res.get("not_found"):  # gone from Splitwise: send it again as new
            sid = None
    if not sid:
        res = sw_call(key, "/create_expense", data=plan)
    msg = sw_errors(res)
    if msg:
        raise SplitwiseError(f"Splitwise didn't accept it: {msg}")
    exp = (res.get("expenses") or [{}])[0]
    if not sid:
        new = str(exp.get("id") or "")
        if not new:
            raise SplitwiseError("Splitwise didn't return the new bill.")
        db.execute("UPDATE transactions SET splitwise_id=?, sw_full=1 WHERE id=?", (new, tid))
    db.execute("UPDATE transactions SET sw_dirty=0 WHERE id=?", (tid,))
    db.commit()


def sw_push_pending(db, key=None, me=None, currency=None):
    """Send every waiting change. Call with _sw_lock held. Returns {"sent", "error"}."""
    out = {"sent": 0, "error": ""}
    key = key or setting(db, SW_KEY)
    if not key:
        return out
    dels = [r[0] for r in db.execute("SELECT splitwise_id FROM sw_deleted")]
    dirty = [r[0] for r in db.execute("SELECT id FROM transactions WHERE sw_dirty=1 ORDER BY id")]
    if not dels and not dirty:
        return out
    if not me:
        me = setting(db, "splitwise_user_id")
    if not me or not currency:
        u = (sw_get(key, "/get_current_user") or {}).get("user") or {}
        me = me or str(u.get("id") or "")
        currency = currency or u.get("default_currency")
        if me:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('splitwise_user_id', ?)", (me,))
            db.commit()
    currency = (setting(db, "splitwise_currency") or currency or "CAD").upper()
    for sid in dels:
        try:
            res = sw_call(key, f"/delete_expense/{sid}", data={}, ok404=True)
            msg = "" if res.get("not_found") else sw_errors(res)
            if msg:
                raise SplitwiseError(f"Splitwise didn't delete it: {msg}")
            db.execute("DELETE FROM sw_deleted WHERE splitwise_id=?", (sid,))
            db.commit()
            out["sent"] += 1
        except SplitwiseError as e:
            out["error"] = str(e)
    for tid in dirty:
        try:
            sw_push_one(db, key, me, currency, tid)
            out["sent"] += 1
        except SplitwiseError as e:
            db.rollback()
            out["error"] = str(e)
    return out


def sw_push_now(db, tid):
    """Send right after a save so the answer can say whether it reached Splitwise."""
    if not _sw_lock.acquire(timeout=25):
        return {"ok": False, "error": "Splitwise is busy syncing; it will be sent on the next sync."}
    try:
        try:
            r = sw_push_pending(db)
        except SplitwiseError as e:
            r = {"sent": 0, "error": str(e)}
    finally:
        _sw_lock.release()
    waiting = False
    if tid:
        row = db.execute("SELECT sw_dirty FROM transactions WHERE id=?", (tid,)).fetchone()
        waiting = bool(row and row[0])
    else:
        waiting = bool(db.execute("SELECT 1 FROM sw_deleted LIMIT 1").fetchone())
    if waiting:
        return {"ok": False, "error": (r["error"] or "Not sent yet") + " It will try again on the next sync."}
    return {"ok": True}


def run_sync_logged(db):
    try:
        return splitwise_sync(db), None
    except SplitwiseError as e:
        db.execute("INSERT OR REPLACE INTO settings VALUES ('splitwise_last_error', ?)", (str(e),))
        db.execute("INSERT OR REPLACE INTO settings VALUES ('splitwise_last_sync', ?)",
                   (datetime.now(LOCAL_TZ).isoformat(timespec="seconds"),))
        db.commit()
        return None, str(e)


def maybe_auto_sync(key, last):
    """Opening the app syncs in the background if the last sync is over 15 minutes old."""
    if not key or app.config.get("TESTING_NO_AUTOSYNC"):
        return
    try:
        if last and datetime.now(LOCAL_TZ) - datetime.fromisoformat(last) < timedelta(minutes=SW_AUTO_MINUTES):
            return
    except ValueError:
        pass
    if not _sw_lock.acquire(blocking=False):
        return

    def work():
        try:
            con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys = ON")
            run_sync_logged(con)
            con.close()
        finally:
            _sw_lock.release()
    threading.Thread(target=work, daemon=True).start()


@app.post("/api/splitwise/sync")
def splitwise_sync_now():
    if not _sw_lock.acquire(timeout=60):
        return {"error": "A sync is already running. Try again in a minute."}, 409
    try:
        counts, err = run_sync_logged(get_db())
    finally:
        _sw_lock.release()
    if err:
        return {"error": err}, 400
    return {"ok": True, **counts}


@app.post("/api/splitwise/disconnect")
def splitwise_disconnect():
    """Forget the key. Bills already brought in stay (they're tagged 'splitwise')."""
    db = get_db()
    db.execute("UPDATE transactions SET sw_dirty=0")
    db.execute("DELETE FROM sw_deleted")
    db.execute("DELETE FROM settings WHERE key IN (?, 'splitwise_cursor', 'splitwise_last_sync',"
               " 'splitwise_last_error', 'splitwise_user', 'splitwise_last_result')", (SW_KEY,))
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- import / export / backup

CSV_COLS = ["date", "type", "amount", "category", "account", "description", "tags", "to_account", "my_share"]


@app.get("/api/export.csv")
def export_csv():
    db = get_db()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLS)
    for r in list_transactions(db, {}, limit=10_000_000):
        cat = r["category"] or ""
        if r["parent_category"]:
            cat = f"{r['parent_category']} > {cat}"
        w.writerow([r["date"], r["type"], f"{r['amount_cents'] / 100:.2f}", cat,
                    r["account"] or "", r["description"], r["tags"], r["to_account"] or "",
                    "" if r["share_cents"] is None else f"{r['share_cents'] / 100:.2f}"])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition":
                             f"attachment; filename=easy-finance-{local_today()}.csv"})


@app.post("/api/import")
def import_csv():
    """CSV columns: date, type (expense/income), amount, category, account, description, tags.
    If 'type' is missing, a negative amount = expense, positive = income."""
    f = request.files.get("file")
    if not f:
        return {"error": "no file"}, 400
    db = get_db()
    text = f.read().decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    allc = rows(db.execute("SELECT * FROM categories"))
    names = {c["id"]: c["name"] for c in allc}
    cats = {}
    for c in allc:
        key = (f"{names.get(c['parent_id'], '')} > {c['name']}" if c["parent_id"] else c["name"]).lower()
        cats[(key, c["type"])] = c["id"]
    accs = {r["name"].lower(): r["id"] for r in db.execute("SELECT * FROM accounts")}
    added, skipped = 0, 0
    for row in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        try:
            raw = to_cents(row.get("amount"))
            typ = row.get("type", "").lower()
            if typ == "transfer" and not row.get("to_account"):
                typ = ""
            if typ == "settle":  # settle-ups need a friend; they aren't in the file
                raise ValueError
            if typ not in ("expense", "income", "transfer"):
                typ = "expense" if raw < 0 else "income"
            d = row.get("date", "")
            for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
                try:
                    d = datetime.strptime(d, fmt).date().isoformat()
                    break
                except ValueError:
                    continue
            datetime.strptime(d, "%Y-%m-%d")
            if raw == 0:
                raise ValueError
        except (ValueError, TypeError):
            skipped += 1
            continue
        def account_id(name):
            if not name:
                return None
            if name.lower() not in accs:
                accs[name.lower()] = db.execute("INSERT INTO accounts(name) VALUES (?)", (name,)).lastrowid
            return accs[name.lower()]
        cid = None
        cname = row.get("category") if typ != "transfer" else None
        if cname:
            parts = [p.strip() for p in cname.split(">") if p.strip()][:2]
            key = " > ".join(parts).lower()
            cid = cats.get((key, typ))
            if not cid:
                pid = None
                if len(parts) == 2:
                    pid = cats.get((parts[0].lower(), typ))
                    if not pid:
                        pid = db.execute("INSERT INTO categories(name,type,icon) VALUES (?,?,?)",
                                         (parts[0], typ, "🏷️")).lastrowid
                        cats[(parts[0].lower(), typ)] = pid
                cid = db.execute("INSERT INTO categories(name,type,icon,parent_id) VALUES (?,?,?,?)",
                                 (parts[-1], typ, "🏷️", pid)).lastrowid
                cats[(key, typ)] = cid
        aid = account_id(row.get("account"))
        to_id = account_id(row.get("to_account")) if typ == "transfer" else None
        if typ == "transfer" and (not aid or aid == to_id):
            skipped += 1
            continue
        share = None
        if typ == "expense" and row.get("my_share"):
            try:
                share = min(abs(to_cents(row["my_share"])), abs(raw))
            except ValueError:
                share = None
        db.execute(
            "INSERT INTO transactions(date,type,amount_cents,category_id,account_id,description,tags,"
            "to_account_id,share_cents) VALUES (?,?,?,?,?,?,?,?,?)",
            (d, typ, abs(raw), cid, aid, row.get("description", ""), row.get("tags", ""), to_id, share))
        added += 1
    db.commit()
    return {"added": added, "skipped": skipped}


@app.get("/api/backup")
def backup():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    copy_db(DB_PATH, tmp.name)
    return send_file(tmp.name, as_attachment=True,
                     download_name=f"easy-finance-backup-{local_today()}.db")


def copy_db(src_path, dst_path):
    """Copy a live database into one self-contained file (no -wal/-shm side files)."""
    src, dst = sqlite3.connect(src_path), sqlite3.connect(dst_path)
    src.backup(dst)
    dst.execute("PRAGMA journal_mode=DELETE")
    src.close()
    dst.close()


def make_safety_copy():
    """Copy the current database aside before it gets replaced. Keeps the newest few."""
    os.makedirs(SAFETY_DIR, exist_ok=True)
    name = f"before-restore-{datetime.now(LOCAL_TZ).strftime('%Y-%m-%d_%H-%M-%S')}.db"
    copy_db(DB_PATH, os.path.join(SAFETY_DIR, name))
    copies = sorted(n for n in os.listdir(SAFETY_DIR) if n.endswith(".db"))
    for old in copies[:-KEEP_SAFETY_COPIES]:
        os.remove(os.path.join(SAFETY_DIR, old))
    return name


def check_backup_file(path):
    """Return an error message, or None if `path` is an Easy Finance database."""
    with open(path, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            return "That file isn't an Easy Finance backup (.db file)."
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.close()
    except sqlite3.DatabaseError:
        return "That backup file is damaged and can't be read."
    if not {"transactions", "categories", "accounts"} <= tables:
        return "That database isn't from Easy Finance."
    if ok != "ok":
        return "That backup file is damaged and can't be read."
    return None


def restore_from(path):
    """Replace everything in the live database with the contents of `path`."""
    close_db(None)
    src, dst = sqlite3.connect(path), sqlite3.connect(DB_PATH)
    src.backup(dst)  # copies page by page into the live database, safe with WAL mode
    src.close()
    dst.executescript(SCHEMA)  # backups from older versions: add anything new
    migrate(dst)
    dst.commit()
    dst.close()


@app.post("/api/restore")
def restore():
    f = request.files.get("file")
    if not f:
        return {"error": "Choose a backup file first."}, 400
    os.makedirs(DATA_DIR, exist_ok=True)
    work = tempfile.mkdtemp(dir=DATA_DIR)  # removed afterwards, with any side files SQLite makes
    path = os.path.join(work, "upload.db")
    try:
        f.save(path)
        err = check_backup_file(path)
        if err:
            return {"error": err}, 400
        safety = make_safety_copy()
        restore_from(path)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"ok": True, "safety_copy": safety}


@app.get("/api/safety-copies")
def safety_copies():
    if not os.path.isdir(SAFETY_DIR):
        return jsonify([])
    return jsonify([{"name": n, "bytes": os.path.getsize(os.path.join(SAFETY_DIR, n))}
                    for n in sorted(os.listdir(SAFETY_DIR), reverse=True) if n.endswith(".db")])


@app.post("/api/safety-copies/<name>/restore")
def undo_restore(name):
    path = os.path.join(SAFETY_DIR, os.path.basename(name))
    if not name.endswith(".db") or not os.path.isfile(path):
        return {"error": "That safety copy doesn't exist."}, 404
    err = check_backup_file(path)
    if err:
        return {"error": err}, 400
    # copy it out first: saving a safety copy of the current data may rotate old copies away
    work = tempfile.mkdtemp(dir=DATA_DIR)
    tmp = os.path.join(work, "undo.db")
    try:
        shutil.copyfile(path, tmp)
        safety = make_safety_copy()
        restore_from(tmp)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"ok": True, "safety_copy": safety}


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8082)), debug=True)
