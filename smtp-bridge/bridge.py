#!/usr/bin/env python3
"""SMTP -> SightWatch bridge.

Polls an IMAP mailbox and turns every unseen email into a SightWatch alert
by POSTing to /api/webhooks/smtp. Image attachments are forwarded and show
up in the alert's snapshot carousel.

The SITE NAME is what links a mail to a site. By default the whole subject
is used (matching is case-insensitive and underscores read as spaces, so a
subject "1378_Decatur_St" matches the site "1378 Decatur St"). If your
cameras put the site somewhere inside the subject or body, set SITE_REGEX
with one capture group, e.g.:

    SITE_REGEX = Alarm from (.+?) camera      ->  "Alarm from 10th Street camera"

Environment variables:
    IMAP_HOST        mail server, e.g. imap.gmail.com          (required)
    IMAP_PORT        default 993 (SSL)
    IMAP_USER        mailbox login                             (required)
    IMAP_PASSWORD    mailbox password / app password           (required)
    IMAP_FOLDER      default INBOX
    POLL_SECONDS     default 30
    WEBHOOK_URL      default http://app:8000/api/webhooks/smtp
    WEBHOOK_TOKEN    only if the platform has WEBHOOK_TOKEN set
    SITE_REGEX       optional regex with 1 capture group, tried on subject then body
    CAMERA_REGEX     optional regex with 1 capture group for the camera name

Run standalone:  python3 bridge.py
Run via compose: docker compose --profile smtp-bridge up -d
"""
import email
import email.policy
import imaplib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

HOST = os.getenv("IMAP_HOST", "")
PORT = int(os.getenv("IMAP_PORT", "993"))
USER = os.getenv("IMAP_USER", "")
PASSWORD = os.getenv("IMAP_PASSWORD", "")
FOLDER = os.getenv("IMAP_FOLDER", "INBOX")
POLL = int(os.getenv("POLL_SECONDS", "30"))
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "http://app:8000/api/webhooks/smtp")
WEBHOOK_TOKEN = os.getenv("WEBHOOK_TOKEN", "")
SITE_REGEX = os.getenv("SITE_REGEX", "")
CAMERA_REGEX = os.getenv("CAMERA_REGEX", "")

def log(*a):
    print("[smtp-bridge]", *a, flush=True)


def extract(pattern: str, *texts: str) -> str:
    if not pattern:
        return ""
    for t in texts:
        m = re.search(pattern, t or "", re.IGNORECASE)
        if m:
            return (m.group(1) if m.groups() else m.group(0)).strip()
    return ""


def multipart(fields: dict, files: list[tuple[str, str, bytes, str]]):
    """files: list of (fieldname, filename, data, content_type)"""
    boundary = uuid.uuid4().hex
    body = bytearray()
    for k, v in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode()
    for name, fname, data, ctype in files:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
                 f"filename=\"{fname}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
        body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return bytes(body), f"multipart/form-data; boundary={boundary}"


def post_alert(site: str, camera: str, message: str, images: list):
    url = WEBHOOK_URL + (f"?token={WEBHOOK_TOKEN}" if WEBHOOK_TOKEN else "")
    if images:
        files = [("snapshot", fn, data, ct) for fn, data, ct in images]
        body, ctype = multipart({"site": site, "camera": camera, "message": message}, files)
    else:
        body = json.dumps({"site": site, "camera": camera, "message": message}).encode()
        ctype = "application/json"
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": ctype})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def handle_message(raw: bytes):
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    subject = str(msg.get("Subject", "")).strip()
    body_text = ""
    images = []
    for part in msg.walk():
        ct = part.get_content_type()
        if ct == "text/plain" and not body_text:
            try:
                body_text = part.get_content().strip()
            except Exception:
                pass
        elif ct.startswith("image/"):
            fname = part.get_filename() or f"snapshot.{ct.split('/')[-1]}"
            try:
                images.append((fname, part.get_payload(decode=True), ct))
            except Exception:
                pass

    site = extract(SITE_REGEX, subject, body_text) if SITE_REGEX else subject
    camera = extract(CAMERA_REGEX, subject, body_text)
    message = (subject + ("\n" + body_text if body_text else ""))[:1000]
    if not site:
        log("skipped a mail — could not determine site name; subject:", subject[:80])
        return
    result = post_alert(site, camera, message, images)
    log(f"posted alert for '{site}':", result)


def run():
    if not (HOST and USER and PASSWORD):
        log("IMAP_HOST, IMAP_USER and IMAP_PASSWORD are required"); sys.exit(1)
    log(f"watching {USER}@{HOST}:{PORT}/{FOLDER} every {POLL}s -> {WEBHOOK_URL}")
    while True:
        try:
            imap = imaplib.IMAP4_SSL(HOST, PORT)
            imap.login(USER, PASSWORD)
            imap.select(FOLDER)
            _, data = imap.search(None, "UNSEEN")
            for num in data[0].split():
                _, fetched = imap.fetch(num, "(RFC822)")   # fetching marks it seen
                try:
                    handle_message(fetched[0][1])
                except Exception as e:
                    log("failed to process a mail:", e)
            imap.logout()
        except Exception as e:
            log("IMAP cycle failed:", e)
        time.sleep(POLL)


if __name__ == "__main__":
    run()
