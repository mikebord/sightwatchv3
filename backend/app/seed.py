"""Creates the default dynamic form template, starter schedule templates
and, optionally, demo data. The FIRST ADMIN ACCOUNT is no longer seeded
from environment variables — on first launch the login screen asks you to
create it (stored in the database like every other account).

Env vars:
  SEED_DEMO=1  — also create a demo team, sites, users and alerts
"""
import json
import os
from datetime import datetime, timedelta, timezone

from .auth import hash_password
from .database import SessionLocal
from .models import (
    Alert, AlertSource, AlertStatus, FormTemplate, Role, ScheduleTemplate,
    Site, Team, User,
)
from .routers.sites import normalize

PROPERTY_TYPES = [
    "Construction Site", "Final Con - Move in", "Residential Property",
    "Small Residential", "Commercial Building", "Vacant Property", "Yard",
    "Office", "Warehouse", "House", "Public Space", "Parking Lot",
    "Garden Style", "School", "Private House", "Top Residential Property",
    "Multi-Family Building", "Ground-up construction", "Renovation",
]

DEFAULT_FORM_FIELDS = [
    {"key": "property_type", "label": "Type of Property", "type": "select", "options": PROPERTY_TYPES},
    {"key": "address", "label": "Site Address", "type": "text"},
    {"key": "intersections", "label": "Intersections", "type": "textarea"},
    {"key": "gmaps", "label": "Gmaps", "type": "url"},
    {"key": "doors_gates", "label": "Doors, Gates, GC Trailers", "type": "textarea"},
    {"key": "access_code", "label": "Access Code (Door, Gates, etc)", "type": "textarea"},
    {"key": "guard_on_site", "label": "Is there a Security Guard on site?", "type": "yesno"},
    {"key": "guard_phone", "label": "Security Guard phone number?", "type": "phone"},
    {"key": "speaker_on_site", "label": "Speaker on site?", "type": "yesno"},
    {"key": "pbx", "label": "PBX", "type": "select", "options": ["Jetwave", "VitalPBX"]},
    {"key": "speaker_phone", "label": "Speaker", "type": "phone"},
    {"key": "number_911", "label": "911 Number to Call", "type": "phone"},
    {"key": "poc1", "label": "POC1", "type": "poc"},
    {"key": "poc2", "label": "POC2", "type": "poc"},
    {"key": "poc3", "label": "POC3", "type": "poc"},
]


def grid(fill=False):
    return [[fill] * 96 for _ in range(7)]      # 7 days x 96 quarter-hours


def grid_hours(start, end, days=range(7)):
    """Filled between start (inclusive) and end (exclusive); wraps overnight."""
    g = grid()
    for d in days:
        h = start
        while h != end:
            for q in range(4):
                g[d][h * 4 + q] = True
            h = (h + 1) % 24
    return g


def run():
    db = SessionLocal()
    try:
        if not db.query(FormTemplate).count():
            db.add(FormTemplate(name="Site Details", description="Default site information form",
                                fields=json.dumps(DEFAULT_FORM_FIELDS), is_default=True))
            db.commit()
            print("[seed] created default form template")

        if not db.query(ScheduleTemplate).count():
            for name, desc, g in [
                ("24/7 Schedule", "Monitored around the clock", grid(True)),
                ("5pm To 7am Schedule", "Weeknights 17:00-07:00, full weekends",
                 [r if d >= 5 else [(q // 4 >= 17 or q // 4 < 7) for q in range(96)]
                  for d, r in enumerate(grid(True))]),
                ("7PM To 6AM", "Every night 19:00-06:00", grid_hours(19, 6)),
            ]:
                db.add(ScheduleTemplate(name=name, description=desc, grid=json.dumps(g)))
            db.commit()
            print("[seed] created schedule templates")

        if os.getenv("SEED_DEMO", "0") == "1" and not db.query(Site).count():
            tmpl = db.query(FormTemplate).filter_by(is_default=True).first()
            night = db.query(ScheduleTemplate).filter_by(name="7PM To 6AM").first()
            team = Team(name="Night Watch", description="Overnight monitoring crew")
            db.add(team)
            sites = []
            # matches the Frigate zone list used for testing
            for name in [
                "895 Erskine St", "14 Lecount Pl", "50 Hudson St", "2 Bushwick Ave",
                "1009 NW 6th St", "290 Coles St", "22 Fulton St", "30 Water St",
                "159-02 Hillside Ave", "1045 Bergen", "1045 Flatbush Ave",
                "99 Church St", "710 Blake Ave",
            ]:
                s = Site(name=name, slug=normalize(name), form_template_id=tmpl.id,
                         form_data=json.dumps({
                             "property_type": "Construction Site",
                             "address": f"{name}, New York NY",
                             "guard_on_site": "No", "speaker_on_site": "No",
                             "pbx": "VitalPBX", "number_911": "911",
                             "poc1": {"label": "Jacob", "phone": "+1 347-578-3955"},
                         }))
                sites.append(s)
                db.add(s)
            db.flush()
            sites[0].schedule_grid = night.grid
            sites[1].schedule_grid = night.grid
            team.sites = sites[:6]
            manager = User(email="manager@sightwatch.com", first_name="Default", last_name="Manager",
                           password_hash=hash_password("Manager!123"),
                           role=Role.manager, teams=[team])
            db.add(manager)
            db.flush()
            team.manager_id = manager.id
            db.add(User(email="operator@sightwatch.com", first_name="Demo", last_name="Operator",
                        password_hash=hash_password("Operator!123"),
                        role=Role.operator, teams=[team]))
            now = datetime.now(timezone.utc)
            demo = [
                (sites[0], "Camera 01", "person", AlertSource.actuate, AlertStatus.new,
                 "Person detected in hallway", ["https://picsum.photos/seed/sw1/960/540",
                                                "https://picsum.photos/seed/sw2/960/540",
                                                "https://picsum.photos/seed/sw3/960/540"], ""),
                (sites[2], "Camera 11", "vehicle", AlertSource.frigate, AlertStatus.new,
                 "Vehicle lingering at gate", ["https://picsum.photos/seed/sw4/960/540"],
                 "https://test-videos.co.uk/vids/bigbuckbunny/mp4/h264/360/Big_Buck_Bunny_360_10s_1MB.mp4"),
                (sites[3], "Camera 02", "motion", AlertSource.smtp, AlertStatus.new,
                 "Motion event received by mail relay", ["https://picsum.photos/seed/sw5/960/540"], ""),
                (sites[1], "Vestibule 01", "person", AlertSource.ftp, AlertStatus.false_alert,
                 "Snapshot dropped on FTP", [], ""),
                (sites[0], "Camera 03", "person", AlertSource.actuate, AlertStatus.not_a_threat,
                 "Person near entrance", [], ""),
            ]
            for i, (site, cam, label, src, status, msg, imgs, clip) in enumerate(demo):
                db.add(Alert(site_id=site.id, site_name_raw=site.slug.replace(" ", "_"),
                             camera=cam, label=label, source=src, status=status, message=msg,
                             images=json.dumps(imgs), clip_url=clip,
                             within_schedule=(i % 3 != 2),
                             created_at=now - timedelta(minutes=7 * i)))
            db.commit()
            print("[seed] demo data created (manager@sightwatch.com / Manager!123, "
                  "operator@sightwatch.com / Operator!123)")
    finally:
        db.close()
