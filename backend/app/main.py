import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import seed
from .database import Base, engine
from .routers import alerts, auth_routes, settings_routes, sites, teams, templates, users, webhooks

DATA_DIR = os.getenv("DATA_DIR", "./data")
CLIPS_DIR = os.path.join(DATA_DIR, "clips")
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

app = FastAPI(title="SightWatch", docs_url="/api/docs", openapi_url="/api/openapi.json")

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth_routes, users, teams, sites, templates, alerts, webhooks, settings_routes):
    app.include_router(r.router)


@app.on_event("startup")
def startup():
    Base.metadata.create_all(bind=engine)
    os.makedirs(CLIPS_DIR, exist_ok=True)
    seed.run()
    app.mount("/clips", StaticFiles(directory=CLIPS_DIR), name="clips")


app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
