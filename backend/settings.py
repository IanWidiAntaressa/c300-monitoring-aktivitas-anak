"""Pengaturan dari environment (Railway Variables / .env). Semua opsional untuk jalan lokal."""
import os, pathlib

def _env(k, d=""): return os.environ.get(k, d).strip()

ROOT = pathlib.Path(__file__).resolve().parent.parent
try:  # baca .env lokal bila ada (tidak wajib)
    from dotenv import load_dotenv; load_dotenv(ROOT / ".env")
except Exception:
    pass

SERVICE_ID = _env("SERVICE_ID", "monitoring-orientasi")
ROOM_ID = _env("ROOM_ID", "")                       # id ruang/kelas sesuai ERD Putra
DATA_DIR = pathlib.Path(_env("DATA_DIR", str(ROOT / "data")))

# --- Firestore (proyek Firebase milik service ini). Kosong = SQLite lokal ---
FIREBASE_CREDENTIALS = _env("FIREBASE_CREDENTIALS")   # path file service account JSON
FIREBASE_PROJECT_ID = _env("FIREBASE_PROJECT_ID")
FIREBASE_CLIENT_EMAIL = _env("FIREBASE_CLIENT_EMAIL")
FIREBASE_PRIVATE_KEY = _env("FIREBASE_PRIVATE_KEY").replace("\\n", "\n")
USE_FIRESTORE = bool(FIREBASE_CREDENTIALS or (FIREBASE_PROJECT_ID and FIREBASE_CLIENT_EMAIL and FIREBASE_PRIVATE_KEY))
COL_MINUTES = _env("COL_MINUTES", "orientation_minutes")   # sesuaikan dengan ERD
COL_SESSIONS = _env("COL_SESSIONS", "orientation_sessions")

# --- API server-ke-server untuk backend utama (header X-Pin) ---
ADMIN_PIN = _env("ADMIN_PIN")

# --- SSO lewat backend utama. AUTH_VERIFY_URL kosong = SSO mati (login lokal lama) ---
AUTH_VERIFY_URL = _env("AUTH_VERIFY_URL")
AUTH_VERIFY_METHOD = _env("AUTH_VERIFY_METHOD", "GET").upper()   # GET (Bearer) | POST (JSON {"token"})
MAIN_WEB_LOGIN_URL = _env("MAIN_WEB_LOGIN_URL")
MAIN_WEB_LOGOUT_URL = _env("MAIN_WEB_LOGOUT_URL")
SSO_REDIRECT_PARAM = _env("SSO_REDIRECT_PARAM", "redirect")   # nama parameter URL kembali
SSO_TOKEN_PARAM = _env("SSO_TOKEN_PARAM", "token")            # nama parameter token saat kembali
SSO_ADMIN_ROLES = {r.strip().lower() for r in _env("SSO_ADMIN_ROLES").split(",") if r.strip()}  # kosong = semua user login
PUBLIC_URL = _env("PUBLIC_URL").rstrip("/")   # mis. https://xxx.up.railway.app (dipakai untuk URL kembali)
SSO_ENABLED = bool(AUTH_VERIFY_URL and MAIN_WEB_LOGIN_URL)
