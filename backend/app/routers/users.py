from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import hash_password, require_admin, validate_password
from ..database import get_db
from ..models import Role, Team, User
from ..schemas import UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/api/users", tags=["users"],
                   dependencies=[Depends(require_admin)])


def _teams(db: Session, ids):
    teams = db.query(Team).filter(Team.id.in_(ids or [])).all()
    if len(teams) != len(set(ids or [])):
        raise HTTPException(404, "One of the teams was not found")
    return teams


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db)):
    return db.query(User).order_by(User.email).all()


@router.post("", response_model=UserOut)
def create_user(data: UserCreate, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == data.email.lower()).first():
        raise HTTPException(409, "A user with this email already exists")
    try:
        role = Role(data.role)
    except ValueError:
        raise HTTPException(422, "Role must be admin, it, manager or operator")
    validate_password(data.password)
    first, last = data.first_name.strip(), data.last_name.strip()
    if not (first or last) and data.full_name:
        parts = data.full_name.strip().split(" ", 1)
        first, last = parts[0], parts[1] if len(parts) > 1 else ""
    team_ids = data.team_ids if data.team_ids is not None else ([data.team_id] if data.team_id else [])
    user = User(
        email=data.email.lower(),
        first_name=first,
        last_name=last,
        password_hash=hash_password(data.password),
        role=role,
        teams=_teams(db, team_ids),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: int, data: UserUpdate, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if data.first_name is not None:
        user.first_name = data.first_name.strip()
    if data.last_name is not None:
        user.last_name = data.last_name.strip()
    if data.email is not None:
        dup = db.query(User).filter(User.email == data.email.lower(), User.id != user_id).first()
        if dup:
            raise HTTPException(409, "A user with this email already exists")
        user.email = data.email.lower()
    if data.password:
        validate_password(data.password)
        user.password_hash = hash_password(data.password)
    if data.role is not None:
        try:
            user.role = Role(data.role)
        except ValueError:
            raise HTTPException(422, "Role must be admin, it, manager or operator")
    if data.team_ids is not None:
        user.teams = _teams(db, data.team_ids)
    elif data.team_id is not None:            # legacy single-team assignment: add
        team = db.get(Team, data.team_id)
        if not team:
            raise HTTPException(404, "Team not found")
        if team not in user.teams:
            user.teams.append(team)
    if data.is_active is not None:
        user.is_active = data.is_active
    db.commit()
    db.refresh(user)
    return user


@router.delete("/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    db.delete(user)
    db.commit()
    return {"deleted": user_id}
