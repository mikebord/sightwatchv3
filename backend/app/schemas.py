import json
from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, field_validator


def _json(v, default):
    if isinstance(v, str):
        try:
            return json.loads(v) if v else default
        except Exception:
            return default
    return v if v is not None else default


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TeamBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: EmailStr
    first_name: str = ""
    last_name: str = ""
    full_name: str = ""
    role: str
    is_active: bool
    teams: List[TeamBrief] = []


class UserCreate(BaseModel):
    email: EmailStr
    first_name: str = ""
    last_name: str = ""
    full_name: str = ""          # legacy fallback, split into first/last if given
    password: str
    role: str = "operator"
    team_ids: Optional[List[int]] = None
    team_id: Optional[int] = None    # legacy single-team


class UserUpdate(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[EmailStr] = None
    password: Optional[str] = None
    role: Optional[str] = None
    team_ids: Optional[List[int]] = None
    team_id: Optional[int] = None    # legacy: adds the user to this team
    is_active: Optional[bool] = None


class SiteBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


class TeamOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str
    manager: Optional[UserOut] = None
    users: List[UserOut] = []
    sites: List[SiteBrief] = []


class TeamCreate(BaseModel):
    name: str
    description: str = ""
    manager_id: Optional[int] = None


class TeamUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    manager_id: Optional[int] = None
    site_ids: Optional[List[int]] = None


# ---- templates --------------------------------------------------------------

class FormTemplateIn(BaseModel):
    name: str
    description: str = ""
    fields: List[dict] = []


class FormTemplateOut(FormTemplateIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    is_default: bool = False

    @field_validator("fields", mode="before")
    @classmethod
    def _f(cls, v):
        return _json(v, [])


class ScheduleTemplateIn(BaseModel):
    name: str
    description: str = ""
    grid: List[List[bool]] = []


class ScheduleTemplateOut(ScheduleTemplateIn):
    model_config = ConfigDict(from_attributes=True)
    id: int

    @field_validator("grid", mode="before")
    @classmethod
    def _g(cls, v):
        return _json(v, [])


# ---- sites -------------------------------------------------------------------

class SiteIn(BaseModel):
    name: str
    form_template_id: Optional[int] = None
    form_data: dict = {}


class SiteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    slug: str
    form_template_id: Optional[int] = None
    form_data: dict = {}
    form_template: Optional[FormTemplateOut] = None
    schedule_grid: Any = None
    teams: List[TeamBrief] = []
    created_at: datetime

    @field_validator("form_data", mode="before")
    @classmethod
    def _fd(cls, v):
        return _json(v, {})

    @field_validator("schedule_grid", mode="before")
    @classmethod
    def _sg(cls, v):
        return _json(v, None) if v else None


class ScheduleGridIn(BaseModel):
    grid: Optional[List[List[bool]]] = None  # null/empty = monitored 24/7


# ---- alerts ------------------------------------------------------------------

class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    site: Optional[SiteBrief] = None
    site_name_raw: str
    camera: str
    label: str
    message: str
    source: str
    status: str
    clip_path: str
    clip_url: str
    images: List[str] = []
    external_url: str
    within_schedule: bool
    handled_by: Optional[UserOut] = None
    handled_at: Optional[datetime] = None
    created_at: datetime
    received_at: Optional[datetime] = None
    media_at: Optional[datetime] = None

    @field_validator("images", mode="before")
    @classmethod
    def _im(cls, v):
        return _json(v, [])


class AlertStatusIn(BaseModel):
    status: str
