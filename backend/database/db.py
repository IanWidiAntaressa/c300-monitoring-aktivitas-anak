"""Penyimpanan data modul. Firestore bila kredensial Firebase diisi, SQLite lokal bila tidak.

Antarmuka fungsi sama untuk keduanya, sehingga pipeline dan API tidak perlu tahu backend-nya.
Akun admin lokal (dipakai hanya saat SSO mati) tetap di SQLite.
"""
import sqlite3, hashlib, secrets, threading, time
from .. import settings as S

_lock = threading.Lock()
CATS = ["depan", "belakang", "kanan", "kiri", "menunduk", "tidak_diketahui"]
DB = S.DATA_DIR / "app.db"


# ------------------------------------------------------------------ SQLite (akun lokal + fallback)
def conn():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

def hash_pw(pw, salt): return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 120000).hex()

def init(admin_user, admin_pw):
    with _lock, conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, salt TEXT, pwhash TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS minutes(minute_ts INTEGER PRIMARY KEY, source TEXT, samples INTEGER, avg_total REAL, avg_front REAL,"
                  + ",".join(f"pct_{k} REAL" for k in CATS) + ")")
        cols = {r[1] for r in c.execute("PRAGMA table_info(minutes)")}
        if "avg_front" not in cols:
            c.execute("ALTER TABLE minutes ADD COLUMN avg_front REAL NOT NULL DEFAULT 0")
        c.execute("CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, start_ts INTEGER, end_ts INTEGER, source TEXT)")
        if not c.execute("SELECT 1 FROM users WHERE username=?", (admin_user,)).fetchone():
            s = secrets.token_hex(16)
            c.execute("INSERT INTO users VALUES(?,?,?)", (admin_user, s, hash_pw(admin_pw, s)))
    if S.USE_FIRESTORE: _fs()   # gagal cepat bila kredensial salah

def check_user(u, p):
    with conn() as c:
        r = c.execute("SELECT * FROM users WHERE username=?", (u,)).fetchone()
    return bool(r) and secrets.compare_digest(r["pwhash"], hash_pw(p, r["salt"]))


# ------------------------------------------------------------------ Firestore
_client = None
def _fs():
    global _client
    if _client is None:
        import firebase_admin
        from firebase_admin import credentials, firestore
        if S.FIREBASE_CREDENTIALS:
            cred = credentials.Certificate(S.FIREBASE_CREDENTIALS)
        else:
            cred = credentials.Certificate({
                "type": "service_account", "project_id": S.FIREBASE_PROJECT_ID,
                "client_email": S.FIREBASE_CLIENT_EMAIL, "private_key": S.FIREBASE_PRIVATE_KEY,
                "token_uri": "https://oauth2.googleapis.com/token"})
        app = firebase_admin.initialize_app(cred, name=S.SERVICE_ID)
        _client = firestore.client(app)
    return _client

def _meta():
    return {"service_id": S.SERVICE_ID, "room_id": S.ROOM_ID or None}

# Cache singkat untuk membatasi jumlah baca Firestore (dasbor me-refresh tiap menit)
_cache = {}
def _cached(key, ttl, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl: return hit[1]
    val = fn(); _cache[key] = (time.time(), val); return val
def _bust(): _cache.clear()


# ------------------------------------------------------------------ fungsi publik
def save_minute(ts, source, samples, avg_total, avg_front, pcts):
    row = {"minute_ts": int(ts), "source": source, "samples": int(samples), "avg_total": float(avg_total),
           "avg_front": float(avg_front), **{f"pct_{k}": float(pcts[k]) for k in CATS}}
    if S.USE_FIRESTORE:
        _fs().collection(S.COL_MINUTES).document(str(int(ts))).set({**row, **_meta(), "created_at": int(time.time())})
        _bust(); return
    with _lock, conn() as c:
        cols = list(row); marks = ",".join("?" for _ in cols)
        c.execute(f"INSERT OR REPLACE INTO minutes ({','.join(cols)}) VALUES({marks})", tuple(row.values()))

def start_session(source):
    now = int(time.time())
    if S.USE_FIRESTORE:
        ref = _fs().collection(S.COL_SESSIONS).document()
        ref.set({"start_ts": now, "end_ts": None, "source": source, **_meta()}); _bust(); return ref.id
    with _lock, conn() as c:
        return c.execute("INSERT INTO sessions(start_ts,source) VALUES(?,?)", (now, source)).lastrowid

def end_session(sid):
    now = int(time.time())
    if S.USE_FIRESTORE:
        _fs().collection(S.COL_SESSIONS).document(str(sid)).update({"end_ts": now}); _bust(); return
    with _lock, conn() as c: c.execute("UPDATE sessions SET end_ts=? WHERE id=?", (now, sid))

def history(start=None, end=None, limit=None):
    """Data per menit urut waktu naik. Tanpa rentang: 24 jam terakhir."""
    if not start and not end: start = int(time.time()) - 86400
    limit = int(limit or 2000)
    if S.USE_FIRESTORE:
        def q():
            from google.cloud.firestore_v1.base_query import FieldFilter
            ref = _fs().collection(S.COL_MINUTES)
            if start: ref = ref.where(filter=FieldFilter("minute_ts", ">=", int(start)))
            if end: ref = ref.where(filter=FieldFilter("minute_ts", "<=", int(end)))
            docs = ref.order_by("minute_ts", direction="DESCENDING").limit(limit).stream()
            return [d.to_dict() for d in docs][::-1]
        return _cached(("h", start, end, limit), 30, q)
    sql, a = "SELECT * FROM minutes WHERE 1=1", []
    if start: sql += " AND minute_ts>=?"; a.append(start)
    if end: sql += " AND minute_ts<=?"; a.append(end)
    with conn() as c: return [dict(r) for r in c.execute(sql + " ORDER BY minute_ts DESC LIMIT ?", (*a, limit))][::-1]

def sessions(limit=50):
    if S.USE_FIRESTORE:
        def q():
            docs = _fs().collection(S.COL_SESSIONS).order_by("start_ts", direction="DESCENDING").limit(int(limit)).stream()
            return [{"id": d.id, **d.to_dict()} for d in docs]
        return _cached(("s", limit), 30, q)
    with conn() as c: return [dict(r) for r in c.execute("SELECT * FROM sessions ORDER BY id DESC LIMIT ?", (int(limit),))]
