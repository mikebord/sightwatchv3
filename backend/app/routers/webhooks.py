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
import base64
import json
import os
import re
import subprocess
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from .. import events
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


def loose(name: str) -> str:
    """Match-only form: drop punctuation/special characters (parentheses,
    dashes, etc.) and collapse whitespace, so a site saved as
    "130 Elm St (Daytime III)" still matches even if the payload sends
    slightly different punctuation or full-width parentheses."""
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (name or "").replace("_", " ").lower()).split())


def find_site(db, raw_site: str):
    """Exact slug match first, then a punctuation-insensitive fallback."""
    site = db.query(Site).filter(Site.slug == normalize(raw_site)).first()
    if site:
        return site
    target = loose(raw_site)
    if not target:
        return None
    for cand in db.query(Site).all():
        if loose(cand.slug) == target or loose(cand.name) == target:
            return cand
    return None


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
    
def parse_deepstream(p: dict) -> dict:
    """DeepStream slip-and-fall pipeline. Multipart form: string fields below +
    the evidence frames as files under "images" (stored as /clips/snap_*.jpg)."""
    return {
        "site": p.get("site", ""),
        "camera": p.get("camera", ""),
        "label": p.get("label", "") or "Slip and fall",
        "message": p.get("message", ""),
        "images": [],
        "clip_url": "",
        "external_url": "",
        "timestamp": p.get("timestamp") or "",
    }

def parse_watcher(p: dict) -> dict:
    """Sight Watch VMS (mini PC fleet manager) events, JSON:
    {"type": "camera_health"|"tailgating"|..., "event": "problem"|"recovered", "status": "blocked",
     "label": "Camera blocked", "site": <site name = the camera's site zone>, "box", "camera",
     "message", "time": epoch seconds, "snapshot_base64": JPEG base64 (optional)}"""
    return {
        "site": str(p.get("site", "")).split(",")[0].strip(),   # a box serving two sites lists both
        "camera": p.get("camera", ""),
        "label": p.get("label", "") or str(p.get("type", "")).replace("_", " ").capitalize(),
        "message": p.get("message", ""),
        "images": [p["snapshot_base64"]] if p.get("snapshot_base64") else [],
        "clip_url": p.get("clip_url", ""),
        "external_url": p.get("link", ""),
        "timestamp": p.get("time") or "",
    }


PARSERS = {"actuate": parse_actuate, "frigate": parse_frigate,
           "smtp": parse_smtp, "ftp": parse_ftp, "deepstream": parse_deepstream, "watcher": parse_watcher}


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
_frigate_tokens: dict = {}   # base url -> {"cookie", "at"} (one login per server)


def frigate_base(server: str) -> str:
    """Which Frigate server an alert came from. The default webhook URL uses
    FRIGATE_URL; extra servers add ?server=2 (3, 4, …) to their webhook URL
    and get their base from FRIGATE_URL2 / FRIGATE_URL3 / …  All servers
    share FRIGATE_USER / FRIGATE_PASSWORD."""
    s = (server or "").strip()
    # tolerate trailing junk like "2?" from a mistyped webhook URL
    m = re.match(r"[A-Za-z0-9_]{1,20}", s)
    s = m.group(0) if m else ""
    if not s or s in ("1", "main", "default"):
        return FRIGATE_URL
    return os.getenv(f"FRIGATE_URL{s}", "").rstrip("/")


def _ssl_ctx():
    if FRIGATE_VERIFY_SSL:
        return ssl.create_default_context()
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _frigate_login(base: str) -> str:
    """Returns a Cookie header value ('' if no credentials configured)."""
    import time as _time
    if not (FRIGATE_USER and FRIGATE_PASSWORD):
        return ""
    tok = _frigate_tokens.setdefault(base, {"cookie": "", "at": 0.0})
    if tok["cookie"] and _time.time() - tok["at"] < 3300:
        return tok["cookie"]
    req = urllib.request.Request(
        f"{base}/api/login", method="POST",
        data=json.dumps({"user": FRIGATE_USER, "password": FRIGATE_PASSWORD}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15, context=_ssl_ctx()) as resp:
        cookies = resp.headers.get_all("Set-Cookie") or []
    jar = "; ".join(c.split(";", 1)[0] for c in cookies if "=" in c)
    tok.update(cookie=jar, at=_time.time())
    return jar


def _frigate_get(base: str, path: str) -> bytes:
    req = urllib.request.Request(f"{base}{path}")
    cookie = _frigate_login(base)
    if cookie:
        req.add_header("Cookie", cookie)
    with urllib.request.urlopen(req, timeout=60, context=_ssl_ctx()) as resp:
        return resp.read()


def ensure_playable_clip(disk_path: str):
    """Windows browsers can't decode HEVC (H.265) — cameras that record it
    would produce clips that only play on some machines. Transcode anything
    that isn't already H.264. No-op if ffmpeg is missing or codec is fine."""
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "quiet", "-select_streams", "v:0",
             "-show_entries", "stream=codec_name", "-of", "csv=p=0", disk_path],
            capture_output=True, text=True, timeout=30)
        codec = (probe.stdout or "").strip().lower()
        if not codec or codec == "h264":
            return
        tmp = disk_path + ".tmp.mp4"
        res = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", disk_path,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart",
             "-c:a", "aac", "-b:a", "96k", tmp],
            capture_output=True, text=True, timeout=300)
        if res.returncode == 0 and os.path.getsize(tmp) > 0:
            os.replace(tmp, disk_path)
            print(f"[media] transcoded {os.path.basename(disk_path)} {codec} -> h264", flush=True)
        else:
            print(f"[media] transcode failed for {os.path.basename(disk_path)}: "
                  f"{(res.stderr or '')[:200]}", flush=True)
            if os.path.exists(tmp):
                os.remove(tmp)
    except FileNotFoundError:
        pass   # no ffmpeg in this environment — serve the original
    except Exception as e:
        print(f"[media] transcode error for {os.path.basename(disk_path)}: {e}", flush=True)


def fetch_frigate_media(alert_id: int, event_id: str, has_clip: bool, has_snapshot: bool,
                        base: str = ""):
    """Runs in the background after the webhook is stored."""
    import time as _time
    base = base or FRIGATE_URL
    os.makedirs(CLIPS_DIR, exist_ok=True)

    def commit(images=None, clip=None):
        db = SessionLocal()
        try:
            alert = db.get(Alert, alert_id)
            if not alert:
                return
            if images:
                alert.images = json.dumps(images)   # local copies replace the login-walled links
            if clip:
                alert.clip_path = clip
                alert.clip_url = ""
            alert.media_at = datetime.now(timezone.utc)
            db.commit()
            events.bump()
        finally:
            db.close()

    if has_snapshot:
        try:
            data = _frigate_get(base, f"/api/events/{event_id}/snapshot.jpg")
            name = f"frigate_{event_id}.jpg".replace("/", "_")
            with open(os.path.join(CLIPS_DIR, name), "wb") as f:
                f.write(data)
            commit(images=[f"/clips/{name}"])   # snapshot shows right away
        except Exception as e:
            print(f"[frigate] snapshot fetch failed for {event_id} via {base}: {e}", flush=True)

    # The clip only exists AFTER the event ends — the webhook fires mid-event,
    # so its has_clip flag is usually still false. Ignore the flag and poll the
    # event until Frigate reports the finalized clip (or ~4 minutes pass).
    misses = 0
    deadline = _time.time() + 240
    while _time.time() < deadline:
        try:
            info = json.loads(_frigate_get(base, f"/api/events/{event_id}"))
            misses = 0
        except Exception as e:
            misses += 1
            if misses >= 3:
                print(f"[frigate] event lookup failed for {event_id} via {base}: {e}", flush=True)
                return
            info = {}
        if info.get("has_clip") and info.get("end_time"):
            try:
                data = _frigate_get(base, f"/api/events/{event_id}/clip.mp4")
                name = f"frigate_{event_id}.mp4".replace("/", "_")
                with open(os.path.join(CLIPS_DIR, name), "wb") as f:
                    f.write(data)
                ensure_playable_clip(os.path.join(CLIPS_DIR, name))
                commit(clip=f"/clips/{name}")
                print(f"[frigate] clip stored for {event_id}", flush=True)
            except Exception as e:
                print(f"[frigate] clip fetch failed for {event_id} via {base}: {e}", flush=True)
            return
        if info.get("end_time") and not info.get("has_clip"):
            print(f"[frigate] event {event_id} ended with no clip", flush=True)
            return
        _time.sleep(8)
    print(f"[frigate] gave up waiting for clip of {event_id}", flush=True)


# ---------------------------------------------------------------------------
# Actuate media scrape. The webhook only inlines ONE snapshot, but the
# scrapping_url points at Actuate's alert page which loads every enriched
# frame (and the clip) from their vid-analyzer API. Right after an event the
# API hands out a token with auth=temp — no password needed; for older alerts
# set ACTUATE_PASSWORD in the environment as a fallback. Presigned S3 links
# expire, so frames are downloaded to the data volume and served from /clips.
# ---------------------------------------------------------------------------
from urllib.parse import parse_qs, quote, urlparse

ACTUATE_API = "https://vid-analyzer-api.actuateui.net"
ACTUATE_PASSWORD = os.getenv("ACTUATE_PASSWORD", "")
ACTUATE_MAX_FRAMES = int(os.getenv("ACTUATE_MAX_FRAMES", "40"))
_ACTUATE_HEADERS = {
    # the API's WAF rejects non-browser requests, so look like the Actuate UI
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Origin": "https://www.actuateui.net",
    "Referer": "https://www.actuateui.net/",
    "Accept": "application/json, text/plain, */*",
}


def _actuate_req(path_qs: str, body: dict | None = None):
    req = urllib.request.Request(ACTUATE_API + path_qs, headers=dict(_ACTUATE_HEADERS),
                                 method="POST" if body is not None else "GET")
    if body is not None:
        req.add_header("Content-Type", "application/json")
        req.data = json.dumps(body).encode()
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode())


def _actuate_token(custcam_id: str, s3_folder: str) -> str:
    try:
        d = _actuate_req(f"/enrichedframev3?auth=temp&s3_folder={quote(s3_folder)}&custcam_id={quote(custcam_id)}")
        tok = d.get("token") if isinstance(d, dict) else ""
        if tok and tok != "error":
            return tok
    except Exception as e:
        print(f"[actuate] temp auth failed: {e}", flush=True)
    if ACTUATE_PASSWORD:
        try:
            d = _actuate_req("/enrichedframev3", body={
                "custcam_id": custcam_id, "s3_folder": s3_folder, "password": ACTUATE_PASSWORD})
            tok = d.get("token") if isinstance(d, dict) else ""
            if tok and tok not in ("error", "incorrect password"):
                return tok
            print("[actuate] password auth rejected", flush=True)
        except Exception as e:
            print(f"[actuate] password auth failed: {e}", flush=True)
    return ""


def _download(url: str, name: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _ACTUATE_HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    os.makedirs(CLIPS_DIR, exist_ok=True)
    with open(os.path.join(CLIPS_DIR, name), "wb") as f:
        f.write(data)
    return f"/clips/{name}"


def fetch_actuate_media(alert_id: int, external_url: str):
    """Background task: pull every enriched frame + the clip for an Actuate
    alert and swap the single inline snapshot for the full set."""
    import time as _time
    qs = parse_qs(urlparse(external_url).query)
    custcam_id = (qs.get("custcam_id") or [""])[0]
    s3_folder = (qs.get("s3_folder") or [""])[0]
    alert_label = (qs.get("alert_label") or [""])[0]
    if not custcam_id or not s3_folder:
        return
    token = _actuate_token(custcam_id, s3_folder)
    if not token:
        print(f"[actuate] media scrape skipped for alert #{alert_id} — no token "
              "(temp window passed; set ACTUATE_PASSWORD to scrape older alerts)", flush=True)
        return

    frames_qs = (f"/enrichedframev3?custcam_id={quote(custcam_id)}&s3_folder={quote(s3_folder)}"
                 f"&token={quote(token)}&alert_label={quote(alert_label)}")

    # keep the inline detection snapshot (the frame that TRIGGERED the alert)
    # as images[0] — the dashboard shows it next to the scraped sequence
    trigger = []
    db0 = SessionLocal()
    try:
        a0 = db0.get(Alert, alert_id)
        if a0:
            try:
                current = json.loads(a0.images or "[]")
                if current and str(current[0]).startswith("/clips/"):
                    trigger = [current[0]]
            except Exception:
                pass
    finally:
        db0.close()

    def commit(images=None, clip=None):
        db = SessionLocal()
        try:
            alert = db.get(Alert, alert_id)
            if not alert:
                return
            if images:
                alert.images = json.dumps(trigger + images)   # trigger frame first, then the burst
            if clip and not alert.clip_path:
                alert.clip_path = clip
                alert.clip_url = ""
            alert.media_at = datetime.now(timezone.utc)
            db.commit()
            events.bump()
        finally:
            db.close()

    # Frames land in S3 over several seconds and Actuate renders the clip out
    # of them afterwards. Poll fast (2s), download each NEW frame as it shows
    # up and commit right away so the dashboard fills in live; keep checking
    # for the clip the whole window since it appears last.
    images, seen, stable, clip_path = [], 0, 0, ""
    deadline = _time.time() + 120
    tick = 0
    while _time.time() < deadline:
        try:
            d = _actuate_req(frames_qs)
        except Exception as e:
            print(f"[actuate] frame fetch failed for alert #{alert_id}: {e}", flush=True)
            break
        frames = sorted((f for f in d if isinstance(f, dict)),
                        key=lambda f: f.get("approx_capture_timestamp") or 0)[:ACTUATE_MAX_FRAMES] \
            if isinstance(d, list) else []
        if len(frames) > seen:
            for i, fr in enumerate(frames[seen:], start=seen):
                url = fr.get("s3_presigned_url", "")
                if not url:
                    continue
                try:
                    images.append(_download(url, f"actuate_{alert_id}_{i:03d}.jpg"))
                except Exception as e:
                    print(f"[actuate] frame download failed for alert #{alert_id}: {e}", flush=True)
            seen = len(frames)
            stable = 0
            if images:
                commit(images=images)
        elif frames:
            stable += 1
        if not clip_path and tick % 2 == 0:      # clip check every other pass (~4s)
            try:
                dm = _actuate_req(frames_qs + "&mp4=True")
                if isinstance(dm, list) and dm and isinstance(dm[0], dict) and dm[0].get("s3_presigned_url"):
                    clip_path = _download(dm[0]["s3_presigned_url"], f"actuate_{alert_id}.mp4")
                    ensure_playable_clip(os.path.join(CLIPS_DIR, f"actuate_{alert_id}.mp4"))
                    commit(clip=clip_path)
                    print(f"[actuate] clip stored for alert #{alert_id}", flush=True)
            except Exception as e:
                print(f"[actuate] clip fetch failed for alert #{alert_id}: {e}", flush=True)
        # done once the clip is in and frames stopped growing; without a clip
        # keep watching until ~30s of no new frames, then give up on it
        if stable >= 2 and (clip_path or stable >= 15):
            break
        tick += 1
        _time.sleep(2)

    if not images and not clip_path:
        print(f"[actuate] no media scraped for alert #{alert_id}", flush=True)
        return
    print(f"[actuate] scraped {len(images)} frame(s)"
          f"{' + clip' if clip_path else ''} for alert #{alert_id}", flush=True)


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
            # A timestamp without an offset is machine-generated UTC (Actuate,
            # for one, sends "2026-07-13 17:42:29" meaning 17:42 UTC). Treating
            # it as UTC keeps schedule checks and the ET display correct.
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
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


_B64_RE = re.compile(r"^[A-Za-z0-9+/=\s]+$")
_MAGIC = {"iVBOR": ("png", "png"), "R0lGOD": ("gif", "gif"), "UklGR": ("webp", "webp")}


def save_encoded_image(s: str):
    """Actuate (and some SMTP relays) inline the snapshot as base64 rather
    than a URL — e.g. actuate_images = "/9j/4AAQSkZJRg...". Decode a data:
    URI or a raw base64 blob to a file under /clips and return its served
    path. Returns None for normal URLs/paths, which are left untouched."""
    raw = (s or "").strip()
    if not raw:
        return None
    b64, ext = None, "jpg"
    if raw.startswith("data:"):
        head, _, tail = raw.partition(",")
        if ";base64" not in head or not tail:
            return None
        b64 = tail
        mime = head[5:].split(";", 1)[0]
        ext = {"image/png": "png", "image/gif": "gif", "image/webp": "webp"}.get(mime, "jpg")
    elif "://" not in raw and len(raw) > 256 and _B64_RE.match(raw):
        b64 = raw                                   # raw base64 with no data: prefix
        for prefix, (_, e) in _MAGIC.items():
            if raw.startswith(prefix):
                ext = e
                break
    if not b64:
        return None
    try:
        data = base64.b64decode(b64, validate=False)
    except Exception:
        return None
    if not data:
        return None
    os.makedirs(CLIPS_DIR, exist_ok=True)
    name = f"snap_{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(CLIPS_DIR, name), "wb") as out:
        out.write(data)
    return f"/clips/{name}"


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
        raise HTTPException(404, "Source must be smtp, ftp, actuate, frigate, deepstream or watcher")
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
        site = find_site(db, raw_site)
        # No matching site -> the alert is dropped, not stored.
        if not site:
            print(f"[{source}] DROPPED — no site matches '{raw_site}'", flush=True)
            return {"dropped": True, "reason": f"no site matches '{raw_site}'"}
        # Outside the site's monitoring schedule (New York time) -> dropped too.
        if not within_schedule(site, when):
            print(f"[{source}] DROPPED — '{site.name}' not monitored at "
                  f"{when.astimezone(NY):%a %Y-%m-%d %H:%M %Z}", flush=True)
            return {"dropped": True, "reason": "outside the site's monitoring schedule",
                    "matched_site": site.name}

        # save uploaded files only for alerts we actually keep
        for kind, item in pending_files:
            if kind == "clip":
                clip_path = save_upload(item, "clip")
                ensure_playable_clip(os.path.join(CLIPS_DIR, os.path.basename(clip_path)))
            else:
                uploaded_images.append(save_upload(item, "snap"))

        # inline base64 snapshots (Actuate) become local files; URLs pass through
        payload_images = [save_encoded_image(img) or img for img in as_image_list(norm.get("images"))]

        alert = Alert(
            site_id=site.id,
            site_name_raw=raw_site,
            camera=str(norm.get("camera", "")),
            label=str(norm.get("label", "")),
            message=str(norm.get("message", "")),
            source=AlertSource(source),
            clip_path=clip_path,
            clip_url=str(norm.get("clip_url", "") or ""),
            images=json.dumps(payload_images + uploaded_images),
            external_url=str(norm.get("external_url", "") or ""),
            within_schedule=True,
            created_at=when,
            received_at=datetime.now(timezone.utc),
        )
        db.add(alert)
        db.commit()
        db.refresh(alert)
        events.bump()   # wake connected dashboards immediately
        print(f"[{source}] stored alert #{alert.id} for '{site.name}' "
              f"({len(payload_images + uploaded_images)} image(s))", flush=True)
        if source == "frigate" and norm.get("frigate_event"):
            fbase = frigate_base(request.query_params.get("server", ""))
            if fbase:
                background.add_task(fetch_frigate_media, alert.id, norm["frigate_event"],
                                    bool(norm.get("frigate_has_clip")),
                                    bool(norm.get("frigate_has_snapshot", True)), fbase)
                from .live import auto_register_camera   # lazy: avoids import cycle
                background.add_task(auto_register_camera, alert.camera, fbase,
                                    request.query_params.get("server", ""))
            else:
                print(f"[frigate] media fetch skipped for alert #{alert.id} — no FRIGATE_URL "
                      f"configured for server '{request.query_params.get('server', '')}'", flush=True)
        if source == "actuate" and "actuateui.net" in str(norm.get("external_url", "")):
            background.add_task(fetch_actuate_media, alert.id, str(norm["external_url"]))
        return {"id": alert.id, "matched_site": site.name, "within_schedule": True}
    finally:
        db.close()
