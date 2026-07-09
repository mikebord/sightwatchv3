# SightWatch — camera alert monitoring console

Self-hosted alert monitoring: cameras and detection pipelines push alerts in
via webhooks, operators review them in a live queue with video and snapshot
playback, and admins manage users, teams, sites, dynamic site forms and
monitoring schedules.

## Quick start

```bash
cp .env.example .env        # <-- compose only reads ".env", never ".env.example"
nano .env                   # set passwords, SECRET_KEY, Frigate credentials...
docker compose up --build -d
```

**Where is the .env file?** Next to `docker-compose.yml`, and you create it
yourself by copying `.env.example` (`cp .env.example .env`). Editing
`.env.example` does nothing — Docker Compose only loads the file named
exactly `.env`. After changing it, apply with `docker compose up -d`
(containers are recreated with the new values).

Open **http://localhost:7556** — on first launch the screen asks you to
**create the administrator account** (stored in the database; no
credentials live in `.env` or anywhere on disk). With `SEED_DEMO=1` you
also get a demo team with the Frigate test sites, schedule + form
templates, sample alerts, and two demo accounts:
`manager@sightwatch.com` / `Manager!123` and
`operator@sightwatch.com` / `Operator!123`.

Passwords must be at least 8 characters with an uppercase letter, a
lowercase letter, a number and a special character.

Interactive API docs: `/api/docs`.

> Upgrading from a previous build? The schema changed (multi-team users,
> first/last names) — reset with `docker compose down -v` before starting.

## Alert ingestion (webhooks)

One endpoint per source:

| Source | Endpoint | Video | Snapshots |
|---|---|---|---|
| Actuate | `POST /api/webhooks/actuate` | optional | one or many (looping carousel) |
| Frigate | `POST /api/webhooks/frigate` | optional | one or many |
| SMTP relay | `POST /api/webhooks/smtp` | never | optional |
| FTP watcher | `POST /api/webhooks/ftp` | never | optional |

**Where to edit what each source sends:** `backend/app/routers/webhooks.py`
— the four parser functions at the top (`parse_actuate`, `parse_frigate`,
`parse_smtp`, `parse_ftp`). Each takes the raw payload dict and returns the
normalized fields; adjust key names there without touching anything else.

**Actuate** is already wired for the production payload:

```json
{
  "site_name": "{display_name}",
  "camera_name": "{camera_name}",
  "label": "{label}",
  "scrapping_url": "{alert_url}",
  "time": "{time}",
  "timestamp": "{event_timestamp}",
  "actuate_images": "{alert_image}"
}
```

`actuate_images` may be a single URL, a comma-separated string or a list —
every image joins the snapshot carousel. `scrapping_url` appears as an
"Open in source" button. Add `clip_url` (or upload a `clip` file via
multipart) and the alert gets a video the operator can switch to.

**Frigate** — configure the Frigate notifier webhook to point at this
server (also shown ready-to-copy on the Settings page):

```yaml
webhook:
- enabled: true
  server: http://YOUR_SERVER_IP:7556/api/webhooks/frigate
  ignoressl: true
  method: POST
  headers:
    Content-Type: "application/json"
  template:
    {
      "time": "{{ .Extra.FormattedTime }}",
      "id": "{{ .ID }}",
      "site": "{{ .Extra.ZoneList }}",
      "url": "http://YOUR_SERVER_IP:7556",
      "camera": "{{ .Extra.CameraName }}",
      "type": "{{ .Label }}",
      "score": "{{ .Extra.TopScorePercent }}",
      "zone": "{{ .Extra.ZoneList }}",
      "has_clip": "{{ .HasClip }}",
      "has_snapshot": "{{ .HasSnapshot }}",
      "links": {
        "clip": "{{ .Extra.EventLink }}",
        "snapshot": "{{ .Extra.PublicURL }}/api/events/{{ .ID }}/snapshot.jpg"
      }
    }
```

Replace `YOUR_SERVER_IP` with the machine running SightWatch (or
`http://localhost:7556` if Frigate runs on the same box). The only port
that must be reachable **from the Frigate side** is **7556/TCP** (or
whatever you set `APP_PORT` to). `site` comes from the Frigate zone name —
name each zone after the site (`1378_decatur_st` matches "1378 Decatur
St"); when an event has several zones, the first one is used. `has_clip`
and `has_snapshot` control whether the video/snapshot appear on the alert.
Flat payloads and native `{"after": {...}}` events still work too.

### Frigate media behind a login

Frigate protects its API, so raw snapshot/clip links ask the browser for
credentials. Fix: give **SightWatch** the credentials instead of the
operators. In `.env`:

```
FRIGATE_URL=https://your-frigate-host:10226   # same base as PublicURL
FRIGATE_USER=sightwatch                       # create this user in Frigate
FRIGATE_PASSWORD=...
# FRIGATE_VERIFY_SSL=1                        # only with a valid certificate
```

On every Frigate webhook the backend logs in (`POST /api/login`), downloads
`/api/events/<id>/snapshot.jpg` and, when the event has one,
`/api/events/<id>/clip.mp4`, stores them on the data volume and serves
local copies from `/clips/...`. Operators never see a login prompt and the
media survives even if Frigate later expires the event. If `FRIGATE_URL`
is unset, the remote links from the payload are used as before.

## SMTP bridge (mail inbox → alerts)

`smtp-bridge/bridge.py` polls an IMAP mailbox and posts every unseen mail
to `/api/webhooks/smtp` — the subject (or a `SITE_REGEX` capture) becomes
the site name, and image attachments become the snapshot carousel.

```bash
# in .env: IMAP_HOST, IMAP_USER, IMAP_PASSWORD (+ optional SITE_REGEX)
docker compose --profile smtp-bridge up -d
```

It runs standalone too: `WEBHOOK_URL=http://localhost:7556/api/webhooks/smtp \
IMAP_HOST=... IMAP_USER=... IMAP_PASSWORD=... python3 smtp-bridge/bridge.py`

**Site matching:** case-insensitive, underscores read as spaces —
`10th_street`, `10TH_STREET` and `10th street` all match "10th Street".
**Alerts that don't match any site are dropped** (the webhook responds
`{"dropped": true, "reason": ...}` and nothing is stored), and so are
alerts arriving **outside the site's monitoring schedule** — create the
site / adjust its grid and future alerts come through.

**Securing:** set `WEBHOOK_TOKEN` and senders must pass `?token=...` or an
`X-Webhook-Token` header.

## Concepts

- **Roles** — `admin` (everything), `it` (technical: sees every site and
  alert plus the webhook match keys), `manager` (their teams, sites,
  schedules, templates), `operator` (reviews alerts for their teams'
  sites). Webhook match keys are visible only to admin and IT.
- **Users** — first/last name, one role, and **any number of teams**.
  The Users page has search, role filters and per-user edit windows
  ("Add New User" / "Update User") with team checkboxes.
- **Console** — the alert queue loads more as you scroll (no page
  buttons); a top-right Incidents bell on every page shows the count
  and the newest live alerts (click one to jump straight to it); the
  dashboard header shows the live New York clock; notifications pop up
  top-right; the site details box floats over the page without blocking
  it and closes only via its X / Close button.
- **Teams** — group users; every team also has a **manager** (any user
  with the manager role). The team card shows manager, members and sites;
  "Edit Team" opens a window with the name, a manager dropdown, and a
  searchable site picker (type to filter, click to add, × to remove).
- **Sites** — a name plus a **dynamic form**: pick a form template when
  creating or editing the site and fill its fields. Saving a site saves
  its schedule in the same action, and after creating one you're asked
  whether to create another or go back to the list. One button saves the
  site and its schedule together; after creating a site you're asked
  whether to create another or go back to the list (property type dropdown,
  address, access codes, PBX, POCs...). Clicking a site anywhere opens a
  read-only floating card; editing happens on the dedicated edit page.
  Phone numbers render as `callto:` links.
- **Dynamic form templates** — Templates page, right panel. Field types:
  text, text area, dropdown (editable options — this is where admins manage
  the Type of Property list), yes/no, phone, link, POC (label + phone).
  The seeded "Site Details" template mirrors the original console form.
- **Schedules** — a paintable 7-day grid per site with **15-minute
  resolution** (4 slots per hour, 96 per day). Dragging selects a
  rectangle: everything between the starting square and the cursor is
  painted (or cleared) in one gesture. Grids are always
  evaluated in **America/New_York** (daylight saving handled by the
  timezone database). Alerts outside painted slots are **dropped at the
  door** — only in-schedule alerts reach the queue; a full or empty grid
  means 24/7. Old hourly (7x24) grids are still accepted and upgraded
  automatically. Schedule **templates**
  (24/7, 5pm-7am, 7PM-6AM seeded) can be applied from the site editor or
  from the Templates page ("Select site"), and any painted grid can be
  saved as a new template.
- **Alert media** — video and snapshots are separate: snapshots loop as a
  carousel (auto-advance + arrows + dots); when a video exists too, a
  toggle lets the operator choose which to watch. With no media at all the
  player area is hidden entirely.
- **Alert links** — every alert has a permanent id; "Copy link" copies
  `https://your-host/#/alerts/<id>`, which opens the console focused on
  that exact alert regardless of queue position or page.
- **Workflow** — resolving an alert (incident / out of zone / false /
  not a threat) automatically advances to the next alert in the queue.
  The floating site details box can be dragged anywhere by grabbing an
  empty spot on it; all confirmations use in-page dialogs, not browser
  popups.

## Changing the logo and branding

Settings → Logo: every upload is **kept** in a gallery — click any saved
logo (or the bundled default) to switch instantly; the whole console
refreshes with the new logo. PNG/SVG/JPG/WebP, stored on the data volume. To hardcode instead: `logoHTML()` in `backend/app/static/app.js`
and the tokens at the top of `backend/app/static/styles.css`.

## Local development without Docker

```bash
cd backend
pip install -r requirements.txt
SEED_DEMO=1 uvicorn app.main:app --reload --port 7556   # uses SQLite (dev.db)
```

## Layout

```
docker-compose.yml        app (port 7556) + postgres + volumes
backend/app/
  main.py                 FastAPI wiring, static + clip serving
  models.py               users, teams, sites, form/schedule templates, alerts
  auth.py                 JWT, hashing, role guards, password policy
  seed.py                 first admin, default form, schedule templates, demo data
  routers/
    webhooks.py           <-- EDIT HERE to change per-source payload mappings
    templates.py          schedule + dynamic form templates
    sites.py              sites, dynamic form data, schedule grid
    alerts.py  users.py  teams.py  auth_routes.py  settings_routes.py
  static/                 index.html, styles.css, app.js (no build step)
smtp-bridge/bridge.py     IMAP poller -> /api/webhooks/smtp (compose profile "smtp-bridge")
```
