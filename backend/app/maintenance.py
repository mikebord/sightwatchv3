"""Scheduled cleanup: alerts older than ALERT_RETENTION_DAYS (default 30)
are deleted together with their media files (clips/snapshots) on the data
volume, so disk usage stays flat. Set ALERT_RETENTION_DAYS=0 to disable.

Runs in a daemon thread: first pass ~1 minute after startup, then every
12 hours.
"""
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

from .database import SessionLocal
from .models import Alert

DATA_DIR = os.getenv("DATA_DIR", "./data")
CLIPS_DIR = os.path.join(DATA_DIR, "clips")
RETENTION_DAYS = int(os.getenv("ALERT_RETENTION_DAYS", "30"))
BATCH = 500


def _delete_media(alert):
    """Remove the alert's locally stored files. External URLs are skipped."""
    paths = []
    if alert.clip_path:
        paths.append(alert.clip_path)
    try:
        paths += list(json.loads(alert.images or "[]"))
    except Exception:
        pass
    for p in paths:
        if not str(p).startswith("/clips/"):
            continue
        f = os.path.join(CLIPS_DIR, os.path.basename(str(p)))
        try:
            os.remove(f)
        except OSError:
            pass  # already gone


def purge_old_alerts() -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
    total = 0
    db = SessionLocal()
    try:
        while True:
            rows = (db.query(Alert).filter(Alert.created_at < cutoff)
                    .order_by(Alert.id).limit(BATCH).all())
            if not rows:
                break
            for a in rows:
                _delete_media(a)
                db.delete(a)
            db.commit()
            total += len(rows)
        if total:
            print(f"[cleanup] purged {total} alert(s) older than "
                  f"{RETENTION_DAYS} days (incl. media files)", flush=True)
        return total
    finally:
        db.close()


def start_cleanup_thread():
    if RETENTION_DAYS <= 0:
        print("[cleanup] retention disabled (ALERT_RETENTION_DAYS=0)", flush=True)
        return

    def loop():
        time.sleep(60)          # let startup/seeding settle first
        while True:
            try:
                purge_old_alerts()
            except Exception as e:
                print(f"[cleanup] failed: {e}", flush=True)
            time.sleep(12 * 3600)

    threading.Thread(target=loop, daemon=True).start()
    print(f"[cleanup] alerts are kept {RETENTION_DAYS} days "
          "(checked every 12h)", flush=True)
