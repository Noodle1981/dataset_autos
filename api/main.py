"""Punto de entrada FastAPI — Dataset Autos (DNRPA) Analytics Terminal."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api.config import CORS_ORIGINS, WEB_DIR
from api.routers.analytics import router as analytics_router
from api.routers.predictions import router as predictions_router

app = FastAPI(
    title="Dataset Autos (DNRPA) — Analytics & Forecast API",
    description="API agregada de trámites automotores argentinos (2018–2026) y pronósticos ML 2027 sobre DuckDB + Parquet.",
    version="1.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["Content-Type"],
)

app.include_router(analytics_router)
app.include_router(predictions_router)

if WEB_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")
