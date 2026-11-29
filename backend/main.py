import asyncio, shutil
from fastapi import FastAPI, WebSocket, Request, Response, Depends, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse, FileResponse, RedirectResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from . import config, settings as S
from .database import db
from .auth import session
from .cv.pipeline import pipeline
cfg = config.load(); db.init(cfg["admin"]["username"], cfg["admin"]["password"])
app = FastAPI(title="CCTV Monitoring Perhatian Siswa")
FE = config.ROOT / "frontend"
def pub_stats():
    s = pipeline.snapshot(); return {"status": s["status"], "total_available": s["total"] > 0, "avg_front_per_minute": s["avg_front_per_minute"],
                                    "focus_minutes": s["focus_minutes"], "session_minutes": s["session_minutes"]}

# ------------------------------------------------------------------ halaman + SSO
def _page(request: Request, path, file, need_admin):
    """Bila SSO aktif: wajib login di web utama; token dari URL ditukar dengan cookie sesi."""
    if not S.SSO_ENABLED: return FileResponse(FE / file)
    sess = session.get(request.cookies.get("session"))
    if sess and (sess["admin"] or not need_admin): return FileResponse(FE / file)
    token = request.query_params.get(S.SSO_TOKEN_PARAM)
    if token:
        user = session.verify_token(token)
        if user is not None:
            r = RedirectResponse(path, status_code=303)   # buang token dari alamat
            r.set_cookie("session", session.create(user, session.user_is_admin(user)), httponly=True, samesite="lax",
                         secure=session.base_url(request).startswith("https"), max_age=session.TTL)
            return r
    if sess and need_admin:
        return HTMLResponse("<h3>Akun Anda tidak memiliki akses admin modul ini.</h3><a href='/'>Ke tampilan umum</a>", 403)
    return RedirectResponse(session.login_redirect_url(request, path), status_code=303)

@app.get("/")
def guest(request: Request): return _page(request, "/", "guest.html", False)
@app.get("/admin")
def admin(request: Request): return _page(request, "/admin", "admin.html", True)
@app.get("/api/auth-mode")
def auth_mode(request: Request):
    s = session.get(request.cookies.get("session"))
    return {"sso": S.SSO_ENABLED, "user": (s or {}).get("user")}
V = [Depends(session.require_viewer)]
@app.get("/api/public/stats", dependencies=V)
def api_pub(): return pub_stats()
def mjpeg(attr):
    async def gen():
        last = None
        while True:
            j = getattr(pipeline, attr)
            if j is not None and j is not last:
                last = j; yield b"--f\r\nContent-Type: image/jpeg\r\n\r\n" + j + b"\r\n"
            await asyncio.sleep(0.05)
    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=f")
@app.get("/stream/public", dependencies=V)
def sp(): return mjpeg("jpg_public")
@app.get("/stream/admin", dependencies=[Depends(session.require_admin)])
def sa(): return mjpeg("jpg_admin")
@app.websocket("/ws/public")
async def ws_pub(ws: WebSocket):
    if S.SSO_ENABLED and not session.valid(ws.cookies.get("session")): await ws.close(code=4401); return
    await ws.accept()
    try:
        while True: await ws.send_json(pub_stats()); await asyncio.sleep(1)
    except Exception: pass
@app.websocket("/ws/admin")
async def ws_adm(ws: WebSocket):
    if not session.is_admin(ws.cookies.get("session")): await ws.close(code=4401); return
    await ws.accept()
    try:
        while True: await ws.send_json(pipeline.snapshot()); await asyncio.sleep(1)
    except Exception: pass
class Login(BaseModel): username: str; password: str
@app.post("/api/login")
def login(b: Login, resp: Response):
    if S.SSO_ENABLED: raise HTTPException(400, "Login lewat web utama (SSO)")
    if not db.check_user(b.username, b.password): raise HTTPException(401, "Username/password salah")
    resp.set_cookie("session", session.create(), httponly=True, samesite="lax"); return {"ok": True}
@app.post("/api/logout")
def logout(request: Request, resp: Response):
    session.drop(request.cookies.get("session")); resp.delete_cookie("session")
    nxt = (S.MAIN_WEB_LOGOUT_URL or session.login_redirect_url(request, "/admin")) if S.SSO_ENABLED else "/admin"
    return {"ok": True, "redirect": nxt}
A = [Depends(session.require_admin)]
@app.get("/api/admin/stats", dependencies=A)
def a_stats(): return pipeline.snapshot()
@app.get("/api/admin/history", dependencies=A)
def a_hist(start: int = None, end: int = None): return {"minutes": db.history(start, end), "sessions": db.sessions(20)}
@app.post("/api/admin/control/{action}", dependencies=A)
def a_ctl(action: str):
    if action == "start": pipeline.start()
    elif action == "stop": pipeline.stop()
    else: raise HTTPException(400, "action: start|stop")
    return pipeline.snapshot()
class Src(BaseModel): type: str; value: str
@app.post("/api/admin/source", dependencies=A)
def a_src(b: Src):
    if b.type not in ("mp4", "webcam", "rtsp"): raise HTTPException(400, "type: mp4|webcam|rtsp")
    c = config.load(); c["source"] = b.dict(); config.save(c)
    was = pipeline.running; pipeline.stop()
    if was: pipeline.start()
    return c["source"]
@app.post("/api/admin/upload", dependencies=A)
def a_up(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".mp4"): raise HTTPException(400, "Hanya .mp4")
    dst = config.ROOT / "videos" / file.filename.replace("/", "_").replace("\\", "_")
    with open(dst, "wb") as f: shutil.copyfileobj(file.file, f)
    c = config.load(); c["source"] = {"type": "mp4", "value": f"videos/{dst.name}"}; config.save(c); return c["source"]

# ------------------------------------------------------------------ API untuk backend utama (header X-Pin)
P = [Depends(session.require_pin)]
@app.get("/api/v1/health")
def v1_health(): return {"ok": True, "service": S.SERVICE_ID, "database": "firestore" if S.USE_FIRESTORE else "sqlite", "sso": S.SSO_ENABLED}
@app.get("/api/v1/status", dependencies=P)
def v1_status():
    s = pipeline.snapshot()
    return {"service": S.SERVICE_ID, "room_id": S.ROOM_ID or None, **{k: s[k] for k in
            ("status", "error", "total", "counts", "pct", "avg_front_per_minute", "focus_minutes", "session_minutes")}}
@app.get("/api/v1/minutes", dependencies=P)
def v1_minutes(start: int = None, end: int = None, limit: int = 1440):
    return {"service": S.SERVICE_ID, "items": db.history(start, end, min(max(limit, 1), 5000))}
@app.get("/api/v1/sessions", dependencies=P)
def v1_sessions(limit: int = 50): return {"service": S.SERVICE_ID, "items": db.sessions(min(max(limit, 1), 500))}
@app.get("/api/v1/summary", dependencies=P)
def v1_summary(start: int = None, end: int = None):
    rows = db.history(start, end, 5000); thr = config.load().get("focus_min_pct", 50)
    valid = [r for r in rows if r.get("avg_total", 0) > 0]
    avg = lambda k, rs: round(sum(r.get(k, 0) for r in rs) / len(rs), 2) if rs else None
    return {"service": S.SERVICE_ID, "room_id": S.ROOM_ID or None, "start": start, "end": end,
            "minutes_total": len(rows), "focus_minutes": sum(1 for r in valid if r.get("pct_depan", 0) >= thr),
            "focus_threshold_pct": thr, "avg_students": avg("avg_total", rows), "avg_front": avg("avg_front", rows),
            "avg_pct": {k: avg(f"pct_{k}", valid) for k in db.CATS}}

app.mount("/static", StaticFiles(directory=FE), name="static")
