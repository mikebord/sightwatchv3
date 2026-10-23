import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, Column, DateTime, Enum, ForeignKey, Integer, String, Table, Text,
)
from sqlalchemy.orm import relationship

from .database import Base


def utcnow():
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    admin = "admin"
    it = "it"
    manager = "manager"
    operator = "operator"


class AlertSource(str, enum.Enum):
    smtp = "smtp"
    ftp = "ftp"
    actuate = "actuate"
    frigate = "frigate"
    deepstream = "deepstream"
    watcher = "watcher"         # Sight Watch VMS (mini PC fleet): camera health, tailgating


class AlertStatus(str, enum.Enum):
    new = "new"
    not_a_threat = "not_a_threat"
    incident = "incident"
    out_of_zone = "out_of_zone"
    false_alert = "false_alert"


team_sites = Table(
    "team_sites",
    Base.metadata,
    Column("team_id", ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True),
    Column("site_id", ForeignKey("sites.id", ondelete="CASCADE"), primary_key=True),
)

user_teams = Table(
    "user_teams",
    Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("team_id", ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True),
)


class Team(Base):
    __tablename__ = "teams"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    description = Column(Text, default="")
    manager_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    manager = relationship("User", foreign_keys=[manager_id])
    users = relationship("User", secondary=user_teams, back_populates="teams")
    sites = relationship("Site", secondary=team_sites, back_populates="teams")


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    first_name = Column(String(120), default="")
    last_name = Column(String(120), default="")
    password_hash = Column(String(255), nullable=False)
    role = Column(Enum(Role), default=Role.operator, nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    teams = relationship("Team", secondary=user_teams, back_populates="users")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def team_ids(self) -> list:
        return [t.id for t in self.teams]


class FormTemplate(Base):
    """Dynamic form definition. `fields` is a JSON list of
    {key, label, type, options?} where type is one of
    text | textarea | select | yesno | phone | url | poc."""
    __tablename__ = "form_templates"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    description = Column(Text, default="")
    fields = Column(Text, default="[]")          # JSON
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ScheduleTemplate(Base):
    """Reusable weekly grid: JSON 7 rows (Mon..Sun) x 24 hour booleans."""
    __tablename__ = "schedule_templates"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    description = Column(Text, default="")
    grid = Column(Text, default="[]")            # JSON 7x24
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Site(Base):
    __tablename__ = "sites"
    id = Column(Integer, primary_key=True)
    name = Column(String(255), unique=True, nullable=False, index=True)
    slug = Column(String(255), unique=True, nullable=False, index=True)
    form_template_id = Column(Integer, ForeignKey("form_templates.id", ondelete="SET NULL"), nullable=True)
    form_data = Column(Text, default="{}")       # JSON {field_key: value}
    schedule_grid = Column(Text, default="")     # JSON 7x24; empty = monitored 24/7
    created_at = Column(DateTime(timezone=True), default=utcnow)
    form_template = relationship("FormTemplate")
    teams = relationship("Team", secondary=team_sites, back_populates="sites")
    alerts = relationship("Alert", back_populates="site")
    monitors = relationship("SiteMonitor", back_populates="site")


class Alert(Base):
    __tablename__ = "alerts"
    id = Column(Integer, primary_key=True)
    site_id = Column(Integer, ForeignKey("sites.id", ondelete="SET NULL"), nullable=True)
    site_name_raw = Column(String(255), default="")
    camera = Column(String(255), default="")
    label = Column(String(255), default="")
    message = Column(Text, default="")
    source = Column(Enum(AlertSource), nullable=False)
    status = Column(Enum(AlertStatus), default=AlertStatus.new, nullable=False, index=True)
    clip_path = Column(String(500), default="")
    clip_url = Column(String(1000), default="")
    images = Column(Text, default="[]")          # JSON list of image URLs/paths
    external_url = Column(String(1000), default="")  # e.g. Actuate scrapping_url
    within_schedule = Column(Boolean, default=True)
    handled_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    handled_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)  # event time (from payload)
    received_at = Column(DateTime(timezone=True), nullable=True)   # when the webhook landed here
    media_at = Column(DateTime(timezone=True), nullable=True)      # when scraped media finished arriving
    site = relationship("Site", back_populates="alerts")
    handled_by = relationship("User")


class Camera(Base):
    """Live-view mapping: an alert's camera string -> an RTSP source that
    go2rtc restreams to the browser. `name` must match Alert.camera exactly."""
    __tablename__ = "cameras"
    id = Column(Integer, primary_key=True)
    name = Column(String(255), unique=True, nullable=False)
    stream_url = Column(String(1000), nullable=False)
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class SiteMonitor(Base):
    """Mirror of one Hyperping uptime monitor.

    Synced from the Hyperping API on a background thread and matched to a
    Site by name using the same rule the webhooks use (case-insensitive,
    underscores read as spaces) - name a Hyperping monitor after the site and
    the link forms itself. `pinned` marks a link an admin made by hand, which
    the auto-matcher then leaves alone. Status is a plain string (not an Enum)
    so new Hyperping states never need a Postgres ALTER TYPE.
    """
    __tablename__ = "site_monitors"
    id = Column(Integer, primary_key=True)
    uuid = Column(String(120), unique=True, nullable=False, index=True)   # hyperping monitor uuid
    name = Column(String(255), default="")
    slug = Column(String(255), default="", index=True)   # normalize(name) - the site match key
    url = Column(String(1000), default="")
    protocol = Column(String(32), default="")
    status = Column(String(32), default="unknown")       # up | down | paused | unknown
    paused = Column(Boolean, default=False)
    site_id = Column(Integer, ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True)
    pinned = Column(Boolean, default=False)              # admin-set link; auto-match skips it
    checked_at = Column(DateTime(timezone=True), nullable=True)   # last successful sync
    changed_at = Column(DateTime(timezone=True), nullable=True)   # last status transition
    created_at = Column(DateTime(timezone=True), default=utcnow)
    site = relationship("Site", back_populates="monitors")


class Setting(Base):
    __tablename__ = "settings"
    key = Column(String(120), primary_key=True)
    value = Column(Text, default="")
