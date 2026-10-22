"""Hyperping uptime integration — "is the site online?".

Hyperping (https://hyperping.com) watches each property's NVR / gateway and
exposes its monitors over a REST API. The platform mirrors those monitors
into `site_monitors` on a background thread and links each one to a Site by
NAME, using the same rule the webhooks use for site matching: case
insensitive, underscores read as spaces. Name a Hyperping monitor after the
site ("10th Street" or "10th_street") and the link forms itself; anything
that doesn't match can be pinned to a site by hand from Settings.

Permissions follow the rest of the platform: admins and IT see everything,
everyone else sees the status of the sites their teams are assigned to — so a
client with access to only their own cameras also sees only their own site
being up or down. Monitor URLs are treated like RTSP credentials in
routers/live.py and are shown to admin/IT only.

The API key lives in the Setting table (pasted in Settings → Hyperping) and
falls back to the HYPERPING_API_KEY environment variable.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from ..auth import get_current_user, require_admin
from ..database import SessionLocal, get_db
from ..models import Role, Site, SiteMonitor, User, team_sites
from .settings_routes import get_setting, put_setting
from .sites import normalize

router = APIRouter(prefix="/api/monitors", tags=["monitors"])

HYPERPING_API = os.getenv("HYPERPING_URL", "https://api.hyperping.io").rstrip("/")
ENV_KEY = os.getenv("HYPERPING_API_KEY", "").strip()
DEFAULT_POLL = int(os.getenv("HYPERPING_POLL_SECONDS", "60"))
MIN_POLL = 30

# Setting keys
K_KEY = "hyperping_api_key"
K_ENABLED = "hyperping_enabled"
K_POLL = "hyperping_poll_seconds"
K_LAST_SYNC = "hyperping_last_sync"
K_LAST_ERROR = "hyperping_last_error"


def utcnow():
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ config
def api_key(db: Session) -> str:
    """Key from the database, or the environment as a fallback."""
    return (get_setting(db, K_KEY, "") or ENV_KEY).strip()


def is_enabled(db: Session) -> bool:
    return get_setting(db, K_ENABLED, "1") == "1" and bool(api_key(db))


def poll_seconds(db: Session) -> int:
    try:
        return max(MIN_POLL, int(get_setting(db, K_POLL, str(DEFAULT_POLL)) or DEFAULT_POLL))
    except ValueError:
        return DEFAULT_POLL


def _hint(key: str) -> str:
    """Never echo the key back — just enough to tell two keys apart."""
    return f"…{key[-4:]}" if len(key) > 4 else ("set" if key else "")


# ------------------------------------------------------------------- fetch
def fetch_monitors(key: str) -> list:
    """GET /v1/monitors. Hyperping returns a bare array; older/other responses
    wrap it in {"monitors": [...]} — accept both."""
    req = urllib.request.Request(f"{HYPERPING_API}/v1/monitors",
                                 headers={"Authorization": f"Bearer {key}",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read() or b"[]")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise HTTPException(502, "Hyperping rejected the API key (401/403). "
                                     "Check the token under Hyperping → project settings → Developers.")
        raise HTTPException(502, f"Hyperping API error {e.code}")
    except Exception as e:
        raise HTTPException(502, f"Could not reach Hyperping: {e}")
    if isinstance(data, dict):
        data = data.get("monitors") or data.get("data") or []
    if not isinstance(data, list):
        raise HTTPException(502, "Unexpected response from Hyperping")
    return data


def _status_of(m: dict) -> str:
    """up | down | paused | unknown — paused monitors report a stale status."""
    if m.get("paused"):
        return "paused"
    s = str(m.get("status") or m.get("state") or "").lower()
    return s if s in ("up", "down") else "unknown"


# -------------------------------------------------------------------- sync
def sync_now(db: Session) -> dict:
    """Pull every monitor, upsert it, and (re)match unpinned ones to sites.
    Raises HTTPException on transport/auth problems so the admin sees why."""
    key = api_key(db)
    if not key:
        raise HTTPException(400, "No Hyperping API key configured")
    rows = fetch_monitors(key)

    sites = {s.slug: s.id for s in db.query(Site).all()}
    existing = {m.uuid: m for m in db.query(SiteMonitor).all()}
    seen, added, changed = set(), 0, 0
    now = utcnow()

    for m in rows:
        uuid = str(m.get("uuid") or m.get("id") or "").strip()
        if not uuid:
            continue
        seen.add(uuid)
        name = str(m.get("name") or "").strip()
        status = _status_of(m)
        mon = existing.get(uuid)
        if not mon:
            mon = SiteMonitor(uuid=uuid, changed_at=now)
            db.add(mon)
            added += 1
        elif mon.status != status:
            mon.changed_at = now
            changed += 1
        mon.name = name
        mon.slug = normalize(name)
        mon.url = str(m.get("url") or "")[:1000]
        mon.protocol = str(m.get("protocol") or "")[:32]
        mon.status = status
        mon.paused = bool(m.get("paused"))
        mon.checked_at = now
        if not mon.pinned:                       # hand-linked monitors are left alone
            mon.site_id = sites.get(mon.slug)

    # monitors deleted in Hyperping disappear here too
    removed = 0
    for uuid, mon in existing.items():
        if uuid not in seen:
            db.delete(mon)
            removed += 1

    db.commit()
    matched = sum(1 for m in db.query(SiteMonitor).all() if m.site_id)
    put_setting(db, K_LAST_SYNC, now.isoformat())
    put_setting(db, K_LAST_ERROR, "")
    return {"monitors": len(seen), "added": added, "removed": removed,
            "status_changes": changed, "matched": matched,
            "unmatched": len(seen) - matched, "synced_at": now.isoformat()}


def start_sync_thread():
    """Poll Hyperping forever. Config is re-read every pass so switching the
    key or the interval in Settings takes effect without a restart."""
    def loop():
        time.sleep(15)          # let startup/seeding settle first
        while True:
            wait = DEFAULT_POLL
            db = SessionLocal()
            try:
                wait = poll_seconds(db)
                if is_enabled(db):
                    sync_now(db)
            except HTTPException as e:
                try:
                    put_setting(db, K_LAST_ERROR, str(e.detail))
                except Exception:
                    pass
                print(f"[hyperping] sync failed: {e.detail}", flush=True)
            except Exception as e:
                print(f"[hyperping] sync failed: {e}", flush=True)
            finally:
                db.close()
            time.sleep(wait)

    threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------------- status for a site
#: worst-first — a site with any monitor down reads as down
_RANK = {"down": 0, "unknown": 1, "paused": 2, "up": 3}


def roll_up(monitors: list) -> str:
    """One status for a site that may have several monitors."""
    if not monitors:
        return "unmonitored"
    return sorted((m.status or "unknown" for m in monitors), key=lambda s: _RANK.get(s, 1))[0]


def _iso(dt):
    """Always emit an offset — sqlite hands back naive datetimes and the
    browser would otherwise read a UTC value as local time."""
    if not dt:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


def _mon_out(m: SiteMonitor, full: bool) -> dict:
    d = {"id": m.id, "name": m.name, "status": m.status or "unknown",
         "paused": bool(m.paused),
         "checked_at": _iso(m.checked_at), "changed_at": _iso(m.changed_at)}
    if full:
        d["uuid"] = m.uuid
        d["url"] = m.url          # endpoint/IP of the property — admin/IT only
        d["protocol"] = m.protocol
        d["pinned"] = bool(m.pinned)
    return d


def visible_site_ids(db: Session, user: User):
    """None = every site (admin/IT); otherwise the user's teams' sites."""
    if user.role in (Role.admin, Role.it):
        return None
    team_ids = user.team_ids
    if not team_ids:
        return set()
    return {row.site_id for row in
            db.query(team_sites.c.site_id).filter(team_sites.c.team_id.in_(team_ids))}


@router.get("")
def site_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Site up/down for everything this user is allowed to see.

    Operators and managers get exactly the sites their teams cover, which is
    the same set the Sites page and the alert queue show them.
    """
    allowed = visible_site_ids(db, user)
    full = user.role in (Role.admin, Role.it)
    sites = db.query(Site).options(joinedload(Site.monitors)).order_by(Site.name).all()
    if allowed is not None:
        sites = [s for s in sites if s.id in allowed]

    out = []
    for s in sites:
        mons = list(s.monitors)
        out.append({"site_id": s.id, "site_name": s.name,
                    "status": roll_up(mons),
                    "monitors": [_mon_out(m, full) for m in
                                 sorted(mons, key=lambda m: m.name)]})
    counts = {}
    for row in out:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {"configured": bool(api_key(db)), "enabled": is_enabled(db),
            "last_sync": get_setting(db, K_LAST_SYNC, "") or None,
            "sites": out, "counts": counts}


@router.get("/sites/{site_id}")
def one_site_status(site_id: int, db: Session = Depends(get_db),
                    user: User = Depends(get_current_user)):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    allowed = visible_site_ids(db, user)
    if allowed is not None and site_id not in allowed:
        raise HTTPException(403, "You don't have access to this site")
    full = user.role in (Role.admin, Role.it)
    mons = sorted(site.monitors, key=lambda m: m.name)
    return {"site_id": site.id, "site_name": site.name, "status": roll_up(mons),
            "monitors": [_mon_out(m, full) for m in mons]}


# ------------------------------------------------------------ admin config
@router.get("/config", dependencies=[Depends(require_admin)])
def read_config(db: Session = Depends(get_db)):
    key = api_key(db)
    total = db.query(SiteMonitor).count()
    matched = db.query(SiteMonitor).filter(SiteMonitor.site_id.isnot(None)).count()
    return {
        "configured": bool(key),
        "from_env": bool(ENV_KEY) and not get_setting(db, K_KEY, ""),
        "key_hint": _hint(key),
        "enabled": get_setting(db, K_ENABLED, "1") == "1",
        "poll_seconds": poll_seconds(db),
        "last_sync": get_setting(db, K_LAST_SYNC, "") or None,
        "last_error": get_setting(db, K_LAST_ERROR, "") or None,
        "monitors": total,
        "matched": matched,
        "unmatched": total - matched,
    }


@router.put("/config", dependencies=[Depends(require_admin)])
def write_config(payload: dict, db: Session = Depends(get_db)):
    """Saves the connection and immediately proves it works by syncing once.
    Send api_key="" to forget a stored key (the env var, if any, takes over)."""
    if "api_key" in payload:
        put_setting(db, K_KEY, str(payload["api_key"]).strip())
    if "enabled" in payload:
        put_setting(db, K_ENABLED, "1" if payload["enabled"] else "0")
    if "poll_seconds" in payload:
        try:
            put_setting(db, K_POLL, str(max(MIN_POLL, int(payload["poll_seconds"]))))
        except (TypeError, ValueError):
            raise HTTPException(422, "Poll interval must be a number of seconds")
    result = None
    if is_enabled(db):
        try:
            result = sync_now(db)
        except HTTPException as e:
            put_setting(db, K_LAST_ERROR, str(e.detail))
            raise
    cfg = read_config(db)
    cfg["sync"] = result
    return cfg


@router.post("/sync", dependencies=[Depends(require_admin)])
def force_sync(db: Session = Depends(get_db)):
    try:
        return sync_now(db)
    except HTTPException as e:
        put_setting(db, K_LAST_ERROR, str(e.detail))
        raise


@router.get("/list")
def list_monitors(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Every mirrored monitor, matched or not — the admin mapping table."""
    if user.role not in (Role.admin, Role.it):
        raise HTTPException(403, "You don't have permission for this action")
    mons = db.query(SiteMonitor).options(joinedload(SiteMonitor.site)).order_by(SiteMonitor.name).all()
    return [dict(_mon_out(m, True),
                 site_id=m.site_id,
                 site_name=m.site.name if m.site else None,
                 match_key=m.slug)
            for m in mons]


@router.put("/{mon_id}/link", dependencies=[Depends(require_admin)])
def link_monitor(mon_id: int, payload: dict, db: Session = Depends(get_db)):
    """Pin a monitor to a site by hand, or release it back to name matching.

    {"site_id": 4}    -> pinned to site 4
    {"site_id": null} -> pinned to nothing (an explicit "ignore this monitor")
    {"auto": true}    -> unpinned; the name matcher owns it again
    """
    mon = db.get(SiteMonitor, mon_id)
    if not mon:
        raise HTTPException(404, "Monitor not found")
    if payload.get("auto"):
        mon.pinned = False
        site = db.query(Site).filter(Site.slug == mon.slug).first()
        mon.site_id = site.id if site else None
    else:
        site_id = payload.get("site_id")
        if site_id is not None:
            if not db.get(Site, int(site_id)):
                raise HTTPException(404, "Site not found")
            site_id = int(site_id)
        mon.pinned = True
        mon.site_id = site_id
    db.commit()
    db.refresh(mon)
    return dict(_mon_out(mon, True), site_id=mon.site_id,
                site_name=mon.site.name if mon.site else None, match_key=mon.slug)
