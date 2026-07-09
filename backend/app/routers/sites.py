import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_admin, require_manager
from ..database import get_db
from ..models import Role, Site, User
from ..schemas import ScheduleGridIn, SiteIn, SiteOut

router = APIRouter(prefix="/api/sites", tags=["sites"])


def normalize(name: str) -> str:
    """Webhook matching rule: case-insensitive, underscores become spaces."""
    return " ".join(name.replace("_", " ").lower().split())


def normalize_grid(grid):
    """Accepts 7 rows of 96 (15-min slots) or 24 (hourly) booleans; returns 7x96."""
    if not grid:
        return None
    if len(grid) != 7 or any(len(r) not in (24, 96) for r in grid):
        raise HTTPException(422, "Grid must be 7 days x 96 quarter-hours (or 24 hours)")
    return [[bool(r[i // 4]) for i in range(96)] if len(r) == 24 else [bool(x) for x in r]
            for r in grid]


@router.get("", response_model=list[SiteOut])
def list_sites(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    sites = db.query(Site).order_by(Site.name).all()
    if user.role in (Role.admin, Role.it):
        return sites
    team_ids = set(user.team_ids)
    if not team_ids:
        return []
    return [s for s in sites if any(t.id in team_ids for t in s.teams)]


@router.get("/{site_id}", response_model=SiteOut)
def get_site(site_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    return site


@router.post("", response_model=SiteOut, dependencies=[Depends(require_admin)])
def create_site(data: SiteIn, db: Session = Depends(get_db)):
    slug = normalize(data.name)
    if not slug:
        raise HTTPException(422, "Site name is required")
    if db.query(Site).filter(Site.slug == slug).first():
        raise HTTPException(409, "A site with this name already exists")
    site = Site(name=data.name.strip(), slug=slug,
                form_template_id=data.form_template_id,
                form_data=json.dumps(data.form_data))
    db.add(site)
    db.commit()
    db.refresh(site)
    return site


@router.patch("/{site_id}", response_model=SiteOut)
def update_site(site_id: int, data: SiteIn, db: Session = Depends(get_db),
                user: User = Depends(require_manager)):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    slug = normalize(data.name)
    dup = db.query(Site).filter(Site.slug == slug, Site.id != site_id).first()
    if dup:
        raise HTTPException(409, "A site with this name already exists")
    site.name = data.name.strip()
    site.slug = slug
    site.form_template_id = data.form_template_id
    site.form_data = json.dumps(data.form_data)
    db.commit()
    db.refresh(site)
    return site


@router.delete("/{site_id}", dependencies=[Depends(require_admin)])
def delete_site(site_id: int, db: Session = Depends(get_db)):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    db.delete(site)
    db.commit()
    return {"deleted": site_id}


# ---- weekly monitoring grid (America/New_York) ------------------------------

@router.put("/{site_id}/schedule", response_model=SiteOut)
def set_schedule(site_id: int, data: ScheduleGridIn, db: Session = Depends(get_db),
                 user: User = Depends(require_manager)):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    grid = normalize_grid(data.grid)
    if grid:
        site.schedule_grid = "" if all(all(r) for r in grid) else json.dumps(grid)
    else:
        site.schedule_grid = ""
    db.commit()
    db.refresh(site)
    return site
