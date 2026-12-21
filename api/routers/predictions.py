"""Endpoints de predicciones ML 2027 (Modelo A puro vs Modelo B macro)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from api.config import (
    EVENTO_META,
    EVENTOS_ORDEN,
    PREDICTIONS_DIR,
    DimensionLiteral,
    EscenarioLiteral,
    EvalModeLiteral,
    EventoLiteral,
)
from api.db import get_connection
from api.schemas import (
    AblationItem,
    ModelMetricSummary,
    PredictionDashboardResponse,
    PredictionSegmentsResponse,
    PredictionSeriesPoint,
    ScenarioInfo,
    SegmentForecastRow,
    Totals2027Summary,
)

router = APIRouter(prefix="/api/predictions", tags=["predictions"])

ABLATION_LABELS: dict[str, str] = {
    "naive_estacional": "Baseline estacional",
    "A_puro": "Modelo A (Puro)",
    "B_dolar": "A + Dólar y Brecha",
    "B_riesgo_pais": "A + Riesgo País",
    "B_inflacion": "A + Inflación",
    "B_salarios": "A + Salarios",
    "B_todo": "A + Todas las Macro",
}

DEFAULT_SCENARIO_DESC: dict[str, str] = {
    "base": "Estabilidad moderada: inf 1.8%/m, dólar +1.5%/m, brecha ~2%, RP→650, sal. real +0.2%/m",
    "optimista": "Desinflación y compresión de riesgo: inf→1.1%/m, dólar +1.0%/m, brecha ~1%, RP→400, sal. real +0.8%/m",
    "pesimista": "Estrés cambiario: inf→3.5%/m, dólar of +3.8%/m, brecha→25%, RP→1200, sal. real -0.8%/m",
}


def _pred_file(modelo: str, evento: str) -> Path:
    if evento not in EVENTO_META:
        raise HTTPException(status_code=422, detail="Evento inválido")
    if modelo not in ("A", "B"):
        raise HTTPException(status_code=422, detail="Modelo inválido")
    path = PREDICTIONS_DIR / f"modelo={modelo}" / evento / "predicciones.parquet"
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Sin predicciones de Modelo {modelo} para '{evento}'",
        )
    return path


def _ablation_file(evento: str) -> Path:
    path = PREDICTIONS_DIR / "modelo=B" / evento / "ablacion.parquet"
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail=f"Sin resultados de ablación para '{evento}'",
        )
    return path


def _metrics_file() -> Path:
    path = PREDICTIONS_DIR / "metricas.parquet"
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Sin archivo de métricas de modelos",
        )
    return path


@lru_cache(maxsize=1)
def _load_scenarios_cached() -> tuple[tuple[str, str], ...]:
    path = PREDICTIONS_DIR / "escenarios_macro_2027.parquet"
    if not path.is_file():
        return tuple(DEFAULT_SCENARIO_DESC.items())
    with get_connection() as con:
        rows = con.execute(
            """
            SELECT DISTINCT escenario, descripcion
            FROM read_parquet(?)
            ORDER BY CASE escenario
                WHEN 'base' THEN 1
                WHEN 'optimista' THEN 2
                WHEN 'pesimista' THEN 3
                ELSE 4
            END
            """,
            [path.as_posix()],
        ).fetchall()
    if not rows:
        return tuple(DEFAULT_SCENARIO_DESC.items())
    return tuple((str(r[0]), str(r[1])) for r in rows)


def _get_dimension_labels(evento: str, dimension: str) -> list[str]:
    if dimension == "global":
        return ["TOTAL"]
    path_a = _pred_file("A", evento)
    with get_connection() as con:
        rows = con.execute(
            """
            SELECT etiqueta, COALESCE(SUM(CASE WHEN tipo = 'historico' AND anio_mes LIKE '2026-%' THEN y ELSE 0 END), 0) AS vol26
            FROM read_parquet(?)
            WHERE dimension = ?
            GROUP BY etiqueta
            ORDER BY vol26 DESC, etiqueta ASC
            """,
            [path_a.as_posix(), dimension],
        ).fetchall()
    return [str(r[0]) for r in rows]


def _pick_winner(smape_a: float | None, smape_b: float | None) -> str:
    if smape_a is None and smape_b is None:
        return "EMPATE"
    if smape_a is None:
        return "B"
    if smape_b is None:
        return "A"
    if smape_b < smape_a - 0.05:
        return "B"
    if smape_a < smape_b - 0.05:
        return "A"
    return "EMPATE"


def _round_opt_int(val: Any) -> int | None:
    if val is None:
        return None
    f = float(val)
    if f != f:  # NaN check
        return None
    return round(f)


def _pct_growth(future: float, base: float) -> float | None:
    if base <= 0:
        return None
    return round(((future - base) / base) * 100.0, 1)


def _row_to_metric(row: tuple[Any, ...] | None) -> ModelMetricSummary | None:
    if row is None:
        return None
    mejora = round(float(row[6]), 1) if row[6] is not None and float(row[6]) == float(row[6]) else None
    delta = round(float(row[7]), 2) if row[7] is not None and float(row[7]) == float(row[7]) else None
    return ModelMetricSummary(
        modelo=str(row[0]),
        variante=str(row[1]),
        algoritmo=str(row[2]),
        smape=round(float(row[3]), 2),
        mae=round(float(row[4]), 1),
        rmse=round(float(row[5]), 1),
        mejora_vs_baseline_pct=mejora,
        delta_a_menos_b_smape=delta,
    )


@router.get("/segments/{evento}", response_model=PredictionSegmentsResponse)
def get_prediction_segments(
    evento: EventoLiteral,
    dimension: DimensionLiteral = Query("global"),
) -> PredictionSegmentsResponse:
    etiquetas = _get_dimension_labels(evento, dimension)
    scenarios = [
        ScenarioInfo(escenario=k, descripcion=v)
        for k, v in _load_scenarios_cached()
    ]
    return PredictionSegmentsResponse(
        evento=evento,
        dimension=dimension,
        etiquetas=etiquetas,
        escenarios=scenarios,
    )


@router.get("/dashboard/{evento}", response_model=PredictionDashboardResponse)
def get_prediction_dashboard(
    evento: EventoLiteral,
    dimension: DimensionLiteral = Query("global"),
    etiqueta: str = Query("TOTAL", max_length=80),
    escenario: EscenarioLiteral = Query("base"),
    eval_mode: EvalModeLiteral = Query("test_2026"),
    desde: str = Query("2023-01", pattern=r"^\d{4}-\d{2}$"),
) -> PredictionDashboardResponse:
    path_a = _pred_file("A", evento)
    path_b = _pred_file("B", evento)
    path_ab = _ablation_file(evento)
    path_m = _metrics_file()

    # Resolver etiqueta válida (fallback limpio si se cambia de dimensión)
    if dimension == "global":
        etiqueta_res = "TOTAL"
    else:
        valid_labels = _get_dimension_labels(evento, dimension)
        if not valid_labels:
            raise HTTPException(status_code=404, detail="Sin segmentos disponibles")
        req_et = etiqueta.strip()
        etiqueta_res = req_et if req_et in valid_labels else valid_labels[0]

    scenarios_map = dict(_load_scenarios_cached())
    escenario_desc = scenarios_map.get(escenario, DEFAULT_SCENARIO_DESC[escenario])

    with get_connection() as con:
        # 1. Serie unificada Real + Baseline + Modelo A + Modelo B
        serie_rows = con.execute(
            """
            WITH a_hist AS (
                SELECT anio_mes, y AS y_real
                FROM read_parquet(?)
                WHERE dimension = ? AND etiqueta = ? AND tipo = 'historico' AND anio_mes >= ?
            ),
            a_pred AS (
                SELECT anio_mes, y_pred AS y_a, y_pred_low AS y_a_low, y_pred_high AS y_a_high, y_baseline
                FROM read_parquet(?)
                WHERE dimension = ? AND etiqueta = ?
                  AND tipo IN (?, 'forecast_2027')
                  AND anio_mes >= ?
            ),
            b_pred AS (
                SELECT anio_mes, y_pred AS y_b, y_pred_low AS y_b_low, y_pred_high AS y_b_high
                FROM read_parquet(?)
                WHERE dimension = ? AND etiqueta = ?
                  AND ((tipo = ?) OR (tipo = 'forecast_2027' AND escenario = ?))
                  AND anio_mes >= ?
            ),
            all_months AS (
                SELECT anio_mes FROM a_hist
                UNION
                SELECT anio_mes FROM a_pred
                UNION
                SELECT anio_mes FROM b_pred
            )
            SELECT
                m.anio_mes,
                ah.y_real,
                ap.y_baseline,
                ap.y_a,
                ap.y_a_low,
                ap.y_a_high,
                bp.y_b,
                bp.y_b_low,
                bp.y_b_high
            FROM all_months m
            LEFT JOIN a_hist ah ON ah.anio_mes = m.anio_mes
            LEFT JOIN a_pred ap ON ap.anio_mes = m.anio_mes
            LEFT JOIN b_pred bp ON bp.anio_mes = m.anio_mes
            ORDER BY m.anio_mes
            """,
            [
                path_a.as_posix(), dimension, etiqueta_res, desde,
                path_a.as_posix(), dimension, etiqueta_res, eval_mode, desde,
                path_b.as_posix(), dimension, etiqueta_res, eval_mode, escenario, desde,
            ],
        ).fetchall()

        serie = [
            PredictionSeriesPoint(
                anio_mes=str(r[0]),
                y_real=_round_opt_int(r[1]),
                y_baseline=_round_opt_int(r[2]),
                y_a=_round_opt_int(r[3]),
                y_a_low=_round_opt_int(r[4]),
                y_a_high=_round_opt_int(r[5]),
                y_b=_round_opt_int(r[6]),
                y_b_low=_round_opt_int(r[7]),
                y_b_high=_round_opt_int(r[8]),
            )
            for r in serie_rows
        ]

        # 2. Totales 2026 / 2027 (A y los 3 escenarios de B)
        tot_a_row = con.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN tipo = 'historico' AND anio_mes LIKE '2026-%' THEN y ELSE 0 END), 0.0) AS real_26_11,
                COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes = '2026-12' THEN y_pred ELSE 0 END), 0.0) AS proy_26_12,
                COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes LIKE '2027-%' THEN y_pred ELSE 0 END), 0.0) AS proy_27_a,
                COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes LIKE '2027-%' THEN y_pred_low ELSE 0 END), 0.0) AS proy_27_a_low,
                COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes LIKE '2027-%' THEN y_pred_high ELSE 0 END), 0.0) AS proy_27_a_high,
                MAX(algoritmo) AS algoritmo
            FROM read_parquet(?)
            WHERE dimension = ? AND etiqueta = ?
            """,
            [path_a.as_posix(), dimension, etiqueta_res],
        ).fetchone()

        b_sc_rows = con.execute(
            """
            SELECT escenario, SUM(y_pred) AS tot27, MAX(variante) AS variante
            FROM read_parquet(?)
            WHERE dimension = ? AND etiqueta = ? AND tipo = 'forecast_2027' AND anio_mes LIKE '2027-%'
            GROUP BY escenario
            """,
            [path_b.as_posix(), dimension, etiqueta_res],
        ).fetchall()

        b_by_sc = {str(r[0]): float(r[1] or 0.0) for r in b_sc_rows}
        b_var_sel = str(b_sc_rows[0][2]) if b_sc_rows else "B_seleccionado"

        real_26_11 = float(tot_a_row[0] or 0.0)
        est_26_12m = real_26_11 + float(tot_a_row[1] or 0.0)
        proy_27_a = float(tot_a_row[2] or 0.0)
        proy_27_a_low = float(tot_a_row[3] or 0.0)
        proy_27_a_high = float(tot_a_row[4] or 0.0)
        algoritmo = str(tot_a_row[5] or "ridge")

        b_base = b_by_sc.get("base", 0.0)
        b_opt = b_by_sc.get("optimista", 0.0)
        b_pes = b_by_sc.get("pesimista", 0.0)
        b_esc = b_by_sc.get(escenario, b_base)

        totales = Totals2027Summary(
            real_2026_11m=round(real_26_11),
            est_2026_12m=round(est_26_12m),
            proy_2027_a=round(proy_27_a),
            proy_2027_a_low=round(proy_27_a_low),
            proy_2027_a_high=round(proy_27_a_high),
            proy_2027_b_escenario=round(b_esc),
            proy_2027_b_base=round(b_base),
            proy_2027_b_optimista=round(b_opt),
            proy_2027_b_pesimista=round(b_pes),
            crecimiento_a_pct=_pct_growth(proy_27_a, est_26_12m),
            crecimiento_b_pct=_pct_growth(b_esc, est_26_12m),
        )

        # 3. Métricas del segmento seleccionado (Baseline, A_puro, B_seleccionado)
        m_rows = con.execute(
            """
            SELECT modelo, variante, algoritmo, smape, mae, rmse,
                   mejora_vs_baseline_smape_pct, delta_smape_a_menos_b
            FROM read_parquet(?)
            WHERE evento = ? AND dimension = ? AND etiqueta = ? AND eval_mode = ?
              AND variante IN ('naive_estacional', 'A_puro', 'B_seleccionado')
            """,
            [path_m.as_posix(), evento, dimension, etiqueta_res, eval_mode],
        ).fetchall()
        m_by_var = {str(r[1]): r for r in m_rows}

        metrica_base = _row_to_metric(m_by_var.get("naive_estacional"))
        metrica_a = _row_to_metric(m_by_var.get("A_puro"))
        metrica_b = _row_to_metric(m_by_var.get("B_seleccionado"))
        if metrica_b is not None:
            metrica_b.variante = b_var_sel

        ganador_eval = _pick_winner(
            metrica_a.smape if metrica_a else None,
            metrica_b.smape if metrica_b else None,
        )

        # 4. Ablación de la dimensión (con Baseline estacional como referencia)
        ab_rows = con.execute(
            """
            SELECT variante, smape, mae
            FROM read_parquet(?)
            WHERE dimension = ? AND eval_mode = ?
            """,
            [path_ab.as_posix(), dimension, eval_mode],
        ).fetchall()

        base_et = "TOTAL" if dimension == "global" else "__RESUMEN_PONDERADO__"
        base_ab_row = con.execute(
            """
            SELECT smape, mae
            FROM read_parquet(?)
            WHERE evento = ? AND dimension = ? AND etiqueta = ?
              AND eval_mode = ? AND variante = 'naive_estacional'
            """,
            [path_m.as_posix(), evento, dimension, base_et, eval_mode],
        ).fetchone()

        a_ref_smape = next((float(r[1]) for r in ab_rows if str(r[0]) == "A_puro"), None)
        ablacion: list[AblationItem] = []
        for var_name, smape_v, mae_v in ab_rows:
            v_str = str(var_name)
            sm = float(smape_v)
            delta = (
                round(a_ref_smape - sm, 2)
                if a_ref_smape is not None and v_str != "A_puro"
                else None
            )
            ablacion.append(
                AblationItem(
                    variante=v_str,
                    label=ABLATION_LABELS.get(v_str, v_str),
                    smape=round(sm, 2),
                    mae=round(float(mae_v), 1),
                    delta_vs_a=delta,
                    is_baseline=False,
                    is_pure=(v_str == "A_puro"),
                    is_selected=(v_str == b_var_sel),
                )
            )

        if base_ab_row is not None:
            b_sm = float(base_ab_row[0])
            ablacion.append(
                AblationItem(
                    variante="naive_estacional",
                    label=ABLATION_LABELS["naive_estacional"],
                    smape=round(b_sm, 2),
                    mae=round(float(base_ab_row[1]), 1),
                    delta_vs_a=round(a_ref_smape - b_sm, 2) if a_ref_smape is not None else None,
                    is_baseline=True,
                    is_pure=False,
                    is_selected=False,
                )
            )
        ablacion.sort(key=lambda x: x.smape)

        # 5. Ranking de segmentos (si global -> los 6 eventos; si no -> todas las etiquetas)
        ranking: list[SegmentForecastRow] = []
        if dimension == "global":
            for ev in EVENTOS_ORDEN:
                pa_ev = PREDICTIONS_DIR / "modelo=A" / ev / "predicciones.parquet"
                pb_ev = PREDICTIONS_DIR / "modelo=B" / ev / "predicciones.parquet"
                if not pa_ev.is_file() or not pb_ev.is_file():
                    continue
                ra = con.execute(
                    """
                    SELECT
                        COALESCE(SUM(CASE WHEN tipo = 'historico' AND anio_mes LIKE '2026-%' THEN y ELSE 0 END), 0.0),
                        COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes = '2026-12' THEN y_pred ELSE 0 END), 0.0),
                        COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes LIKE '2027-%' THEN y_pred ELSE 0 END), 0.0)
                    FROM read_parquet(?)
                    WHERE dimension = 'global' AND etiqueta = 'TOTAL'
                    """,
                    [pa_ev.as_posix()],
                ).fetchone()
                rb = con.execute(
                    """
                    SELECT COALESCE(SUM(y_pred), 0.0)
                    FROM read_parquet(?)
                    WHERE dimension = 'global' AND etiqueta = 'TOTAL'
                      AND tipo = 'forecast_2027' AND escenario = ? AND anio_mes LIKE '2027-%'
                    """,
                    [pb_ev.as_posix(), escenario],
                ).fetchone()
                rm = con.execute(
                    """
                    SELECT variante, smape
                    FROM read_parquet(?)
                    WHERE evento = ? AND dimension = 'global' AND etiqueta = 'TOTAL'
                      AND eval_mode = ? AND variante IN ('A_puro', 'B_seleccionado')
                    """,
                    [path_m.as_posix(), ev, eval_mode],
                ).fetchall()
                rm_map = {str(x[0]): round(float(x[1]), 2) for x in rm}
                r26 = float(ra[0] or 0.0)
                e26 = r26 + float(ra[1] or 0.0)
                p27a = float(ra[2] or 0.0)
                p27b = float(rb[0] or 0.0)
                sa = rm_map.get("A_puro")
                sb = rm_map.get("B_seleccionado")
                ranking.append(
                    SegmentForecastRow(
                        clave=ev,
                        label=EVENTO_META[ev]["label"],
                        real_2026_11m=round(r26),
                        est_2026_12m=round(e26),
                        proy_2027_a=round(p27a),
                        proy_2027_b=round(p27b),
                        crecimiento_a_pct=_pct_growth(p27a, e26),
                        crecimiento_b_pct=_pct_growth(p27b, e26),
                        smape_a=sa,
                        smape_b=sb,
                        ganador=_pick_winner(sa, sb),
                    )
                )
        else:
            seg_rows = con.execute(
                """
                WITH a_agg AS (
                    SELECT
                        etiqueta,
                        COALESCE(SUM(CASE WHEN tipo = 'historico' AND anio_mes LIKE '2026-%' THEN y ELSE 0 END), 0.0) AS r26,
                        COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes = '2026-12' THEN y_pred ELSE 0 END), 0.0) AS p26_12,
                        COALESCE(SUM(CASE WHEN tipo = 'forecast_2027' AND anio_mes LIKE '2027-%' THEN y_pred ELSE 0 END), 0.0) AS p27_a
                    FROM read_parquet(?)
                    WHERE dimension = ?
                    GROUP BY etiqueta
                ),
                b_agg AS (
                    SELECT etiqueta, COALESCE(SUM(y_pred), 0.0) AS p27_b
                    FROM read_parquet(?)
                    WHERE dimension = ? AND tipo = 'forecast_2027' AND escenario = ? AND anio_mes LIKE '2027-%'
                    GROUP BY etiqueta
                ),
                m_a AS (
                    SELECT etiqueta, smape AS smape_a
                    FROM read_parquet(?)
                    WHERE evento = ? AND dimension = ? AND eval_mode = ? AND variante = 'A_puro'
                ),
                m_b AS (
                    SELECT etiqueta, smape AS smape_b
                    FROM read_parquet(?)
                    WHERE evento = ? AND dimension = ? AND eval_mode = ? AND variante = 'B_seleccionado'
                )
                SELECT a.etiqueta, a.r26, a.p26_12, a.p27_a, b.p27_b, ma.smape_a, mb.smape_b
                FROM a_agg a
                LEFT JOIN b_agg b ON b.etiqueta = a.etiqueta
                LEFT JOIN m_a ma ON ma.etiqueta = a.etiqueta
                LEFT JOIN m_b mb ON mb.etiqueta = a.etiqueta
                ORDER BY a.p27_a DESC
                """,
                [
                    path_a.as_posix(), dimension,
                    path_b.as_posix(), dimension, escenario,
                    path_m.as_posix(), evento, dimension, eval_mode,
                    path_m.as_posix(), evento, dimension, eval_mode,
                ],
            ).fetchall()
            for r in seg_rows:
                et = str(r[0])
                r26 = float(r[1] or 0.0)
                e26 = r26 + float(r[2] or 0.0)
                p27a = float(r[3] or 0.0)
                p27b = float(r[4] or 0.0)
                sa = round(float(r[5]), 2) if r[5] is not None else None
                sb = round(float(r[6]), 2) if r[6] is not None else None
                ranking.append(
                    SegmentForecastRow(
                        clave=et,
                        label=et,
                        real_2026_11m=round(r26),
                        est_2026_12m=round(e26),
                        proy_2027_a=round(p27a),
                        proy_2027_b=round(p27b),
                        crecimiento_a_pct=_pct_growth(p27a, e26),
                        crecimiento_b_pct=_pct_growth(p27b, e26),
                        smape_a=sa,
                        smape_b=sb,
                        ganador=_pick_winner(sa, sb),
                    )
                )

    meta = EVENTO_META[evento]
    return PredictionDashboardResponse(
        evento=evento,
        label=meta["label"],
        color=meta["color"],
        dimension=dimension,
        etiqueta=etiqueta_res,
        escenario=escenario,
        escenario_descripcion=escenario_desc,
        eval_mode=eval_mode,
        algoritmo=algoritmo,
        b_variante_seleccionada=b_var_sel,
        ganador_eval=ganador_eval,
        totales_2027=totales,
        metrica_baseline=metrica_base,
        metrica_a=metrica_a,
        metrica_b=metrica_b,
        serie=serie,
        ablacion=ablacion,
        ranking_segmentos=ranking,
    )
