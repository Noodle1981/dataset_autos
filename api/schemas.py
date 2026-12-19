"""Modelos Pydantic v2 para respuestas agregadas de la API."""

from __future__ import annotations

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    eventos_disponibles: list[str]
    duckdb_version: str


class TickerItem(BaseModel):
    evento: str
    label: str
    short: str
    color: str
    total: int
    anio_2025: int
    anio_2026_ytd: int
    yoy_2025_pct: float | None


class TickerResponse(BaseModel):
    metrica: str
    total_global: int
    items: list[TickerItem]


class EventFiltersResponse(BaseModel):
    evento: str
    anios: list[int]
    subtipos: list[str]
    provincias: list[str]
    marcas: list[str]


class KpiSummary(BaseModel):
    total: int
    promedio_mensual: int
    meses_activos: int
    yoy_ultimo_anio_pct: float | None
    yoy_etiqueta: str
    antiguedad_promedio: float | None
    edad_promedio: float | None
    pct_persona_fisica: float
    pct_titularidad_compartida: float


class SerieMensualPoint(BaseModel):
    anio_mes: str
    anio: int
    valor: int


class RankingItem(BaseModel):
    nombre: str
    valor: int
    share_pct: float


class ModeloMarketItem(BaseModel):
    marca: str
    modelo: str
    valor: int
    share_pct: float
    antiguedad_promedio: float | None
    yoy_2025_pct: float | None


class DemografiaBlock(BaseModel):
    por_rango_etario: list[RankingItem]
    por_genero: list[RankingItem]
    por_subtipo: list[RankingItem]
    por_origen: list[RankingItem]


class DashboardResponse(BaseModel):
    evento: str
    label: str
    color: str
    metrica: str
    kpis: KpiSummary
    serie_mensual: list[SerieMensualPoint]
    top_provincias: list[RankingItem]
    top_marcas: list[RankingItem]
    market_modelos: list[ModeloMarketItem]
    demografia: DemografiaBlock
