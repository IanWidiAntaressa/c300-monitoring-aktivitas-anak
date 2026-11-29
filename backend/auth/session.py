"""Sesi login + SSO lewat backend utama + kunci API server-ke-server (X-Pin).

SSO aktif bila AUTH_VERIFY_URL dan MAIN_WEB_LOGIN_URL diisi:
  1. Pengguna tanpa sesi diarahkan ke MAIN_WEB_LOGIN_URL?redirect=<alamat halaman ini>.
  2. Web utama mengembalikan pengguna ke alamat itu dengan ?token=<token>.
  3. Token diverifikasi ke AUTH_VERIFY_URL; bila valid dibuat cookie sesi lokal (HttpOnly).
"""
import secrets, time, json, urllib.request, urllib.parse
from fastapi import Request, HTTPException
from .. import settings as S

TTL = 8 * 3600
_sessions = {}  # token sesi lokal -> {"exp", "user", "admin"}

def create(user=None, admin=True):
    t = secrets.token_urlsafe(32)
    _sessions[t] = {"exp": time.time() + TTL, "user": user or {}, "admin": admin}
    return t

def get(t):
    s = _sessions.get(t) if t else None
    if s and s["exp"] > time.time(): return s
    if s: _sessions.pop(t, None)
    return None

def valid(t): return get(t) is not None
def is_admin(t): s = get(t); return bool(s and s["admin"])
def drop(t): _sessions.pop(t, None)

def require_admin(request: Request):
    if not is_admin(request.cookies.get("session")): raise HTTPException(401, "Login admin diperlukan")

def require_viewer(request: Request):
    """Halaman/aliran publik: bebas bila SSO mati, wajib login bila SSO aktif."""
    if S.SSO_ENABLED and not valid(request.cookies.get("session")): raise HTTPException(401, "Login diperlukan")


# ------------------------------------------------------------------ SSO
def verify_token(token):
    """Tanya backend utama apakah token valid. Hasil: dict user atau None."""
    if not token: return None
    try:
        if S.AUTH_VERIFY_METHOD == "POST":
            req = urllib.request.Request(S.AUTH_VERIFY_URL, data=json.dumps({"token": token}).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
        else:
            req = urllib.request.Request(S.AUTH_VERIFY_URL, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=6) as r:
            if r.status != 200: return None
            body = json.loads(r.read() or b"{}")
    except Exception:
        return None
    if isinstance(body, dict) and (body.get("valid") is False or body.get("ok") is False): return None
    user = body.get("user") if isinstance(body, dict) and isinstance(body.get("user"), dict) else (body if isinstance(body, dict) else {})
    return user

def user_is_admin(user):
    if not S.SSO_ADMIN_ROLES: return True
    role = str(user.get("role") or user.get("roles") or "").lower()
    return any(r in role for r in S.SSO_ADMIN_ROLES)

def base_url(request: Request):
    if S.PUBLIC_URL: return S.PUBLIC_URL
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"

def login_redirect_url(request: Request, path):
    back = base_url(request) + path
    sep = "&" if "?" in S.MAIN_WEB_LOGIN_URL else "?"
    return S.MAIN_WEB_LOGIN_URL + sep + urllib.parse.urlencode({S.SSO_REDIRECT_PARAM: back})


# ------------------------------------------------------------------ API server-ke-server
def require_pin(request: Request):
    if not S.ADMIN_PIN: raise HTTPException(503, "ADMIN_PIN belum diatur di server")
    if not secrets.compare_digest(request.headers.get("x-pin", ""), S.ADMIN_PIN): raise HTTPException(401, "X-Pin salah")
