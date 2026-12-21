"""Configuración central de la API Dataset Autos (DNRPA)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PARQUET_DIR = PROJECT_ROOT / "data" / "parquet"
PREDICTIONS_DIR = PROJECT_ROOT / "data" / "predictions"
WEB_DIR = PROJECT_ROOT / "web"

EventoLiteral = Literal[
    "inscripciones",
    "transferencias",
    "prendas",
    "embargos",
    "robos",
    "bajas",
]

MetricaLiteral = Literal["tramites", "vehiculos"]
PersonaLiteral = Literal["TODAS", "FISICA", "JURIDICA"]
DimensionLiteral = Literal["global", "provincia", "marca", "rango_etario"]
EscenarioLiteral = Literal["base", "optimista", "pesimista"]
EvalModeLiteral = Literal["test_2026", "walk_forward"]

EVENTO_META: dict[str, dict[str, str]] = {
    "inscripciones": {
        "label": "Inscripciones (0 km)",
        "short": "0 KM",
        "color": "#00E676",
    },
    "transferencias": {
        "label": "Transferencias (Usados)",
        "short": "USADOS",
        "color": "#00E5FF",
    },
    "prendas": {
        "label": "Prendas",
        "short": "PRENDAS",
        "color": "#A855F7",
    },
    "embargos": {
        "label": "Embargos",
        "short": "EMBARGOS",
        "color": "#FFB020",
    },
    "robos": {
        "label": "Robos y Recuperos",
        "short": "ROBOS",
        "color": "#FF3B69",
    },
    "bajas": {
        "label": "Bajas",
        "short": "BAJAS",
        "color": "#94A3B8",
    },
}

EVENTOS_ORDEN: tuple[str, ...] = tuple(EVENTO_META.keys())

CORS_ORIGINS: list[str] = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
]
