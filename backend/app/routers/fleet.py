"""Fleet status from Sight Watch VMS (the mini PC fleet manager), for the Fleet page.

The platform server calls the Sight Watch VMS API with its own read-only key, so browsers never see it:
  WATCHER_URL    e.g. https://sw-fleet-mgmt.tail3a6d45.ts.net (or http://127.0.0.1:8766 on the same server)
  WATCHER_TOKEN  an app token (fwa_...) of a read-only Sight Watch VMS account (role technician, sites *)
Only admins, IT and managers see it.
"""
import json
import os
import ssl
import time
import urllib.request

from fastapi import APIRouter, Depends, HTTPException

from ..auth import require_manager

router = APIRouter(prefix="/api/fleet", tags=["fleet"])
WATCHER_URL = os.getenv("WATCHER_URL", "").rstrip("/")
WATCHER_TOKEN = os.getenv("WATCHER_TOKEN", "")
_cache = {"at": 0.0, "data": None}


def _get(path):
    req = urllib.request.Request(WATCHER_URL + path, headers={"Authorization": "Bearer " + WATCHER_TOKEN})
    with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as r:
        return json.loads(r.read())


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
