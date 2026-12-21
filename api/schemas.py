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


# ---------------------------------------------------------------------------
# Modelos Pydantic v2 para Vista 2: Predicciones 2027 (A puro vs B macro)
# ---------------------------------------------------------------------------
class ScenarioInfo(BaseModel):
    escenario: str
    descripcion: str


class PredictionSegmentsResponse(BaseModel):
    evento: str
    dimension: str
    etiquetas: list[str]
    escenarios: list[ScenarioInfo]


class PredictionSeriesPoint(BaseModel):
    anio_mes: str
    y_real: int | None = None
    y_baseline: int | None = None
    y_a: int | None = None
    y_a_low: int | None = None
    y_a_high: int | None = None
    y_b: int | None = None
    y_b_low: int | None = None
    y_b_high: int | None = None


class ModelMetricSummary(BaseModel):
    modelo: str
    variante: str
    algoritmo: str
    smape: float
    mae: float
    rmse: float
    mejora_vs_baseline_pct: float | None = None
    delta_a_menos_b_smape: float | None = None


class AblationItem(BaseModel):
    variante: str
    label: str
    smape: float
    mae: float
    delta_vs_a: float | None = None
    is_baseline: bool = False
    is_pure: bool = False
    is_selected: bool = False


class Totals2027Summary(BaseModel):
    real_2026_11m: int
    est_2026_12m: int
    proy_2027_a: int
    proy_2027_a_low: int
    proy_2027_a_high: int
    proy_2027_b_escenario: int
    proy_2027_b_base: int
    proy_2027_b_optimista: int
    proy_2027_b_pesimista: int
    crecimiento_a_pct: float | None = None
    crecimiento_b_pct: float | None = None


class SegmentForecastRow(BaseModel):
    clave: str
    label: str
    real_2026_11m: int
    est_2026_12m: int
    proy_2027_a: int
    proy_2027_b: int
    crecimiento_a_pct: float | None = None
    crecimiento_b_pct: float | None = None
    smape_a: float | None = None
    smape_b: float | None = None
    ganador: str


class PredictionDashboardResponse(BaseModel):
    evento: str
    label: str
    color: str
    dimension: str
    etiqueta: str
    escenario: str
    escenario_descripcion: str
    eval_mode: str
    algoritmo: str
    b_variante_seleccionada: str
    ganador_eval: str
    totales_2027: Totals2027Summary
    metrica_baseline: ModelMetricSummary | None = None
    metrica_a: ModelMetricSummary | None = None
    metrica_b: ModelMetricSummary | None = None
    serie: list[PredictionSeriesPoint]
    ablacion: list[AblationItem]
    ranking_segmentos: list[SegmentForecastRow]
