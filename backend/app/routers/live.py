"""Live camera viewing.

go2rtc (same streaming engine Frigate uses) runs as a sidecar container with
NO published ports — browsers can never reach it directly. The platform:
  * keeps a Camera registry (alert camera name -> RTSP source),
  * pushes those sources into go2rtc over its REST API,
  * proxies go2rtc's MSE websocket at /api/live/ws behind platform JWT auth,
so operators watch live video through their normal session and RTSP
credentials never leave the server.
"""
import asyncio
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException, WebSocket
from sqlalchemy.orm import Session

from ..auth import ALGORITHM, SECRET_KEY, get_current_user, require_admin
from ..database import SessionLocal, get_db
from ..models import Alert, Camera, User

router = APIRouter(prefix="/api/live", tags=["live"])

GO2RTC = os.getenv("GO2RTC_URL", "http://go2rtc:1984").rstrip("/")


# ------------------------------------------------------------- go2rtc sync
def _g2r(path: str, method: str = "GET") -> bytes:
    req = urllib.request.Request(GO2RTC + path, method=method)
    with urllib.request.urlopen(req, timeout=6) as r:
        return r.read()


def sync_stream(cam: Camera):
    src = urllib.parse.quote(cam.stream_url, safe="")
    _g2r(f"/api/streams?name=cam{cam.id}&src={src}", "PUT")


def remove_stream(cam_id: int):
    try:
        _g2r(f"/api/streams?src=cam{cam_id}", "DELETE")
    except Exception:
        pass


def start_sync_thread():
    """Re-register every enabled camera after startup — go2rtc keeps streams
    in memory only, so a container restart forgets them."""
    def loop():
        for attempt in range(10):
            time.sleep(10)
            db = SessionLocal()
            try:
                cams = db.query(Camera).filter(Camera.enabled == True).all()  # noqa: E712
                for c in cams:
                    sync_stream(c)
                if cams:
                    print(f"[live] {len(cams)} camera stream(s) registered with go2rtc", flush=True)
                return
            except Exception as e:
                if attempt == 9:
                    print(f"[live] go2rtc sync failed after retries: {e}", flush=True)
            finally:
                db.close()
    threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------- auto-registration
# Frigate alerts auto-create their live camera: the restream lives at
# rtsp://<frigate-host>:8554/<raw_camera_key>, but the webhook carries a
# PRETTIFIED name ("...1St Floor Com Elevator" vs raw "...1st_floor_com_
# elevator"), so we fetch each server's real camera list from its API and
# match case/punctuation-insensitively. Disable with LIVE_AUTO_REGISTER=0.
AUTO_LIVE = os.getenv("LIVE_AUTO_REGISTER", "1") == "1"
_frig_cams: dict = {}       # frigate api base -> {"at": ts, "names": [raw keys]}


def _norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _frigate_stream_map(api_base: str) -> dict:
    """camera config key -> go2rtc restream name, per frigate server (cached
    10 min). Prefers a stream named exactly like the camera; otherwise matches
    the camera's source URL against stream producers (credentials ignored) —
    that covers servers whose go2rtc streams use unrelated names."""
    cached = _frig_cams.get(api_base)
    if cached and time.time() - cached["at"] < 600:
        return cached["map"]
    from .webhooks import _frigate_login, _ssl_ctx   # lazy: avoids import cycle
    cookie = _frigate_login(api_base)

    def get(path):
        req = urllib.request.Request(api_base + path)
        if cookie:
            req.add_header("Cookie", cookie)
        with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx()) as r:
            return json.loads(r.read())

    strip = lambda u: re.sub(r"//[^@/]*@", "//", u or "").rstrip("&").lower()
    cameras = get("/api/config").get("cameras", {})
    streams = get("/api/go2rtc/api/streams") or {}
    by_src = {}
    for sname, s in streams.items():
        for p in (s.get("producers") or []):
            by_src[strip(p.get("url", ""))] = sname
    out = {}
    for ckey, ccfg in cameras.items():
        if ckey in streams:                      # stream named after the camera
            out[ckey] = ckey
            continue
        inputs = (ccfg.get("ffmpeg") or {}).get("inputs") or []
        src = strip(inputs[0].get("path", "")) if inputs else ""
        if src and src in by_src:                # same source, different name
            out[ckey] = by_src[src]
    _frig_cams[api_base] = {"at": time.time(), "map": out}
    return out


def _rtsp_base(api_base: str, server_tag: str) -> str:
    """Where this frigate's RTSP restream is reachable. Defaults to the API
    host on port 8554; override per server with FRIGATE_RTSP / FRIGATE_RTSP2 …
    (needed when a site can't expose 8554 itself, e.g. an NVR owns it)."""
    m = re.match(r"[A-Za-z0-9_]{1,20}", (server_tag or "").strip())
    tag = m.group(0) if m else ""
    if tag in ("", "1", "main", "default"):
        tag = ""
    override = os.getenv(f"FRIGATE_RTSP{tag}", "").rstrip("/")
    if override:
        return override
    return f"rtsp://{urllib.parse.urlparse(api_base).hostname}:8554"


def auto_register_camera(alert_camera: str, api_base: str, server_tag: str = ""):
    """Background task after a frigate alert lands: if its camera has no live
    stream registered yet, derive the restream URL and add it."""
    if not (AUTO_LIVE and alert_camera and api_base):
        return
    db = SessionLocal()
    try:
        if db.query(Camera).filter(Camera.name == alert_camera).first():
            return                     # already registered (auto or manual)
        try:
            smap = _frigate_stream_map(api_base)
        except Exception as e:
            print(f"[live] auto-register: stream map fetch failed via {api_base}: {e}", flush=True)
            return
        want = _norm_name(alert_camera)
        ckey = next((k for k in smap if _norm_name(k) == want), None)
        if not ckey:
            print(f"[live] auto-register: no frigate camera/stream matches '{alert_camera}'", flush=True)
            return
        cam = Camera(name=alert_camera,
                     stream_url=f"{_rtsp_base(api_base, server_tag)}/{smap[ckey]}", enabled=True)
        db.add(cam)
        db.commit()
        db.refresh(cam)
        try:
            sync_stream(cam)
        except Exception as e:
            print(f"[live] go2rtc sync failed for '{cam.name}': {e}", flush=True)
        print(f"[live] auto-registered '{cam.name}' -> {cam.stream_url}", flush=True)
    finally:
        db.close()


# ------------------------------------------------------------------- CRUD
def _out(c: Camera, full: bool):
    d = {"id": c.id, "name": c.name, "enabled": c.enabled}
    if full:
        d["stream_url"] = c.stream_url   # RTSP creds: admins only
    return d


@router.get("/cameras")
def list_cameras(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    full = user.role.value in ("admin", "it")
    return [_out(c, full) for c in db.query(Camera).order_by(Camera.name).all()]


@router.get("/camera-names", dependencies=[Depends(require_admin)])
def camera_names(db: Session = Depends(get_db)):
    """Distinct camera strings seen on recent alerts — helps the admin type
    the exact name the matcher needs."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    rows = (db.query(Alert.camera).filter(Alert.created_at > cutoff, Alert.camera != "")
            .distinct().order_by(Alert.camera).all())
    return [r.camera for r in rows]


@router.post("/cameras", dependencies=[Depends(require_admin)])
def add_camera(payload: dict, db: Session = Depends(get_db)):
    name = str(payload.get("name", "")).strip()
    url = str(payload.get("stream_url", "")).strip()
    if not name or not url:
        raise HTTPException(422, "Camera name and stream URL are both required")
    if db.query(Camera).filter(Camera.name == name).first():
        raise HTTPException(409, "A camera with that name already exists")
    cam = Camera(name=name, stream_url=url, enabled=bool(payload.get("enabled", True)))
    db.add(cam)
    db.commit()
    db.refresh(cam)
    try:
        sync_stream(cam)
    except Exception as e:
        print(f"[live] go2rtc sync failed for '{cam.name}': {e}", flush=True)
    return _out(cam, True)


@router.put("/cameras/{cam_id}", dependencies=[Depends(require_admin)])
def update_camera(cam_id: int, payload: dict, db: Session = Depends(get_db)):
    cam = db.get(Camera, cam_id)
    if not cam:
        raise HTTPException(404, "Camera not found")
    if "name" in payload:
        cam.name = str(payload["name"]).strip() or cam.name
    if "stream_url" in payload:
        cam.stream_url = str(payload["stream_url"]).strip() or cam.stream_url
    if "enabled" in payload:
        cam.enabled = bool(payload["enabled"])
    db.commit()
    db.refresh(cam)
    if cam.enabled:
        try:
            sync_stream(cam)
        except Exception as e:
            print(f"[live] go2rtc sync failed for '{cam.name}': {e}", flush=True)
    else:
        remove_stream(cam.id)
    return _out(cam, True)


@router.delete("/cameras/{cam_id}", dependencies=[Depends(require_admin)])
def delete_camera(cam_id: int, db: Session = Depends(get_db)):
    cam = db.get(Camera, cam_id)
    if not cam:
        raise HTTPException(404, "Camera not found")
    db.delete(cam)
    db.commit()
    remove_stream(cam_id)
    return {"deleted": cam_id}


# ------------------------------------------------------- MSE stream proxy
@router.websocket("/ws")
async def live_ws(ws: WebSocket, cam: int, token: str):
    """Bridges the browser to go2rtc's MSE websocket. Browsers can't set an
    Authorization header on a WebSocket, so the JWT rides in ?token=."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        uid = int(payload["sub"])
    except Exception:
        await ws.close(code=4401)
        return
    db = SessionLocal()
    try:
        user = db.get(User, uid)
        camera = db.get(Camera, cam)
        if not (user and user.is_active and camera and camera.enabled):
            await ws.close(code=4404)
            return
        cam_id, stream_url = camera.id, camera.stream_url
    finally:
        db.close()

    # go2rtc forgets runtime streams on restart — make sure this one exists
    try:
        src = urllib.parse.quote(stream_url, safe="")
        _g2r(f"/api/streams?name=cam{cam_id}&src={src}", "PUT")
    except Exception as e:
        print(f"[live] go2rtc unreachable: {e}", flush=True)
        await ws.close(code=4502)
        return

    await ws.accept()
    import websockets   # bundled with uvicorn[standard]
    uri = GO2RTC.replace("http", "ws", 1) + f"/api/ws?src=cam{cam_id}"
    try:
        async with websockets.connect(uri, max_size=None, open_timeout=8) as g2r:

            async def to_go2rtc():
                while True:
                    m = await ws.receive()
                    if m["type"] == "websocket.disconnect":
                        return
                    if m.get("text") is not None:
                        await g2r.send(m["text"])
                    elif m.get("bytes") is not None:
                        await g2r.send(m["bytes"])

            async def to_client():
                async for m in g2r:
                    if isinstance(m, (bytes, bytearray)):
                        await ws.send_bytes(bytes(m))
                    else:
                        await ws.send_text(m)

            done, pending = await asyncio.wait(
                [asyncio.create_task(to_go2rtc()), asyncio.create_task(to_client())],
                return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
    except Exception:
        pass
    finally:
        try:
            await ws.close()
        except Exception:
            pass
