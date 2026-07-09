from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from ..auth import create_token, get_current_user, hash_password, validate_password, verify_password
from ..database import get_db
from ..models import Role, User
from ..schemas import LoginIn, Token, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SetupIn(BaseModel):
    email: EmailStr
    first_name: str = ""
    last_name: str = ""
    password: str


@router.get("/setup-needed")
def setup_needed(db: Session = Depends(get_db)):
    """Public: true until the first ADMIN account has been created
    (demo users seeded with SEED_DEMO don't count)."""
    return {"setup_needed": db.query(User).filter(User.role == Role.admin).count() == 0}


@router.post("/setup", response_model=Token)
def setup(data: SetupIn, db: Session = Depends(get_db)):
    """Creates the first admin account. Only works while no users exist —
    afterwards this endpoint is permanently closed."""
    if db.query(User).filter(User.role == Role.admin).count():
        raise HTTPException(403, "Setup was already completed")
    if db.query(User).filter(User.email == data.email.lower()).first():
        raise HTTPException(409, "A user with this email already exists")
    validate_password(data.password)
    user = User(email=data.email.lower(), first_name=data.first_name.strip(),
                last_name=data.last_name.strip() or ("Admin" if not data.first_name else ""),
                password_hash=hash_password(data.password), role=Role.admin)
    db.add(user)
    db.commit()
    db.refresh(user)
    return Token(access_token=create_token(user))


@router.post("/login", response_model=Token)
def login(data: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == data.email.lower()).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Email or password is incorrect")
    if not user.is_active:
        raise HTTPException(403, "This account is disabled")
    return Token(access_token=create_token(user))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
