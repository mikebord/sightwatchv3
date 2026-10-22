import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import Integer, cast, func, or_
from sqlalchemy.orm import Session, joinedload

from .. import events
from ..auth import ALGORITHM, SECRET_KEY, get_current_user
from ..database import SessionLocal, get_db
from ..models import Alert, AlertSource, AlertStatus, Role, Site, User, team_sites
from ..schemas import AlertOut, AlertStatusIn

router = APIRouter(prefix="/api/alerts", tags=["alerts"])

PAGE_SIZE = 25
ET = ZoneInfo("America/New_York")


def scoped(db: Session, user: User):
    q = db.query(Alert).options(joinedload(Alert.site), joinedload(Alert.handled_by))
    if user.role not in (Role.admin, Role.it):
        team_ids = user.team_ids
        if not team_ids:
            return q.filter(Alert.id < 0)
        site_ids = [row.site_id for row in
                    db.query(team_sites.c.site_id).filter(team_sites.c.team_id.in_(team_ids))]
        q = q.filter(Alert.site_id.in_(site_ids))
    return q


def _et_day_to_utc(day: str) -> datetime:
    """Parse a 'YYYY-MM-DD' calendar day in New York time to a UTC datetime."""
    return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=ET).astimezone(timezone.utc)


@router.get("", response_model=dict)
def list_alerts(
    status: str = Query("new", description="new | resolved | incident | out_of_zone | false_alert | not_a_threat | all"),
    site_id: int | None = None,
    source: str | None = Query(None, description="smtp | ftp | actuate | frigate"),
    camera: str | None = None,
    q: str | None = Query(None, description="free-text search across site, camera, message and label"),
    date_from: str | None = Query(None, description="ET calendar day 'YYYY-MM-DD' (inclusive)"),
    date_to: str | None = Query(None, description="ET calendar day 'YYYY-MM-DD' (inclusive)"),
    hour_start: int | None = Query(None, ge=0, le=23, description="ET hour-of-day lower bound"),
    hour_end: int | None = Query(None, ge=0, le=23, description="ET hour-of-day upper bound"),
    page: int = 1,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # `base` carries every filter except the status tab, so the tab counts
    # below reflect the active filters (source, camera, search, date, hour).
    base = scoped(db, user)
    if site_id:
        base = base.filter(Alert.site_id == site_id)
    if source:
        if source not in AlertSource.__members__:
            raise HTTPException(422, "Unknown source filter")
        base = base.filter(Alert.source == AlertSource(source))
    if camera:
        base = base.filter(Alert.camera.ilike(f"%{camera}%"))
    if q and q.strip():
        like = f"%{q.strip()}%"
        base = base.outerjoin(Site, Alert.site_id == Site.id).filter(or_(
            Alert.camera.ilike(like), Alert.site_name_raw.ilike(like),
            Alert.message.ilike(like), Alert.label.ilike(like), Site.name.ilike(like)))
    try:
        if date_from:
            base = base.filter(Alert.created_at >= _et_day_to_utc(date_from))
        if date_to:
            base = base.filter(Alert.created_at < _et_day_to_utc(date_to) + timedelta(days=1))
    except ValueError:
        raise HTTPException(422, "Dates must be formatted as YYYY-MM-DD")
    if hour_start is not None or hour_end is not None:
        if db.bind.dialect.name == "postgresql":
            et_hour = func.extract("hour", func.timezone("America/New_York", Alert.created_at))
        else:  # sqlite dev fallback — hour is read from the stored (UTC) value
            et_hour = cast(func.strftime("%H", Alert.created_at), Integer)
        if hour_start is not None and hour_end is not None:
            base = base.filter(et_hour.between(hour_start, hour_end) if hour_start <= hour_end
                               else or_(et_hour >= hour_start, et_hour <= hour_end))
        elif hour_start is not None:
            base = base.filter(et_hour >= hour_start)
        else:
            base = base.filter(et_hour <= hour_end)

    query = base
    if status == "resolved":
        query = query.filter(Alert.status != AlertStatus.new)
    elif status != "all":
        if status not in AlertStatus.__members__:
            raise HTTPException(422, "Unknown status filter")
        query = query.filter(Alert.status == AlertStatus(status))

    total = query.count()
    rows = (query.order_by(Alert.created_at.desc())
            .offset((max(page, 1) - 1) * PAGE_SIZE).limit(PAGE_SIZE).all())
    counts = {
        "new": base.filter(Alert.status == AlertStatus.new).count(),
        "incident": base.filter(Alert.status == AlertStatus.incident).count(),
        "out_of_zone": base.filter(Alert.status == AlertStatus.out_of_zone).count(),
        "false_alert": base.filter(Alert.status == AlertStatus.false_alert).count(),
        "resolved": base.filter(Alert.status != AlertStatus.new).count(),
    }
    return {
        "items": [AlertOut.model_validate(a).model_dump(mode="json") for a in rows],
        "total": total,
        "page": page,
        "pages": max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1),
        "counts": counts,
    }


@router.get("/cameras", response_model=list)
def site_cameras(site_id: int, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    """Distinct camera names that have alerted for a site (team-scoped)."""
    if user.role not in (Role.admin, Role.it):
        team_ids = user.team_ids
        if not team_ids:
            return []
        allowed = [r.site_id for r in
                   db.query(team_sites.c.site_id).filter(team_sites.c.team_id.in_(team_ids))]
        if site_id not in allowed:
            return []
    rows = (db.query(Alert.camera).filter(Alert.site_id == site_id, Alert.camera != "")
            .distinct().order_by(Alert.camera).all())
    return [r.camera for r in rows]


@router.get("/stream")
async def stream(token: str, request: Request):
    """SSE: pings connected dashboards the moment an alert lands or its media
    is scraped, so the UI refreshes instantly instead of waiting for a poll.
    EventSource can't send an Authorization header — the JWT rides in ?token=."""
    db = SessionLocal()
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user = db.get(User, int(payload["sub"]))
        if not user or not user.is_active:
            raise ValueError
    except Exception:
        raise HTTPException(401, "Invalid or expired session")
    finally:
        db.close()   # nothing DB-side is held while the stream is open

    async def gen():
        last = events.STATE["seq"]
        idle = 0.0
        yield "retry: 3000\n\n"
        while True:
            if await request.is_disconnected():
                return
            if events.STATE["seq"] != last:
                last = events.STATE["seq"]
                idle = 0.0
                yield f"data: {last}\n\n"
            else:
                idle += 0.4
                if idle >= 20:           # keepalive so proxies don't cut us off
                    idle = 0.0
                    yield ": ping\n\n"
            await asyncio.sleep(0.4)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{alert_id}", response_model=AlertOut)
def get_alert(alert_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    alert = scoped(db, user).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(404, "Alert not found")
    return alert


@router.post("/{alert_id}/status", response_model=AlertOut)
def set_status(alert_id: int, data: AlertStatusIn, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    alert = scoped(db, user).filter(Alert.id == alert_id).first()
    if not alert:
        raise HTTPException(404, "Alert not found")
    if data.status not in AlertStatus.__members__:
        raise HTTPException(422, "Unknown status")
    alert.status = AlertStatus(data.status)
    if alert.status == AlertStatus.new:
        alert.handled_by_id = None
        alert.handled_at = None
    else:
        alert.handled_by_id = user.id
        alert.handled_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(alert)
    events.bump()
    return alert
