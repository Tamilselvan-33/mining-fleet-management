from contextlib import asynccontextmanager
import asyncio
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import (
    analytics_reports,
    auth,
    driver,
    equipment,
    events,
    integrations,
    optimization,
    road_network,
    simulator,
    ws,
)
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine
from app.core.init_db import init_db_defaults
from app.core.logging import configure_logging
from app.services.simulator import fleet_simulator
import app.models  # noqa: F401

settings = get_settings()
configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    ws.ws_manager.set_loop(asyncio.get_running_loop())
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        init_db_defaults(db)
    finally:
        db.close()
    yield
    await fleet_simulator.stop()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description=(
        "Stability-Aware Intelligent Mining Fleet Management System (SA-IMFMS). "
        "Decision-support platform for open-pit haul truck & excavator optimization, "
        "minimum-disruption reallocation (SAFR), A* routing, and intersection coordination."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error occurred.", "error": str(exc)},
    )


@app.get("/api/health", tags=["Health"])
def health_check():
    db_ok = False
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db_ok = True
        db.close()
    except Exception:
        db_ok = False
    return {
        "status": "healthy" if db_ok else "degraded",
        "database": "connected" if db_ok else "unavailable",
        "app_name": settings.APP_NAME,
    }


app.include_router(auth.router)
app.include_router(driver.router)
app.include_router(equipment.router)
app.include_router(road_network.router)
app.include_router(optimization.router)
app.include_router(events.router)
app.include_router(analytics_reports.router)
app.include_router(integrations.router)
app.include_router(simulator.router)
app.include_router(ws.router)
