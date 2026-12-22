import os, json, csv, io, sqlite3, datetime
from datetime import timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.getenv("BOT_DB", os.path.join(BASE_DIR, "botdata.db"))
os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)

def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    c = conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        user_id TEXT PRIMARY KEY,
        tier TEXT DEFAULT 'free',
        pro_until TEXT
    );
    CREATE TABLE IF NOT EXISTS usage (
        user_id TEXT, tanggal TEXT, pakai INTEGER DEFAULT 0,
        PRIMARY KEY(user_id, tanggal)
    );
    CREATE TABLE IF NOT EXISTS kv (
        key TEXT PRIMARY KEY, value TEXT
    );
    CREATE TABLE IF NOT EXISTS receipts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT, tanggal TEXT, merchant TEXT, total INTEGER,
        kategori TEXT, metode TEXT, items TEXT, created TEXT
    );
    CREATE TABLE IF NOT EXISTS reminders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT, chat_id TEXT, text TEXT, remind_at TEXT,
        sent INTEGER DEFAULT 0, created TEXT
    );
    """)
    # migrasi aman kalau tabel users lama belum punya kolom pro_until
    cols = [r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()]
    if "pro_until" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN pro_until TEXT")
    c.commit(); c.close()

def today_wib():
    return (datetime.datetime.utcnow() + timedelta(hours=7)).date().isoformat()

def now_utc():
    return datetime.datetime.utcnow().isoformat(timespec="seconds")

def get_tier(user_id):
    uid = str(user_id); c = conn()
    r = c.execute("SELECT tier, pro_until FROM users WHERE user_id=?", (uid,)).fetchone()
    if not r:
        c.execute("INSERT OR IGNORE INTO users(user_id,tier) VALUES(?,?)", (uid, "free"))
        c.commit(); c.close(); return "free"
    tier = r["tier"]; pro_until = r["pro_until"]
    if tier == "pro" and pro_until:
        try:
            exp = datetime.datetime.fromisoformat(pro_until)
            if exp <= datetime.datetime.utcnow():
                c.execute("UPDATE users SET tier='free', pro_until=NULL WHERE user_id=?", (uid,))
                c.commit(); tier = "free"
        except Exception:
            pass
    c.close(); return tier

def set_tier(user_id, tier):
    uid = str(user_id); c = conn()
    c.execute("INSERT INTO users(user_id,tier) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET tier=excluded.tier", (uid, tier))
    c.commit(); c.close(); return tier

def set_pro_until(user_id, iso_utc):
    uid = str(user_id); c = conn()
    c.execute("INSERT INTO users(user_id,tier,pro_until) VALUES(?, 'pro', ?) ON CONFLICT(user_id) DO UPDATE SET tier='pro', pro_until=excluded.pro_until", (uid, iso_utc))
    c.commit(); c.close(); return iso_utc

def unset_pro(user_id):
    uid = str(user_id); c = conn()
    c.execute("INSERT INTO users(user_id,tier,pro_until) VALUES(?, 'free', NULL) ON CONFLICT(user_id) DO UPDATE SET tier='free', pro_until=NULL", (uid,))
    c.commit(); c.close(); return True

def extend_pro(user_id, days=30):
    uid = str(user_id); c = conn()
    r = c.execute("SELECT pro_until FROM users WHERE user_id=?", (uid,)).fetchone()
    now = datetime.datetime.utcnow(); base = now
    if r and r["pro_until"]:
        try:
            old_exp = datetime.datetime.fromisoformat(r["pro_until"])
            if old_exp > now: base = old_exp
        except Exception:
            pass
    new_exp = (base + timedelta(days=days)).isoformat(timespec="seconds")
    c.execute("INSERT INTO users(user_id,tier,pro_until) VALUES(?, 'pro', ?) ON CONFLICT(user_id) DO UPDATE SET tier='pro', pro_until=excluded.pro_until", (uid, new_exp))
    c.commit(); c.close(); return new_exp

def get_pro_until(user_id):
    c = conn()
    r = c.execute("SELECT pro_until FROM users WHERE user_id=?", (str(user_id),)).fetchone()
    c.close()
    return r["pro_until"] if r and r["pro_until"] else None

def _limit(tier):
    if tier == "unlimited": return 999999
    if tier == "pro": return 100
    return 5

def cek_usage(user_id):
    uid = str(user_id); today = today_wib(); tier = get_tier(uid); c = conn()
    r = c.execute("SELECT pakai FROM usage WHERE user_id=? AND tanggal=?", (uid, today)).fetchone()
    used = r["pakai"] if r else 0
    c.close()
    limit = _limit(tier); sisa = max(0, limit - used)
    return {"user_id": uid, "tier": tier, "terpakai": used, "limit": limit, "sisa": sisa, "boleh": used < limit, "tanggal": today}

def pakai_usage(user_id, jenis="materi"):
    uid = str(user_id); today = today_wib(); c = conn()
    c.execute("INSERT INTO usage(user_id,tanggal,pakai) VALUES(?,?,1) ON CONFLICT(user_id,tanggal) DO UPDATE SET pakai=pakai+1", (uid, today))
    c.commit(); c.close(); return cek_usage(uid)

def refund_usage(user_id):
    uid = str(user_id); today = today_wib(); c = conn()
    c.execute("UPDATE usage SET pakai=CASE WHEN pakai>0 THEN pakai-1 ELSE 0 END WHERE user_id=? AND tanggal=?", (uid, today))
    c.commit(); c.close(); return cek_usage(uid)

def reset_usage(user_id):
    uid = str(user_id); today = today_wib(); c = conn()
    c.execute("INSERT INTO usage(user_id,tanggal,pakai) VALUES(?,?,0) ON CONFLICT(user_id,tanggal) DO UPDATE SET pakai=0", (uid, today))
    c.commit(); c.close(); return cek_usage(uid)

def all_users():
    c = conn()
    rows = c.execute("SELECT u.user_id, u.tier, COALESCE(x.pakai,0) AS pakai FROM users u LEFT JOIN usage x ON x.user_id=u.user_id AND x.tanggal=?", (today_wib(),)).fetchall()
    c.close(); return [dict(r) for r in rows]

def kv_set(key, value):
    c = conn()
    c.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value, ensure_ascii=False)))
    c.commit(); c.close()

def kv_get(key, default=None):
    c = conn(); r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone(); c.close()
    if not r: return default
    try: return json.loads(r["value"])
    except Exception: return default

def save_last(user_id, payload):
    kv_set(f"last:{user_id}", payload)

def get_last(user_id):
    return kv_get(f"last:{user_id}")

def add_receipt(user_id, d):
    uid = str(user_id); c = conn()
    total = d.get("total") or d.get("jumlah") or 0
    try:
        total = int(str(total).replace("Rp", "").replace(".", "").replace(",", "").strip() or 0)
    except Exception:
        total = 0
    c.execute("INSERT INTO receipts(user_id,tanggal,merchant,total,kategori,metode,items,created) VALUES(?,?,?,?,?,?,?,?)",
              (uid, d.get("tanggal") or today_wib(), d.get("merchant") or d.get("nama") or "-", total,
               d.get("kategori") or "lainnya", d.get("metode") or "-",
               json.dumps(d.get("items") or [], ensure_ascii=False), now_utc()))
    c.commit(); c.close()

def list_receipts(user_id, limit=20):
    c = conn()
    rows = c.execute("SELECT * FROM receipts WHERE user_id=? ORDER BY id DESC LIMIT ?", (str(user_id), limit)).fetchall()
    c.close(); return [dict(r) for r in rows]

def receipts_csv(user_id):
    rows = list_receipts(user_id, limit=1000)
    buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(["tanggal", "merchant", "total", "kategori", "metode", "items", "created"])
    for r in rows:
        w.writerow([r["tanggal"], r["merchant"], r["total"], r["kategori"], r["metode"], r["items"], r["created"]])
    return buf.getvalue().encode("utf-8-sig")

def add_reminder(user_id, chat_id, text, remind_at_iso):
    c = conn()
    c.execute("INSERT INTO reminders(user_id,chat_id,text,remind_at,sent,created) VALUES(?,?,?,?,0,?)",
              (str(user_id), str(chat_id), text, remind_at_iso, now_utc()))
    c.commit(); c.close()

def due_reminders():
    c = conn()
    rows = c.execute("SELECT * FROM reminders WHERE sent=0 AND remind_at<=?", (now_utc(),)).fetchall()
    c.close(); return [dict(r) for r in rows]

def mark_reminder_sent(rid):
    c = conn(); c.execute("UPDATE reminders SET sent=1 WHERE id=?", (rid,)); c.commit(); c.close()

def due_pro_reminders():
    c = conn()
    now = datetime.datetime.utcnow()
    target = now + timedelta(days=3)
    rows = c.execute("SELECT user_id, pro_until FROM users WHERE tier='pro' AND pro_until IS NOT NULL").fetchall()
    c.close()
    out = []
    for r in rows:
        try:
            exp = datetime.datetime.fromisoformat(r["pro_until"])
        except Exception:
            continue
        if now < exp <= target:
            key = f"prorem:{r['user_id']}:{r['pro_until'][:10]}"
            if not kv_get(key):
                out.append({
                    "user_id": r["user_id"],
                    "pro_until": r["pro_until"],
                    "key": key,
                    "sisa_hari": (exp - now).days
                })
    return out

def mark_pro_reminder(key):
    kv_set(key, "1")
