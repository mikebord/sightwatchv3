from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload

from ..auth import get_current_user
from ..database import get_db
from ..models import Alert, AlertStatus, Role, Site, User, team_sites
from ..schemas import AlertOut, AlertStatusIn

router = APIRouter(prefix="/api/alerts", tags=["alerts"])

PAGE_SIZE = 25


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


@router.get("", response_model=dict)
def list_alerts(
    status: str = Query("new", description="new | resolved | incident | out_of_zone | false_alert | not_a_threat | all"),
    site_id: int | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = scoped(db, user)
    if status == "resolved":
        q = q.filter(Alert.status != AlertStatus.new)
    elif status != "all":
        if status not in AlertStatus.__members__:
            raise HTTPException(422, "Unknown status filter")
        q = q.filter(Alert.status == AlertStatus(status))
    if site_id:
        q = q.filter(Alert.site_id == site_id)
    total = q.count()
    rows = (q.order_by(Alert.created_at.desc())
            .offset((max(page, 1) - 1) * PAGE_SIZE).limit(PAGE_SIZE).all())
    counts = {
        "new": scoped(db, user).filter(Alert.status == AlertStatus.new).count(),
        "incident": scoped(db, user).filter(Alert.status == AlertStatus.incident).count(),
        "out_of_zone": scoped(db, user).filter(Alert.status == AlertStatus.out_of_zone).count(),
        "false_alert": scoped(db, user).filter(Alert.status == AlertStatus.false_alert).count(),
        "resolved": scoped(db, user).filter(Alert.status != AlertStatus.new).count(),
    }
    return {
        "items": [AlertOut.model_validate(a).model_dump(mode="json") for a in rows],
        "total": total,
        "page": page,
        "pages": max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1),
        "counts": counts,
    }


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
    return alert
