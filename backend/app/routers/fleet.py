"""Fleet status from Sight Watch VMS (the mini PC fleet manager), for the Fleet page.

The platform server calls the Sight Watch VMS API with its own read-only key, so browsers never see it:
  WATCHER_URL    e.g. https://sw-fleet-mgmt.tail3a6d45.ts.net (or http://127.0.0.1:8766 on the same server)
  WATCHER_TOKEN  an app token (fwa_...) of a read-only Sight Watch VMS account (role technician, sites *)
  WATCHER_PUBLIC_URL  the address people open in a browser, when WATCHER_URL is a local one
Only admins, IT and managers see the Fleet page; every signed-in user gets camera health (the top bar button).
"""
import json
import os
import ssl
import time
import urllib.request
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from ..auth import get_current_user, require_manager

router = APIRouter(prefix="/api/fleet", tags=["fleet"])
WATCHER_URL = os.getenv("WATCHER_URL", "").rstrip("/")
WATCHER_TOKEN = os.getenv("WATCHER_TOKEN", "")
WATCHER_PUBLIC_URL = os.getenv("WATCHER_PUBLIC_URL", "").rstrip("/") or WATCHER_URL  # for links in browsers
_cache = {"at": 0.0, "data": None}
_hcache = {"at": 0.0, "data": None}


def _get(path, raw=False):
    req = urllib.request.Request(WATCHER_URL + path, headers={"Authorization": "Bearer " + WATCHER_TOKEN})
    with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as r:
        return r.read() if raw else json.loads(r.read())


@router.get("", dependencies=[Depends(require_manager)])
def fleet():
    """Boxes (up/down, Frigate version, CPU, cameras, cameras without frames) + camera-health problems."""
    if not (WATCHER_URL and WATCHER_TOKEN):
        return {"configured": False}
    if _cache["data"] and time.time() - _cache["at"] < 20:
        return _cache["data"]
    try:
        status, health, cams = _get("/api/status"), _get("/api/health"), _get("/api/cameras")
    except Exception as e:
        raise HTTPException(502, f"Sight Watch VMS is unreachable: {str(e)[:150]}")
    names = {b["box"]: b.get("site") or b["box"] for b in cams}
    bad = ("offline", "blocked", "blurred", "moved", "partial")
    problems, counts = [], {}
    for box, per in health.items():
        for cam, h in per.items():
            counts[h["status"]] = counts.get(h["status"], 0) + 1
            if h["status"] in bad:
                problems.append({"box": box, "site": names.get(box, box), "camera": cam, "status": h["status"],
                                 "reason": h.get("reason", ""), "since": h.get("since")})
    rtsp = [{"box": b["box"], "site": b.get("site"), "cameras": len(b.get("cameras") or {})} for b in cams if b.get("rtsp")]
    data = {"configured": True, "boxes": status.get("boxes", []), "rtsp_sites": rtsp,
            "health_counts": counts, "problems": sorted(problems, key=lambda p: -(p["since"] or 0))}
    _cache.update(at=time.time(), data=data)
    return data


@router.get("/health", dependencies=[Depends(get_current_user)])
def camera_health():
    """Every camera's picture health: site (the name alerts use), box, camera, status, since, reason, last check."""
    if not (WATCHER_URL and WATCHER_TOKEN):
        return {"configured": False}
    if _hcache["data"] and time.time() - _hcache["at"] < 20:  # every open dashboard polls this
        return _hcache["data"]
    try:
        health = _get("/api/health")
    except Exception as e:
        raise HTTPException(502, f"Sight Watch VMS is unreachable: {str(e)[:150]}")
    cams = [{"box": box, "camera": cam, "site": h.get("site") or box, "status": h.get("status"),
             "since": h.get("since"), "reason": h.get("reason", ""), "checked": h.get("checked")}
            for box, per in health.items() for cam, h in per.items()]
    _hcache.update(at=time.time(), data={"configured": True, "watcher_url": WATCHER_PUBLIC_URL, "cameras": cams})
    return _hcache["data"]


@router.get("/health/{box}/{cam}/{what}.jpg", dependencies=[Depends(get_current_user)])
def camera_health_image(box: str, cam: str, what: str):
    """now = the camera's current picture, ref = what it normally shows, evidence = when the last problem began."""
    path = {"now": "latest.jpg?h=360", "ref": "health/ref.jpg", "evidence": "health/evidence.jpg"}.get(what)
    if not path:
        raise HTTPException(404, "Unknown picture")
    try:
        data = _get(f"/api/box/{quote(box, safe='')}/camera/{quote(cam, safe='')}/{path}", raw=True)
    except Exception:
        raise HTTPException(404, "No picture")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
