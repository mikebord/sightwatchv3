import mimetypes
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import Request

from . import maintenance, seed
from .database import Base, engine
from .routers import (alerts, auth_routes, fleet, live, monitors, settings_routes, sites, teams,
                      templates, users, webhooks)

DATA_DIR = os.getenv("DATA_DIR", "./data")
CLIPS_DIR = os.path.join(DATA_DIR, "clips")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

# ensure mp4/jpg mime types are always correct
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/jpeg", ".jpeg")

app = FastAPI(title="SightWatch", docs_url="/api/docs", openapi_url="/api/openapi.json")

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth_routes, users, teams, sites, templates, alerts, webhooks, settings_routes, live,
          monitors, fleet):
    app.include_router(r.router)


@app.on_event("startup")
def startup():
    Base.metadata.create_all(bind=engine)
    # create_all never alters existing tables — add late columns by hand
    from sqlalchemy import text
    for col in ("received_at", "media_at"):
        try:
            with engine.begin() as conn:   # one txn per ALTER — a failed one must not poison the next
                conn.execute(text(f"ALTER TABLE alerts ADD COLUMN {col} TIMESTAMPTZ"))
        except Exception:
            pass  # column already exists
    for src in ("deepstream", "watcher"):
        try:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TYPE alertsource ADD VALUE IF NOT EXISTS '{src}'"))
        except Exception:
            pass
    os.makedirs(CLIPS_DIR, exist_ok=True)
    seed.run()
    maintenance.start_cleanup_thread()
    live.start_sync_thread()
    monitors.start_sync_thread()


# Proper clip/snapshot serving with correct MIME types and range support for video
@app.get("/clips/{filename}")
async def serve_clip(filename: str, request: Request):
    # Sanitise — no path traversal
    safe = Path(filename).name
    path = Path(CLIPS_DIR) / safe
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "File not found")

    mime, _ = mimetypes.guess_type(str(path))
    mime = mime or "application/octet-stream"
    size = path.stat().st_size

    range_header = request.headers.get("range")
    if range_header and mime.startswith("video/"):
        # Parse "bytes=start-end"
        try:
            unit, rng = range_header.split("=", 1)
            start_str, end_str = rng.split("-", 1)
            start = int(start_str) if start_str else 0
            end = int(end_str) if end_str else size - 1
        except Exception:
            raise HTTPException(416, "Invalid Range header")
        end = min(end, size - 1)
        if start > end or start >= size:
            raise HTTPException(416, "Range not satisfiable")
        chunk_size = end - start + 1

        def iterate():
            with open(path, "rb") as f:
                f.seek(start)
                remaining = chunk_size
                while remaining:
                    data = f.read(min(65536, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        return StreamingResponse(
            iterate(),
            status_code=206,
            media_type=mime,
            headers={
                "Content-Range": f"bytes {start}-{end}/{size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(chunk_size),
                "Cache-Control": "public, max-age=86400",
            },
        )

    # Non-range: stream the whole file (images, or initial video load)
    def stream_all():
        with open(path, "rb") as f:
            while True:
                data = f.read(65536)
                if not data:
                    break
                yield data

    return StreamingResponse(
        stream_all(),
        media_type=mime,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(size),
            "Cache-Control": "public, max-age=86400",
        },
    )


app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")


@app.get("/{full_path:path}")
def index(full_path: str):
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
