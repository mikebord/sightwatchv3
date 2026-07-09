import os

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..database import get_db
from ..models import Setting

router = APIRouter(prefix="/api/settings", tags=["settings"])

DATA_DIR = os.getenv("DATA_DIR", "./data")
BRAND_DIR = os.path.join(DATA_DIR, "branding")
ALLOWED_LOGO = {"image/png": ".png", "image/svg+xml": ".svg", "image/jpeg": ".jpg", "image/webp": ".webp"}


def get_setting(db: Session, key: str, default: str = "") -> str:
    row = db.get(Setting, key)
    return row.value if row else default


def put_setting(db: Session, key: str, value: str):
    row = db.get(Setting, key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value))
    db.commit()


@router.get("/branding")
def branding(db: Session = Depends(get_db)):
    """Public: the login page needs this before authentication."""
    return {
        "platform_name": get_setting(db, "platform_name", "SightWatch"),
        "logo": get_setting(db, "logo_file", ""),  # non-empty -> GET /api/settings/logo
        "accent": get_setting(db, "accent", ""),
    }


@router.get("/logo")
def logo(file: str = "", db: Session = Depends(get_db)):
    """Serves the active logo, or a specific saved one via ?file=."""
    fname = file or get_setting(db, "logo_file", "")
    if not fname or "/" in fname or "\\" in fname or ".." in fname:
        raise HTTPException(404, "No custom logo uploaded")
    path = os.path.join(BRAND_DIR, fname)
    if not os.path.isfile(path):
        raise HTTPException(404, "No custom logo uploaded")
    return FileResponse(path)


@router.get("/logos", dependencies=[Depends(require_admin)])
def list_logos(db: Session = Depends(get_db)):
    """All previously uploaded logos, newest first."""
    if not os.path.isdir(BRAND_DIR):
        return {"active": get_setting(db, "logo_file", ""), "logos": []}
    files = [f for f in os.listdir(BRAND_DIR)
             if os.path.splitext(f)[1].lower() in (".png", ".svg", ".jpg", ".jpeg", ".webp")]
    files.sort(key=lambda f: os.path.getmtime(os.path.join(BRAND_DIR, f)), reverse=True)
    return {"active": get_setting(db, "logo_file", ""), "logos": files}


@router.post("/logo/select", dependencies=[Depends(require_admin)])
def select_logo(payload: dict, db: Session = Depends(get_db)):
    """Activates one of the saved logos ({"file": name}); empty = bundled default."""
    fname = str(payload.get("file", ""))
    if fname and ("/" in fname or ".." in fname or not os.path.isfile(os.path.join(BRAND_DIR, fname))):
        raise HTTPException(404, "That saved logo was not found")
    put_setting(db, "logo_file", fname)
    return {"logo": fname}


@router.post("/branding", dependencies=[Depends(require_admin)])
def update_branding(platform_name: str = "", accent: str = "", db: Session = Depends(get_db)):
    if platform_name:
        put_setting(db, "platform_name", platform_name)
    if accent:
        put_setting(db, "accent", accent)
    return branding(db)


@router.post("/logo", dependencies=[Depends(require_admin)])
def upload_logo(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Uploads are KEPT (not overwritten) so you can switch between them."""
    import uuid
    ext = ALLOWED_LOGO.get(file.content_type or "")
    if not ext:
        raise HTTPException(422, "Logo must be PNG, SVG, JPG or WebP")
    os.makedirs(BRAND_DIR, exist_ok=True)
    fname = f"logo_{uuid.uuid4().hex[:10]}{ext}"
    with open(os.path.join(BRAND_DIR, fname), "wb") as out:
        out.write(file.file.read())
    put_setting(db, "logo_file", fname)
    return {"logo": fname}


@router.delete("/logo", dependencies=[Depends(require_admin)])
def remove_logo(db: Session = Depends(get_db)):
    put_setting(db, "logo_file", "")
    return {"logo": ""}
