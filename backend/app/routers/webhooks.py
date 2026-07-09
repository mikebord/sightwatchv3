"""Alert ingestion — one endpoint per source:

    POST /api/webhooks/actuate
    POST /api/webhooks/frigate
    POST /api/webhooks/smtp
    POST /api/webhooks/ftp

Site matching: the payload's site name is matched case-insensitively with
underscores read as spaces ("10th_street" matches the site "10th Street").

============================================================================
 EDIT HERE to change what each source sends:
   parse_actuate()  — Actuate payloads
   parse_frigate()  — Frigate payloads
   parse_smtp()     — SMTP relay payloads      <-- adjust to your relay
   parse_ftp()      — FTP watcher payloads     <-- adjust to your watcher
 Each parser receives the raw payload dict and returns a normalized dict:
   {site, camera, label, message, images: [urls], clip_url, external_url,
    timestamp (optional epoch/ISO string)}
 Multipart uploads (files "clip" / "snapshot") are handled after parsing
 and never need parser changes.
============================================================================
"""
import json
import os
import re
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from ..database import SessionLocal
from ..models import Alert, AlertSource, Site

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

DATA_DIR = os.getenv("DATA_DIR", "./data")
CLIPS_DIR = os.path.join(DATA_DIR, "clips")
WEBHOOK_TOKEN = os.getenv("WEBHOOK_TOKEN", "")
NY = ZoneInfo("America/New_York")  # schedules always evaluate in New York time (DST-aware)

SAFE_EXT = re.compile(r"^[a-zA-Z0-9]{1,5}$")


def normalize(name: str) -> str:
    return " ".join((name or "").replace("_", " ").lower().split())


def as_image_list(v) -> list[str]:
    """Accepts a list, a JSON-encoded list, or a comma-separated string."""
    if not v:
        return []
    if isinstance(v, list):
        return [str(x) for x in v if x]
    s = str(v).strip()
    if s.startswith("["):
        try:
            return [str(x) for x in json.loads(s) if x]
        except Exception:
            pass
    return [p.strip() for p in s.split(",") if p.strip()]


# ---------------------------------------------------------------------------
# Per-source parsers — edit these to match whatever your sources send.
# ---------------------------------------------------------------------------

def parse_actuate(p: dict) -> dict:
    """Actuate webhook, current production shape:
    { "site_name": "...", "camera_name": "...", "label": "...",
      "scrapping_url": "...", "time": "...", "timestamp": "...",
      "actuate_images": "url1,url2" | ["url1", ...] }"""
    return {
        "site": p.get("site_name") or p.get("site", ""),
        "camera": p.get("camera_name") or p.get("camera", ""),
        "label": p.get("label", ""),
        "message": p.get("message", "") or p.get("time", ""),
        "images": as_image_list(p.get("actuate_images") or p.get("images")),
        "clip_url": p.get("clip_url") or p.get("video_url") or p.get("alert_video", ""),
        "external_url": p.get("scrapping_url") or p.get("alert_url", ""),
        "timestamp": p.get("timestamp") or "",
    }


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes")


def parse_frigate(p: dict) -> dict:
    """Frigate notifier template (as configured in the notifier's webhook):
    { "time":..., "id":..., "site": ZoneList, "url": server url,
      "camera":..., "type": Label, "score":..., "zone": ZoneList,
      "has_clip": "true"/"false", "has_snapshot": "true"/"false",
      "links": { "clip": EventLink, "snapshot": .../snapshot.jpg } }
    The SITE comes from the zone name — name your Frigate zones after the
    site (underscores fine: zone "1378_decatur_st" matches "1378 Decatur St").
    Also still accepts flat payloads and native {"after": {...}} events."""
    after = p.get("after") if isinstance(p.get("after"), dict) else {}
    links = p.get("links") if isinstance(p.get("links"), dict) else {}

    camera = p.get("camera") or p.get("camera_name") or after.get("camera", "")
    site = p.get("site") or p.get("site_name", "")
    if site and "," in str(site):                 # ZoneList can hold several zones
        site = str(site).split(",")[0].strip()
    if not site and "__" in camera:               # fallback: camera named site__camera
        site, camera = camera.split("__", 1)

    label = p.get("type") or p.get("label") or after.get("label", "")
    score = p.get("score", "")
    zone = p.get("zone", "")
    parts = [f"Frigate detected {label}" if label else "Frigate event"]
    if score not in ("", None):
        parts.append(f"score {score}")
    if zone:
        parts.append(f"zone {zone}")
    if p.get("id"):
        parts.append(f"event {p['id']}")

    images, clip_url = [], ""
    if links.get("snapshot") and (_truthy(p.get("has_snapshot", "true"))):
        images = [links["snapshot"]]
    if links.get("clip") and _truthy(p.get("has_clip", "false")):
        clip_url = links["clip"]

    return {
        "site": site,
        "camera": camera,
        "label": label,
        "message": p.get("message", "") or " · ".join(parts),
        "images": images or as_image_list(p.get("images") or p.get("snapshot_url")),
        "clip_url": clip_url or p.get("clip_url") or p.get("video_url", ""),
        "external_url": p.get("url") or p.get("event_url", ""),
        "timestamp": p.get("timestamp") or p.get("time") or after.get("start_time") or "",
        "frigate_event": str(p.get("id") or ""),
        "frigate_has_clip": _truthy(p.get("has_clip", "false")),
        "frigate_has_snapshot": _truthy(p.get("has_snapshot", "true")),
    }


def parse_smtp(p: dict) -> dict:
    """SMTP relay payload. ADJUST the field names below to whatever your
    mail-to-webhook bridge produces. SMTP alerts never carry video."""
    return {
        "site": p.get("site") or p.get("site_name", ""),
        "camera": p.get("camera") or p.get("camera_name", ""),
        "label": p.get("label", ""),
        "message": p.get("message") or p.get("subject") or p.get("body", ""),
        "images": as_image_list(p.get("images") or p.get("snapshot_url") or p.get("attachments")),
        "clip_url": "",          # SMTP/FTP sources never carry a clip
        "external_url": "",
        "timestamp": p.get("timestamp") or "",
    }


def parse_ftp(p: dict) -> dict:
    """FTP watcher payload. ADJUST like parse_smtp for your watcher."""
    return {
        "site": p.get("site") or p.get("site_name", ""),
        "camera": p.get("camera") or p.get("camera_name", ""),
        "label": p.get("label", ""),
        "message": p.get("message") or p.get("filename", ""),
        "images": as_image_list(p.get("images") or p.get("snapshot_url") or p.get("file_url")),
        "clip_url": "",
        "external_url": "",
        "timestamp": p.get("timestamp") or "",
    }


PARSERS = {"actuate": parse_actuate, "frigate": parse_frigate,
           "smtp": parse_smtp, "ftp": parse_ftp}


# ---------------------------------------------------------------------------
# Frigate media download. Frigate protects its API with a login, so browsers
# can't open snapshot/clip links directly. When FRIGATE_URL is set, the
# backend logs in with FRIGATE_USER / FRIGATE_PASSWORD, downloads the
# snapshot (and clip, when the event has one) right after the webhook lands,
# stores them on the data volume and serves them from /clips — no Frigate
# credentials ever reach the operators.
# ---------------------------------------------------------------------------
import ssl
import urllib.request

FRIGATE_URL = os.getenv("FRIGATE_URL", "").rstrip("/")
FRIGATE_USER = os.getenv("FRIGATE_USER", "")
FRIGATE_PASSWORD = os.getenv("FRIGATE_PASSWORD", "")
FRIGATE_VERIFY_SSL = os.getenv("FRIGATE_VERIFY_SSL", "0") == "1"
_frigate_token = {"cookie": "", "at": 0.0}


def _ssl_ctx():
    if FRIGATE_VERIFY_SSL:
        return ssl.create_default_context()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _frigate_login() -> str:
    """Returns a Cookie header value ('' if no credentials configured)."""
    import time as _time
    if not (FRIGATE_USER and FRIGATE_PASSWORD):
        return ""
    if _frigate_token["cookie"] and _time.time() - _frigate_token["at"] < 3300:
        return _frigate_token["cookie"]
    req = urllib.request.Request(
        f"{FRIGATE_URL}/api/login", method="POST",
        data=json.dumps({"user": FRIGATE_USER, "password": FRIGATE_PASSWORD}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx()) as resp:
        cookies = resp.headers.get_all("Set-Cookie") or []
    jar = "; ".join(c.split(";", 1)[0] for c in cookies if "=" in c)
    _frigate_token.update(cookie=jar, at=_time.time())
    return jar


def _frigate_get(path: str) -> bytes:
    req = urllib.request.Request(f"{FRIGATE_URL}{path}")
    cookie = _frigate_login()
    if cookie:
        req.add_header("Cookie", cookie)
    with urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()) as resp:
        return resp.read()


def fetch_frigate_media(alert_id: int, event_id: str, has_clip: bool, has_snapshot: bool):
    """Runs in the background after the webhook is stored."""
    os.makedirs(CLIPS_DIR, exist_ok=True)
    images, clip_path = [], ""
    if has_snapshot:
        try:
            data = _frigate_get(f"/api/events/{event_id}/snapshot.jpg")
            name = f"frigate_{event_id}.jpg".replace("/", "_")
            with open(os.path.join(CLIPS_DIR, name), "wb") as f:
                f.write(data)
            images.append(f"/clips/{name}")
        except Exception as e:
            print(f"[frigate] snapshot fetch failed for {event_id}: {e}", flush=True)
    if has_clip:
        try:
            data = _frigate_get(f"/api/events/{event_id}/clip.mp4")
            name = f"frigate_{event_id}.mp4".replace("/", "_")
            with open(os.path.join(CLIPS_DIR, name), "wb") as f:
                f.write(data)
            clip_path = f"/clips/{name}"
        except Exception as e:
            print(f"[frigate] clip fetch failed for {event_id}: {e}", flush=True)
    if not images and not clip_path:
        return
    db = SessionLocal()
    try:
        alert = db.get(Alert, alert_id)
        if not alert:
            return
        if images:
            alert.images = json.dumps(images)   # local copies replace the login-walled links
        if clip_path:
            alert.clip_path = clip_path
            alert.clip_url = ""
        db.commit()
    finally:
        db.close()


# ---------------------------------------------------------------------------

def parse_when(ts) -> datetime:
    """Best-effort payload timestamp (epoch seconds/millis or ISO); falls back to now."""
    if ts not in (None, ""):
        try:
            n = float(ts)
            if n > 1e12:
                n /= 1000.0
            return datetime.fromtimestamp(n, tz=timezone.utc)
        except (TypeError, ValueError):
            pass
        try:
            d = datetime.fromisoformat(str(ts))
            return d if d.tzinfo else d.replace(tzinfo=NY)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def within_schedule(site: Site, when_utc: datetime) -> bool:
    """Evaluate the site's weekly grid in America/New_York (handles DST).
    Rows may have 96 cells (15-minute slots) or 24 (hourly, legacy).
    Empty grid = monitored around the clock."""
    if not site.schedule_grid:
        return True
    try:
        grid = json.loads(site.schedule_grid)
    except Exception:
        return True
    ny = when_utc.astimezone(NY)
    row = grid[ny.weekday()]
    idx = ny.hour * 4 + ny.minute // 15 if len(row) == 96 else ny.hour
    return bool(row[idx])


def save_upload(file, kind: str) -> str:
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if not SAFE_EXT.match(ext):
        ext = "bin"
    os.makedirs(CLIPS_DIR, exist_ok=True)
    name = f"{kind}_{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(CLIPS_DIR, name), "wb") as out:
        out.write(file.file.read())
    return f"/clips/{name}"


@router.post("/{source}")
async def ingest(source: str, request: Request, background: BackgroundTasks):
    if source not in AlertSource.__members__:
        raise HTTPException(404, "Source must be smtp, ftp, actuate or frigate")
    if WEBHOOK_TOKEN:
        supplied = request.query_params.get("token") or request.headers.get("X-Webhook-Token")
        if supplied != WEBHOOK_TOKEN:
            raise HTTPException(401, "Webhook token is missing or wrong")

    payload: dict = {}
    clip_path = ""
    uploaded_images: list[str] = []
    pending_files: list = []
    ctype = request.headers.get("content-type", "")

    if "multipart/form-data" in ctype:
        form = await request.form()
        payload = {k: v for k, v in form.items() if isinstance(v, str)}
        for key, item in form.multi_items():
            if isinstance(item, str):
                continue
            if key == "clip" and source in ("actuate", "frigate"):
                pending_files.append(("clip", item))
            elif key in ("snapshot", "image", "images"):
                pending_files.append(("snap", item))
    else:
        try:
            payload = await request.json()
        except Exception:
            raise HTTPException(422, "Body must be JSON or multipart/form-data")

    norm = PARSERS[source](payload)
    raw_site = str(norm.get("site", ""))
    if not raw_site:
        raise HTTPException(422, "Payload needs a site name (see parser for this source)")

    when = parse_when(norm.get("timestamp"))
    db = SessionLocal()
    try:
        site = db.query(Site).filter(Site.slug == normalize(raw_site)).first()
        # No matching site -> the alert is dropped, not stored.
        if not site:
            return {"dropped": True, "reason": f"no site matches '{raw_site}'"}
        # Outside the site's monitoring schedule (New York time) -> dropped too.
        if not within_schedule(site, when):
            return {"dropped": True, "reason": "outside the site's monitoring schedule",
                    "matched_site": site.name}

        # save uploaded files only for alerts we actually keep
        for kind, item in pending_files:
            if kind == "clip":
                clip_path = save_upload(item, "clip")
            else:
                uploaded_images.append(save_upload(item, "snap"))

        alert = Alert(
            site_id=site.id,
            site_name_raw=raw_site,
            camera=str(norm.get("camera", "")),
            label=str(norm.get("label", "")),
            message=str(norm.get("message", "")),
            source=AlertSource(source),
            clip_path=clip_path,
            clip_url=str(norm.get("clip_url", "") or ""),
            images=json.dumps(as_image_list(norm.get("images")) + uploaded_images),
            external_url=str(norm.get("external_url", "") or ""),
            within_schedule=True,
            created_at=when,
        )
        db.add(alert)
        db.commit()
        db.refresh(alert)
        if source == "frigate" and FRIGATE_URL and norm.get("frigate_event"):
            background.add_task(fetch_frigate_media, alert.id, norm["frigate_event"],
                                bool(norm.get("frigate_has_clip")),
                                bool(norm.get("frigate_has_snapshot", True)))
        return {"id": alert.id, "matched_site": site.name, "within_schedule": True}
    finally:
        db.close()
