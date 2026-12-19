"""Acceso seguro de solo lectura a los Parquet mediante DuckDB."""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

import duckdb

from api.config import EVENTO_META, EVENTOS_ORDEN, PARQUET_DIR


@contextmanager
def get_connection() -> Iterator[duckdb.DuckDBPyConnection]:
    """Crea una conexión DuckDB liviana por request (thread-safe)."""
    con = duckdb.connect(database=":memory:")
    try:
        yield con
    finally:
        con.close()


def parquet_glob(evento: str) -> str:
    """Devuelve el patrón POSIX de Parquet para un evento validado."""
    if evento not in EVENTO_META:
        raise ValueError(f"Evento inválido: {evento}")
    ev_dir = PARQUET_DIR / evento
    if not ev_dir.is_dir():
        raise FileNotFoundError(f"No existe el directorio Parquet para {evento}")
    return (ev_dir / "**" / "*.parquet").as_posix()


def available_events() -> list[str]:
    """Lista los eventos que tienen archivos Parquet disponibles."""
    found: list[str] = []
    for ev in EVENTOS_ORDEN:
        ev_dir = PARQUET_DIR / ev
        if ev_dir.is_dir() and any(ev_dir.rglob("*.parquet")):
            found.append(ev)
    return found


@lru_cache(maxsize=4)
def get_ticker_overview_cached(metrica: str = "tramites") -> list[dict[str, Any]]:
    """Resumen global de los 6 eventos para la barra ticker (cacheado en memoria)."""
    agg_expr = "COUNT(*)::DOUBLE" if metrica == "tramites" else "SUM(peso_tramite)::DOUBLE"
    results: list[dict[str, Any]] = []

    with get_connection() as con:
        for ev in available_events():
            glob_path = parquet_glob(ev)
            row = con.execute(
                f"""
                SELECT
                    {agg_expr} AS total,
                    SUM(CASE WHEN anio = 2024 THEN { '1.0' if metrica == 'tramites' else 'peso_tramite' } ELSE 0 END) AS y2024,
                    SUM(CASE WHEN anio = 2025 THEN { '1.0' if metrica == 'tramites' else 'peso_tramite' } ELSE 0 END) AS y2025,
                    SUM(CASE WHEN anio = 2026 THEN { '1.0' if metrica == 'tramites' else 'peso_tramite' } ELSE 0 END) AS y2026
                FROM read_parquet(?, hive_partitioning = true)
                """,
                [glob_path],
            ).fetchone()

            total = round(float(row[0] or 0.0))
            y2024 = float(row[1] or 0.0)
            y2025 = float(row[2] or 0.0)
            y2026 = round(float(row[3] or 0.0))
            yoy_2025 = round(((y2025 - y2024) / y2024) * 100.0, 2) if y2024 > 0 else None

            meta = EVENTO_META[ev]
            results.append(
                {
                    "evento": ev,
                    "label": meta["label"],
                    "short": meta["short"],
                    "color": meta["color"],
                    "total": total,
                    "anio_2025": round(y2025),
                    "anio_2026_ytd": y2026,
                    "yoy_2025_pct": yoy_2025,
                }
            )

    return results


@lru_cache(maxsize=16)
def get_event_filters_cached(evento: str) -> dict[str, Any]:
    """Opciones de filtro (subtipos, provincias, top marcas, años) para un evento."""
    glob_path = parquet_glob(evento)
    with get_connection() as con:
        anios = [
            int(r[0])
            for r in con.execute(
                """
                SELECT DISTINCT anio
                FROM read_parquet(?, hive_partitioning = true)
                ORDER BY anio
                """,
                [glob_path],
            ).fetchall()
        ]
        subtipos = [
            str(r[0])
            for r in con.execute(
                """
                SELECT subtipo, COUNT(*) AS n
                FROM read_parquet(?, hive_partitioning = true)
                WHERE subtipo IS NOT NULL
                GROUP BY 1
                ORDER BY 2 DESC
                """,
                [glob_path],
            ).fetchall()
        ]
        provincias = [
            str(r[0])
            for r in con.execute(
                """
                SELECT titular_domicilio_provincia, COUNT(*) AS n
                FROM read_parquet(?, hive_partitioning = true)
                WHERE titular_domicilio_provincia IS NOT NULL
                GROUP BY 1
                ORDER BY 2 DESC
                """,
                [glob_path],
            ).fetchall()
        ]
        marcas = [
            str(r[0])
            for r in con.execute(
                """
                SELECT marca_limpia, COUNT(*) AS n
                FROM read_parquet(?, hive_partitioning = true)
                WHERE marca_limpia IS NOT NULL
                GROUP BY 1
                ORDER BY 2 DESC
                LIMIT 100
                """,
                [glob_path],
            ).fetchall()
        ]

    return {
        "evento": evento,
        "anios": anios,
        "subtipos": subtipos,
        "provincias": provincias,
        "marcas": marcas,
    }
