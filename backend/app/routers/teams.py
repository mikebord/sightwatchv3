from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_admin, require_manager
from ..database import get_db
from ..models import Role, Site, Team, User
from ..schemas import TeamCreate, TeamOut, TeamUpdate

router = APIRouter(prefix="/api/teams", tags=["teams"])


@router.get("", response_model=list[TeamOut])
def list_teams(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    q = db.query(Team).order_by(Team.name)
    if user.role == Role.operator:
        q = q.filter(Team.id.in_(user.team_ids or [-1]))
    return q.all()


@router.post("", response_model=TeamOut, dependencies=[Depends(require_admin)])
def create_team(data: TeamCreate, db: Session = Depends(get_db)):
    if db.query(Team).filter(Team.name == data.name).first():
        raise HTTPException(409, "A team with this name already exists")
    team = Team(name=data.name, description=data.description)
    if data.manager_id:
        mgr = db.get(User, data.manager_id)
        if not mgr:
            raise HTTPException(404, "Manager user not found")
        team.manager_id = mgr.id
    db.add(team)
    db.commit()
    db.refresh(team)
    return team


@router.patch("/{team_id}", response_model=TeamOut)
def update_team(team_id: int, data: TeamUpdate, db: Session = Depends(get_db),
                user: User = Depends(require_manager)):
    team = db.get(Team, team_id)
    if not team:
        raise HTTPException(404, "Team not found")
    if user.role == Role.manager and team.id not in user.team_ids:
        raise HTTPException(403, "Managers can only edit their own team")
    if data.name is not None:
        team.name = data.name
    if data.description is not None:
        team.description = data.description
    if data.manager_id is not None:
        if data.manager_id == 0:
            team.manager_id = None
        else:
            mgr = db.get(User, data.manager_id)
            if not mgr:
                raise HTTPException(404, "Manager user not found")
            team.manager_id = mgr.id
            if team not in mgr.teams:
                mgr.teams.append(team)
    if data.site_ids is not None:
        team.sites = db.query(Site).filter(Site.id.in_(data.site_ids)).all()
    db.commit()
    db.refresh(team)
    return team


@router.delete("/{team_id}", dependencies=[Depends(require_admin)])
def delete_team(team_id: int, db: Session = Depends(get_db)):
    team = db.get(Team, team_id)
    if not team:
        raise HTTPException(404, "Team not found")
    db.delete(team)
    db.commit()
    return {"deleted": team_id}
