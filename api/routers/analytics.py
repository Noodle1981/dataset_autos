"""Endpoints analíticos agregados sobre Parquet (DuckDB)."""

from __future__ import annotations

from typing import Any

import duckdb
from fastapi import APIRouter, HTTPException, Query

from api.config import (
    EVENTO_META,
    EventoLiteral,
    MetricaLiteral,
    PersonaLiteral,
)
from api.db import (
    available_events,
    get_connection,
    get_event_filters_cached,
    get_ticker_overview_cached,
    parquet_glob,
)
from api.schemas import (
    DashboardResponse,
    DemografiaBlock,
    EventFiltersResponse,
    HealthResponse,
    KpiSummary,
    ModeloMarketItem,
    RankingItem,
    SerieMensualPoint,
    TickerItem,
    TickerResponse,
)

router = APIRouter(prefix="/api", tags=["analytics"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    eventos = available_events()
    return HealthResponse(
        status="ok" if eventos else "degraded",
        eventos_disponibles=eventos,
        duckdb_version=duckdb.__version__,
    )


@router.get("/overview/ticker", response_model=TickerResponse)
def overview_ticker(
    metrica: MetricaLiteral = Query("tramites"),
) -> TickerResponse:
    raw_items = get_ticker_overview_cached(metrica)
    items = [TickerItem(**item) for item in raw_items]
    total_global = sum(i.total for i in items)
    return TickerResponse(metrica=metrica, total_global=total_global, items=items)


@router.get("/filters/{evento}", response_model=EventFiltersResponse)
def event_filters(evento: EventoLiteral) -> EventFiltersResponse:
    try:
        data = get_event_filters_cached(evento)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Sin datos Parquet para '{evento}'")
    return EventFiltersResponse(**data)


def _build_where_clause(
    anio_desde: int,
    anio_hasta: int,
    subtipo: str | None,
    provincia: str | None,
    marca: str | None,
    tipo_persona: PersonaLiteral,
) -> tuple[str, list[Any]]:
    clauses = ["anio BETWEEN ? AND ?"]
    params: list[Any] = [anio_desde, anio_hasta]

    if subtipo:
        clauses.append("subtipo = ?")
        params.append(subtipo.strip().upper())
    if provincia:
        clauses.append("titular_domicilio_provincia = ?")
        params.append(provincia.strip().upper())
    if marca:
        clauses.append("marca_limpia = ?")
        params.append(marca.strip().upper())
    if tipo_persona != "TODAS":
        clauses.append("titular_tipo_persona = ?")
        params.append(tipo_persona)

    return " AND ".join(clauses), params


def _to_rankings(rows: list[tuple[Any, Any]], total: float) -> list[RankingItem]:
    items: list[RankingItem] = []
    for name, val in rows:
        v = float(val or 0.0)
        share = round((v / total) * 100.0, 2) if total > 0 else 0.0
        items.append(
            RankingItem(
                nombre=str(name) if name is not None else "SIN DATO",
                valor=round(v),
                share_pct=share,
            )
        )
    return items


@router.get("/dashboard/{evento}", response_model=DashboardResponse)
def get_dashboard(
    evento: EventoLiteral,
    anio_desde: int = Query(2018, ge=2018, le=2026),
    anio_hasta: int = Query(2026, ge=2018, le=2026),
    subtipo: str | None = Query(None, max_length=60),
    provincia: str | None = Query(None, max_length=80),
    marca: str | None = Query(None, max_length=80),
    tipo_persona: PersonaLiteral = Query("TODAS"),
    metrica: MetricaLiteral = Query("tramites"),
) -> DashboardResponse:
    if anio_desde > anio_hasta:
        raise HTTPException(
            status_code=422,
            detail="anio_desde no puede ser mayor que anio_hasta",
        )

    try:
        glob_path = parquet_glob(evento)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"Sin datos Parquet para '{evento}'")

    where_sql, filter_params = _build_where_clause(
        anio_desde=anio_desde,
        anio_hasta=anio_hasta,
        subtipo=subtipo,
        provincia=provincia,
        marca=marca,
        tipo_persona=tipo_persona,
    )

    weight_expr = "1.0" if metrica == "tramites" else "peso_tramite"
    agg_expr = f"SUM({weight_expr})"

    with get_connection() as con:
        # 1. KPIs globales del filtro
        kpi_row = con.execute(
            f"""
            SELECT
                COALESCE({agg_expr}, 0.0) AS total,
                COUNT(DISTINCT anio_mes) AS meses_activos,
                AVG(antiguedad_auto) AS antiguedad_prom,
                AVG(edad_titular) AS edad_prom,
                COALESCE(SUM(CASE WHEN titular_tipo_persona = 'FISICA' THEN {weight_expr} ELSE 0 END), 0.0) AS fisica_total,
                COALESCE(SUM(CASE WHEN titular_porcentaje_titularidad IS NOT NULL AND titular_porcentaje_titularidad != 100 THEN 1 ELSE 0 END), 0) AS compartida_n,
                COUNT(*) AS raw_n
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            """,
            [glob_path, *filter_params],
        ).fetchone()

        total_val = float(kpi_row[0] or 0.0)
        meses_activos = int(kpi_row[1] or 0)
        antiguedad_prom = round(float(kpi_row[2]), 1) if kpi_row[2] is not None else None
        edad_prom = round(float(kpi_row[3]), 1) if kpi_row[3] is not None else None
        fisica_total = float(kpi_row[4] or 0.0)
        compartida_n = int(kpi_row[5] or 0)
        raw_n = int(kpi_row[6] or 0)

        pct_fisica = round((fisica_total / total_val) * 100.0, 1) if total_val > 0 else 0.0
        pct_compartida = round((compartida_n / raw_n) * 100.0, 1) if raw_n > 0 else 0.0
        promedio_mensual = round(total_val / meses_activos) if meses_activos > 0 else 0

        # 2. Serie mensual + YoY del último año completo disponible en el rango
        serie_rows = con.execute(
            f"""
            SELECT anio_mes, anio, {agg_expr} AS valor
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY anio_mes, anio
            ORDER BY anio_mes
            """,
            [glob_path, *filter_params],
        ).fetchall()

        serie_mensual = [
            SerieMensualPoint(anio_mes=str(r[0]), anio=int(r[1]), valor=round(float(r[2] or 0.0)))
            for r in serie_rows
        ]

        # Calcular YoY comparando el último año completo (<=2025) con su año previo,
        # o si solo se filtró 2026, comparar 2026 (Ene-Nov) vs 2025 (Ene-Nov).
        by_year: dict[int, float] = {}
        for pt in serie_mensual:
            by_year[pt.anio] = by_year.get(pt.anio, 0.0) + pt.valor

        yoy_pct: float | None = None
        yoy_label = "Sin base comparativa"
        complete_years = sorted(y for y in by_year if y <= 2025)
        if len(complete_years) >= 2:
            y_curr, y_prev = complete_years[-1], complete_years[-2]
            if by_year[y_prev] > 0:
                yoy_pct = round(((by_year[y_curr] - by_year[y_prev]) / by_year[y_prev]) * 100.0, 1)
                yoy_label = f"{y_curr} vs {y_prev}"
        elif anio_desde == 2026 and anio_hasta == 2026:
            # Comparar Ene-Nov 2026 vs Ene-Nov 2025 con los mismos filtros no temporales
            extra_where, extra_params = _build_where_clause(
                anio_desde=2025,
                anio_hasta=2025,
                subtipo=subtipo,
                provincia=provincia,
                marca=marca,
                tipo_persona=tipo_persona,
            )
            prev_ytd = con.execute(
                f"""
                SELECT COALESCE({agg_expr}, 0.0)
                FROM read_parquet(?, hive_partitioning = true)
                WHERE {extra_where} AND anio_mes <= '2025-11'
                """,
                [glob_path, *extra_params],
            ).fetchone()[0]
            if prev_ytd and prev_ytd > 0:
                yoy_pct = round(((total_val - float(prev_ytd)) / float(prev_ytd)) * 100.0, 1)
                yoy_label = "2026 vs 2025 (Ene–Nov)"

        # 3. Top Provincias (12)
        prov_rows = con.execute(
            f"""
            SELECT COALESCE(titular_domicilio_provincia, 'SIN DATO') AS nombre, {agg_expr} AS valor
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY 2 DESC
            LIMIT 12
            """,
            [glob_path, *filter_params],
        ).fetchall()

        # 4. Top Marcas (12)
        marca_rows = con.execute(
            f"""
            SELECT COALESCE(marca_limpia, 'SIN DATO') AS nombre, {agg_expr} AS valor
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY 2 DESC
            LIMIT 12
            """,
            [glob_path, *filter_params],
        ).fetchall()

        # 5. Market Table: Top 40 Marca + Modelo Base con antigüedad promedio y YoY 2025 vs 2024
        modelo_rows = con.execute(
            f"""
            SELECT
                COALESCE(marca_limpia, 'SIN DATO') AS marca,
                COALESCE(modelo_base, 'SIN DATO') AS modelo,
                {agg_expr} AS valor,
                AVG(antiguedad_auto) AS antig_prom,
                SUM(CASE WHEN anio = 2024 THEN {weight_expr} ELSE 0 END) AS y2024,
                SUM(CASE WHEN anio = 2025 THEN {weight_expr} ELSE 0 END) AS y2025
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY 1, 2
            HAVING COUNT(*) >= 5
            ORDER BY 3 DESC
            LIMIT 40
            """,
            [glob_path, *filter_params],
        ).fetchall()

        market_modelos: list[ModeloMarketItem] = []
        for m_marca, m_modelo, m_val, m_antig, m_2024, m_2025 in modelo_rows:
            v = float(m_val or 0.0)
            y24 = float(m_2024 or 0.0)
            y25 = float(m_2025 or 0.0)
            m_yoy = round(((y25 - y24) / y24) * 100.0, 1) if y24 >= 10 else None
            market_modelos.append(
                ModeloMarketItem(
                    marca=str(m_marca),
                    modelo=str(m_modelo),
                    valor=round(v),
                    share_pct=round((v / total_val) * 100.0, 2) if total_val > 0 else 0.0,
                    antiguedad_promedio=round(float(m_antig), 1) if m_antig is not None else None,
                    yoy_2025_pct=m_yoy,
                )
            )

        # 6. Demografía (Rango etario, Género, Subtipo, Origen)
        rango_rows = con.execute(
            f"""
            SELECT COALESCE(rango_etario, 'DESCONOCIDO') AS nombre, {agg_expr} AS valor
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY CASE nombre
                WHEN '<25' THEN 1
                WHEN '25-34' THEN 2
                WHEN '35-44' THEN 3
                WHEN '45-54' THEN 4
                WHEN '55-64' THEN 5
                WHEN '65+' THEN 6
                WHEN 'NO APLICA' THEN 7
                ELSE 8
            END
            """,
            [glob_path, *filter_params],
        ).fetchall()

        genero_rows = con.execute(
            f"""
            SELECT COALESCE(titular_genero, 'NO IDENTIFICADO') AS nombre, {agg_expr} AS valor
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY 2 DESC
            """,
            [glob_path, *filter_params],
        ).fetchall()

        subtipo_rows = con.execute(
            f"""
            SELECT COALESCE(subtipo, 'OTRO') AS nombre, {agg_expr} AS valor
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY 2 DESC
            """,
            [glob_path, *filter_params],
        ).fetchall()

        origen_rows = con.execute(
            f"""
            SELECT COALESCE(automotor_origen, 'SIN DATO') AS nombre, {agg_expr} AS valor
            FROM read_parquet(?, hive_partitioning = true)
            WHERE {where_sql}
            GROUP BY 1
            ORDER BY 2 DESC
            LIMIT 6
            """,
            [glob_path, *filter_params],
        ).fetchall()

    meta = EVENTO_META[evento]
    return DashboardResponse(
        evento=evento,
        label=meta["label"],
        color=meta["color"],
        metrica=metrica,
        kpis=KpiSummary(
            total=round(total_val),
            promedio_mensual=promedio_mensual,
            meses_activos=meses_activos,
            yoy_ultimo_anio_pct=yoy_pct,
            yoy_etiqueta=yoy_label,
            antiguedad_promedio=antiguedad_prom,
            edad_promedio=edad_prom,
            pct_persona_fisica=pct_fisica,
            pct_titularidad_compartida=pct_compartida,
        ),
        serie_mensual=serie_mensual,
        top_provincias=_to_rankings(prov_rows, total_val),
        top_marcas=_to_rankings(marca_rows, total_val),
        market_modelos=market_modelos,
        demografia=DemografiaBlock(
            por_rango_etario=_to_rankings(rango_rows, total_val),
            por_genero=_to_rankings(genero_rows, total_val),
            por_subtipo=_to_rankings(subtipo_rows, total_val),
            por_origen=_to_rankings(origen_rows, total_val),
        ),
    )
