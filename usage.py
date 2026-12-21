import json, os, datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
USAGE_FILE = os.path.join(BASE_DIR, "usage.json")

FREE_LIMIT = 5
PRO_LIMIT = 100
UNLIMITED = 999999

def _load():
    if not os.path.exists(USAGE_FILE):
        return {}
    try:
        with open(USAGE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _save(data):
    with open(USAGE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def hari_ini():
    return datetime.date.today().isoformat()

def ambil_user(user_id):
    data = _load()
    uid = str(user_id)
    today = hari_ini()
    rec = data.get(uid, {})
    if rec.get("tanggal") != today:
        rec = {
            "tanggal": today,
            "pakai": 0,
            "tier": rec.get("tier", "free"),
            "riwayat": []
        }
    rec.setdefault("pakai", 0)
    rec.setdefault("tier", "free")
    rec.setdefault("riwayat", [])
    data[uid] = rec
    _save(data)
    return rec

def batas(tier):
    if tier == "unlimited":
        return UNLIMITED
    if tier == "pro":
        return PRO_LIMIT
    return FREE_LIMIT

def cek(user_id):
    rec = ambil_user(user_id)
    limit = batas(rec["tier"])
    sisa = max(0, limit - rec["pakai"])
    return {
        "user_id": str(user_id),
        "tier": rec["tier"],
        "terpakai": rec["pakai"],
        "limit": limit,
        "sisa": sisa,
        "boleh": rec["pakai"] < limit,
        "tanggal": rec["tanggal"]
    }

def pakai(user_id, jenis="materi"):
    rec = ambil_user(user_id)
    rec["pakai"] += 1
    rec["riwayat"].append({
        "jam": datetime.datetime.now().strftime("%H:%M"),
        "jenis": jenis
    })
    rec["riwayat"] = rec["riwayat"][-30:]
    data = _load()
    data[str(user_id)] = rec
    _save(data)
    return cek(user_id)

def refund(user_id):
    rec = ambil_user(user_id)
    if rec["pakai"] > 0:
        rec["pakai"] -= 1
    data = _load()
    data[str(user_id)] = rec
    _save(data)
    return cek(user_id)

def set_tier(user_id, tier="pro"):
    rec = ambil_user(user_id)
    rec["tier"] = tier
    data = _load()
    data[str(user_id)] = rec
    _save(data)
    return rec

def reset_hari_ini(user_id):
    rec = ambil_user(user_id)
    rec["pakai"] = 0
    rec["riwayat"] = []
    data = _load()
    data[str(user_id)] = rec
    _save(data)
    return rec

def semua_user():
    return _load()
