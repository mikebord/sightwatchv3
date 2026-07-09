import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_manager
from ..database import get_db
from ..models import FormTemplate, ScheduleTemplate, Site
from ..schemas import (
    FormTemplateIn, FormTemplateOut, ScheduleTemplateIn, ScheduleTemplateOut,
)

router = APIRouter(prefix="/api/templates", tags=["templates"])

FIELD_TYPES = {"text", "textarea", "select", "yesno", "phone", "url", "poc"}


def check_grid(grid):
    from .sites import normalize_grid
    g = normalize_grid(grid)
    if not g:
        raise HTTPException(422, "Grid is required")
    return g


def check_fields(fields):
    seen = set()
    for f in fields:
        if not f.get("key") or not f.get("label"):
            raise HTTPException(422, "Every field needs a key and a label")
        if f.get("type", "text") not in FIELD_TYPES:
            raise HTTPException(422, f"Unknown field type: {f.get('type')}")
        if f["key"] in seen:
            raise HTTPException(422, f"Duplicate field key: {f['key']}")
        seen.add(f["key"])


# ---- schedule templates ------------------------------------------------------

@router.get("/schedules", response_model=list[ScheduleTemplateOut],
            dependencies=[Depends(get_current_user)])
def list_schedule_templates(db: Session = Depends(get_db)):
    return db.query(ScheduleTemplate).order_by(ScheduleTemplate.name).all()


@router.post("/schedules", response_model=ScheduleTemplateOut,
             dependencies=[Depends(require_manager)])
def create_schedule_template(data: ScheduleTemplateIn, db: Session = Depends(get_db)):
    g = check_grid(data.grid)
    if db.query(ScheduleTemplate).filter(ScheduleTemplate.name == data.name).first():
        raise HTTPException(409, "A schedule template with this name already exists")
    t = ScheduleTemplate(name=data.name, description=data.description,
                         grid=json.dumps(g))
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


@router.patch("/schedules/{tid}", response_model=ScheduleTemplateOut,
              dependencies=[Depends(require_manager)])
def update_schedule_template(tid: int, data: ScheduleTemplateIn, db: Session = Depends(get_db)):
    t = db.get(ScheduleTemplate, tid)
    if not t:
        raise HTTPException(404, "Template not found")
    g = check_grid(data.grid)
    t.name, t.description, t.grid = data.name, data.description, json.dumps(g)
    db.commit()
    db.refresh(t)
    return t


@router.delete("/schedules/{tid}", dependencies=[Depends(require_manager)])
def delete_schedule_template(tid: int, db: Session = Depends(get_db)):
    t = db.get(ScheduleTemplate, tid)
    if not t:
        raise HTTPException(404, "Template not found")
    db.delete(t)
    db.commit()
    return {"deleted": tid}


# ---- dynamic form templates --------------------------------------------------

@router.get("/forms", response_model=list[FormTemplateOut],
            dependencies=[Depends(get_current_user)])
def list_form_templates(db: Session = Depends(get_db)):
    return db.query(FormTemplate).order_by(FormTemplate.name).all()


@router.post("/forms", response_model=FormTemplateOut,
             dependencies=[Depends(require_manager)])
def create_form_template(data: FormTemplateIn, db: Session = Depends(get_db)):
    check_fields(data.fields)
    if db.query(FormTemplate).filter(FormTemplate.name == data.name).first():
        raise HTTPException(409, "A form template with this name already exists")
    t = FormTemplate(name=data.name, description=data.description,
                     fields=json.dumps(data.fields))
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


@router.patch("/forms/{tid}", response_model=FormTemplateOut,
              dependencies=[Depends(require_manager)])
def update_form_template(tid: int, data: FormTemplateIn, db: Session = Depends(get_db)):
    t = db.get(FormTemplate, tid)
    if not t:
        raise HTTPException(404, "Template not found")
    check_fields(data.fields)
    t.name, t.description, t.fields = data.name, data.description, json.dumps(data.fields)
    db.commit()
    db.refresh(t)
    return t


@router.delete("/forms/{tid}", dependencies=[Depends(require_manager)])
def delete_form_template(tid: int, db: Session = Depends(get_db)):
    t = db.get(FormTemplate, tid)
    if not t:
        raise HTTPException(404, "Template not found")
    if t.is_default:
        raise HTTPException(422, "The default template can be edited but not deleted")
    in_use = db.query(Site).filter(Site.form_template_id == tid).count()
    if in_use:
        raise HTTPException(422, f"{in_use} site(s) use this template — reassign them first")
    db.delete(t)
    db.commit()
    return {"deleted": tid}
