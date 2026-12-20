"""Easy Finance - a small self-hosted income & expense tracker.

Flask + SQLite. Amounts are stored as integer cents.
"""
import csv
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Flask, Response, g, jsonify, request, send_file, send_from_directory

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
SAFETY_DIR = os.path.join(DATA_DIR, "safety-copies")
KEEP_SAFETY_COPIES = 5

# ---------------------------------------------------------------- database

TX_TABLE = """CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('expense','income','transfer')),
  amount_cents INTEGER NOT NULL,
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
  description TEXT DEFAULT '',
  tags TEXT DEFAULT '',
  recurring_id INTEGER,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  to_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL
);"""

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
    if "'transfer'" not in tx_sql:  # rebuild to allow transfers (SQLite can't alter a CHECK)
        db.execute("ALTER TABLE transactions RENAME TO transactions_old")
        db.executescript(TX_TABLE)
        db.executescript(
            "INSERT INTO transactions(id,date,type,amount_cents,category_id,account_id,description,"
            "tags,recurring_id,created_at) SELECT id,date,type,amount_cents,category_id,account_id,"
            "description,tags,recurring_id,created_at FROM transactions_old;"
            "DROP TABLE transactions_old;"
            "CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);")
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
    if f.get("type") in ("expense", "income", "transfer"):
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
            " COALESCE(SUM(CASE WHEN type='expense' THEN amount_cents END),0) exp,"
            " COUNT(CASE WHEN type!='transfer' THEN 1 END) n FROM transactions t WHERE substr(date,1,7)=?" + base,
            [m] + a,
        ).fetchone()
        return {"income": r["inc"], "expense": r["exp"], "net": r["inc"] - r["exp"], "count": r["n"]}

    cur = totals(month)
    prev = totals(shift_month(month, -1))

    by_cat = rows(db.execute(
        "SELECT t.type, c.id, COALESCE(c.name,'Uncategorized') name, COALESCE(c.icon,'') icon,"
        " COALESCE(c.color,'#6b7280') color, COALESCE(c.budget_cents,0) budget_cents,"
        " SUM(t.amount_cents) total FROM transactions t" + ROLLUP_JOIN +
        " WHERE substr(t.date,1,7)=? AND t.type!='transfer'" + base + " GROUP BY t.type, c.id ORDER BY total DESC",
        [month] + a,
    ))

    daily_rows = db.execute(
        "SELECT CAST(substr(date,9,2) AS INTEGER) d, type, SUM(amount_cents) s FROM transactions t"
        " WHERE substr(date,1,7)=? AND type!='transfer'" + base + " GROUP BY d, type",
        [month] + a,
    ).fetchall()
    n_days = days_in_month(month)
    daily = [{"day": i + 1, "income": 0, "expense": 0} for i in range(n_days)]
    for r in daily_rows:
        daily[r["d"] - 1][r["type"]] = r["s"]

    trend_months = months_back(month, 12)
    trend_rows = db.execute(
        "SELECT substr(date,1,7) m, type, SUM(amount_cents) s FROM transactions t"
        " WHERE substr(date,1,7) BETWEEN ? AND ? AND type!='transfer'" + base + " GROUP BY m, type",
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
    return rows(db.execute(sql, a + [limit]))


# ---------------------------------------------------------------- auth

@app.before_request
def auth_and_recurring():
    # the health check and the home-screen icon/manifest work without logging in
    if request.path in ("/health", "/manifest.webmanifest") or request.path.startswith("/static/icon-"):
        return None
    if APP_USER and APP_PASSWORD:
        au = request.authorization
        if not au or au.username != APP_USER or au.password != APP_PASSWORD:
            return Response("Login required", 401,
                            {"WWW-Authenticate": 'Basic realm="Easy Finance"'})
    if request.path.startswith("/api/"):
        apply_recurring(get_db())
    return None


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
        "settings": {r["key"]: r["value"] for r in db.execute("SELECT * FROM settings")},
        "today": local_today().isoformat(),
    })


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
    if rng == "3y":  # start on a quarter boundary
        start = start.replace(month=(start.month - 1) // 3 * 3 + 1)
    daily = {}
    for r in db.execute(
            "SELECT date, type, SUM(amount_cents) s FROM transactions WHERE date BETWEEN ? AND ?"
            " AND type!='transfer' GROUP BY date, type", (start.isoformat(), end.isoformat())):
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


@app.get("/api/suggest")
def suggest():
    """For a payment from Apple Pay: which account the card is, which category was used last time,
    and whether the same payment was already entered today."""
    db = get_db()
    merchant, card = request.args.get("merchant", ""), request.args.get("card", "").strip().lower()
    out = {"account_id": None, "category_id": None, "last": None, "duplicate": None}
    if card:
        accts = rows(db.execute("SELECT * FROM accounts ORDER BY sort, id"))
        exact = [a for a in accts if (a["wallet_name"] or "").strip().lower() == card]
        fuzzy = [a for a in accts if a["name"].lower() in card or card in a["name"].lower()
                 or (a["wallet_name"] and (a["wallet_name"].lower() in card or card in a["wallet_name"].lower()))]
        pick = (exact or fuzzy or [None])[0]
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
    exp = sum(i["amount_cents"] for i in items if i["type"] == "expense")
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
            "SELECT substr(date,1,7) m, type, SUM(amount_cents) s FROM transactions"
            " WHERE substr(date,1,4)=? AND type!='transfer' GROUP BY m, type", (y,)):
        out[r["m"]][r["type"]] = r["s"]
    cats = rows(db.execute(
        "SELECT t.type, COALESCE(c.name,'Uncategorized') name, COALESCE(c.icon,'') icon,"
        " COALESCE(c.color,'#6b7280') color, SUM(t.amount_cents) total FROM transactions t"
        + ROLLUP_JOIN + " WHERE substr(t.date,1,4)=? AND t.type!='transfer'"
        " GROUP BY t.type, c.id ORDER BY total DESC", (y,)))
    return jsonify({"year": y, "months": [dict(v, net=v["income"] - v["expense"]) for v in out.values()],
                    "categories": cats})


def category_spending(db, month, type_=None):
    """Each category with what was spent/earned in it this month (own) and with its subs (total)."""
    return rows(db.execute(
        "SELECT c.*,"
        " COALESCE((SELECT SUM(amount_cents) FROM transactions t WHERE t.category_id=c.id"
        "   AND substr(t.date,1,7)=?),0) own,"
        " COALESCE((SELECT SUM(amount_cents) FROM transactions t WHERE (t.category_id=c.id OR"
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
        " + COALESCE((SELECT SUM(CASE WHEN t.type='income' THEN t.amount_cents ELSE -t.amount_cents END)"
        "   FROM transactions t WHERE t.account_id=a.id AND t.date<=?),0)"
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
        "SELECT a.*, a.opening_cents + COALESCE((SELECT SUM(CASE WHEN t.type='income'"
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


def tx_values(b):
    t = b.get("type", "expense")
    if t not in ("expense", "income", "transfer"):
        raise ValueError("type must be expense, income or transfer")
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
    return (d, t, amt, b.get("category_id") or None, b.get("account_id") or None,
            (b.get("description") or "").strip(), tags, to_acc)


@app.post("/api/transactions")
def add_tx():
    db = get_db()
    try:
        v = tx_values(body())
    except (ValueError, TypeError) as e:
        return {"error": str(e)}, 400
    cur = db.execute(
        "INSERT INTO transactions(date,type,amount_cents,category_id,account_id,description,tags,"
        "to_account_id) VALUES (?,?,?,?,?,?,?,?)", v)
    db.commit()
    return {"id": cur.lastrowid}, 201


@app.put("/api/transactions/<int:tid>")
def edit_tx(tid):
    db = get_db()
    try:
        v = tx_values(body())
    except (ValueError, TypeError) as e:
        return {"error": str(e)}, 400
    db.execute(
        "UPDATE transactions SET date=?,type=?,amount_cents=?,category_id=?,account_id=?,"
        "description=?,tags=?,to_account_id=? WHERE id=?", v + (tid,))
    db.commit()
    return {"ok": True}


@app.delete("/api/transactions/<int:tid>")
def del_tx(tid):
    db = get_db()
    db.execute("DELETE FROM transactions WHERE id=?", (tid,))
    db.commit()
    return {"ok": True}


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
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, str(v)))
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- import / export / backup

CSV_COLS = ["date", "type", "amount", "category", "account", "description", "tags", "to_account"]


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
                    r["account"] or "", r["description"], r["tags"], r["to_account"] or ""])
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
        db.execute(
            "INSERT INTO transactions(date,type,amount_cents,category_id,account_id,description,tags,"
            "to_account_id) VALUES (?,?,?,?,?,?,?,?)",
            (d, typ, abs(raw), cid, aid, row.get("description", ""), row.get("tags", ""), to_id))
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
