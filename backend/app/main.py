"""FastAPI entrypoint. Run: uvicorn app.main:app --app-dir backend --reload --port 8000"""

from contextlib import asynccontextmanager
import logging
import os
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.catalog.load import load_catalog
from app.db import create_tables
from app.http_guards import BodySizeLimitMiddleware, RateLimitMiddleware
from app.prism.inventory import InventoryUnavailable
from app.repositories import prism_catalogue as prism_repo
from app.repositories import prism_intelligence as prism_intel
from app.services import prism_air
from app.services.prism_ingestion import ensure_demo_catalogue_synced
from app.routes import (
    natural_language,
    city_plans,
    alternatives,
    attractions,
    date_prices,
    health,
    hotels,
    meta,
    package_options,
    packages,
    prism,
    reservations,
    saved_trips,
    speech,
    validate,
)


log = logging.getLogger(__name__)

DEFAULT_CORS_ORIGINS = "http://127.0.0.1:5173,http://localhost:5173"
WARM_SKIP_DESTINATIONS = frozenset({"bali"})


def _cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ALLOW_ORIGINS", DEFAULT_CORS_ORIGINS)
    return [o.strip() for o in raw.split(",") if o.strip()]


def _warm_remaining_destinations() -> None:
    """Background warm-up of every PRISM destination except the synchronously warmed ones."""
    try:
        names = [d.get("name") for d in prism_intel.list_destinations() if d.get("name") and d.get("counts", {}).get("canonical_hotels", 1)]
    except Exception:
        log.warning("PRISM destination warm-up could not list destinations.", exc_info=True)
        return
    for name in names:
        if name.strip().lower() in WARM_SKIP_DESTINATIONS:
            continue
        try:
            prism_repo.load_persisted_snapshot(destination=name)
        except Exception:
            log.warning("PRISM warm-up failed for destination %r.", name, exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_catalog()  # fail fast with a clear CatalogError if the dataset is invalid
    create_tables()  # SQLite file + tables for legacy packages/reservations and PRISM catalogue
    try:
        ensure_demo_catalogue_synced()  # idempotent SQLite seed of PRISM sample fixture
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            prism_repo.load_persisted_snapshot(destination="Bali")
            threading.Thread(
                target=_warm_remaining_destinations, name="prism-warmup", daemon=True
            ).start()
            threading.Thread(target=prism_air.warm, name="tbo-air-login", daemon=True).start()
    except InventoryUnavailable:
        log.warning("PRISM sample fixture unavailable at startup; PRISM endpoints will report 503 until available.")
    yield


app = FastAPI(title="Build My Holiday", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-PRISM-Stay-Source", "X-PRISM-Stay-Checked-At"],
    allow_credentials=False,
)
app.include_router(health.router, prefix="/api")
app.include_router(meta.router, prefix="/api")
app.include_router(validate.router, prefix="/api")
app.include_router(packages.router, prefix="/api")

app.include_router(reservations.router, prefix="/api")
app.include_router(date_prices.router, prefix="/api")  # Phase 7A Price Landscape (read-only)
app.include_router(alternatives.router, prefix="/api")  # trip alternatives (read-only)
app.include_router(attractions.router, prefix="/api")  # attraction details + images (read-only)
app.include_router(
    hotels.router, prefix="/api"
)  # hotel details + photos, photo credits (read-only)
app.include_router(saved_trips.router, prefix="/api")  # saved trips (bookmarks on saved packages)
app.include_router(
    package_options.router, prefix="/api"
)  # several package options; save only the chosen one

app.include_router(city_plans.router, prefix="/api")
app.include_router(natural_language.router, prefix="/api")
app.include_router(prism.router, prefix="/api")
app.include_router(speech.router, prefix="/api")
