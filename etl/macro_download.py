"""
Descarga series macro públicas (Argentina) y las guarda mensualizadas en data/macro/.

Ventana alineada con el dataset DNRPA: 2018-01 a 2026-11 (107 meses).

Fuentes (sin API key):
  - ArgentinaDatos: riesgo país (diario), dólares oficial/blue/MEP/CCL (diario), inflación mensual.
  - datos.gob.ar (API de Series de Tiempo): índice de salarios INDEC (mensual).

Uso:
    python etl/macro_download.py
    python etl/macro_download.py --salarios-id <ID_SERIE> --salarios-id-2 <ID_SERIE>
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_ROOT / "data" / "macro" / "raw"
OUT_DIR = PROJECT_ROOT / "data" / "macro"

START = "2018-01"
END = "2026-11"

ARGDATOS = "https://api.argentinadatos.com/v1"
SERIES_API = "https://apis.datos.gob.ar/series/api/series/"


def http_json(url: str, retries: int = 3, timeout: int = 120):
    last: Exception | None = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            print(f"  reintento {i + 1}/{retries} ({exc!r})")
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"No se pudo descargar {url}: {last!r}")


def save_raw(name: str, data) -> Path:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"{name}.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def monthly_from_daily(con: duckdb.DuckDBPyConnection, raw: Path, value_col: str, out_name: str) -> None:
    """Promedio y cierre mensual de una serie diaria [{fecha, <value_col>}]."""
    con.execute(
        f"""
        COPY (
            WITH d AS (
                SELECT CAST(fecha AS DATE) AS fecha, CAST({value_col} AS DOUBLE) AS v
                FROM read_json_auto('{raw.as_posix()}')
                WHERE {value_col} IS NOT NULL
            )
            SELECT
                STRFTIME(fecha, '%Y-%m') AS anio_mes,
                AVG(v) AS {out_name}_prom,
                ARG_MAX(v, fecha) AS {out_name}_cierre,
                COUNT(*) AS dias
            FROM d
            WHERE STRFTIME(fecha, '%Y-%m') BETWEEN '{START}' AND '{END}'
            GROUP BY 1
            ORDER BY 1
        ) TO '{(OUT_DIR / (out_name + '.parquet')).as_posix()}' (FORMAT PARQUET)
        """
    )


def download_riesgo_pais(con) -> None:
    print("Riesgo país...")
    data = http_json(f"{ARGDATOS}/finanzas/indices/riesgo-pais")
    raw = save_raw("riesgo_pais", data)
    monthly_from_daily(con, raw, "valor", "riesgo_pais")


def download_dolar(con, casa: str) -> None:
    print(f"Dólar {casa}...")
    data = http_json(f"{ARGDATOS}/cotizaciones/dolares/{casa}")
    raw = save_raw(f"dolar_{casa}", data)
    # Usamos 'venta' como referencia.
    monthly_from_daily(con, raw, "venta", f"dolar_{casa}")


def download_inflacion(con) -> None:
    print("Inflación mensual...")
    data = http_json(f"{ARGDATOS}/finanzas/indices/inflacion")
    raw = save_raw("inflacion", data)
    con.execute(
        f"""
        COPY (
            SELECT STRFTIME(CAST(fecha AS DATE), '%Y-%m') AS anio_mes,
                   CAST(valor AS DOUBLE) AS inflacion_mensual_pct
            FROM read_json_auto('{raw.as_posix()}')
            WHERE STRFTIME(CAST(fecha AS DATE), '%Y-%m') BETWEEN '{START}' AND '{END}'
            ORDER BY 1
        ) TO '{(OUT_DIR / 'inflacion.parquet').as_posix()}' (FORMAT PARQUET)
        """
    )


def download_serie_datosgob(con, serie_id: str, out_name: str) -> None:
    print(f"Serie datos.gob.ar {serie_id} -> {out_name}...")
    qs = urllib.parse.urlencode(
        {
            "ids": serie_id,
            "start_date": f"{START}-01",
            "end_date": f"{END}-01",
            "format": "json",
            "limit": 1000,
        }
    )
    data = http_json(f"{SERIES_API}?{qs}")
    rows = [{"fecha": r[0], "valor": r[1]} for r in data.get("data", [])]
    raw = save_raw(out_name, rows)
    con.execute(
        f"""
        COPY (
            SELECT STRFTIME(CAST(fecha AS DATE), '%Y-%m') AS anio_mes,
                   CAST(valor AS DOUBLE) AS {out_name}
            FROM read_json_auto('{raw.as_posix()}')
            WHERE valor IS NOT NULL
            ORDER BY 1
        ) TO '{(OUT_DIR / (out_name + '.parquet')).as_posix()}' (FORMAT PARQUET)
        """
    )


def build_panel(con) -> None:
    """Une todas las series en data/macro/macro_mensual.parquet (107 meses)."""
    parts = sorted(p.stem for p in OUT_DIR.glob("*.parquet") if p.stem != "macro_mensual")
    print("Series disponibles:", parts)
    select_cols = ["m.anio_mes"]
    joins = []
    for p in parts:
        cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{(OUT_DIR / (p + '.parquet')).as_posix()}'").fetchall()]
        for c in cols:
            if c in ("anio_mes", "dias"):
                continue
            select_cols.append(f"{p}.{c}")
        joins.append(f"LEFT JOIN '{(OUT_DIR / (p + '.parquet')).as_posix()}' AS {p} USING (anio_mes)")
    # Calendario completo de 107 meses
    con.execute(
        f"""
        COPY (
            WITH m AS (
                SELECT STRFTIME(d, '%Y-%m') AS anio_mes
                FROM generate_series(DATE '{START}-01', DATE '{END}-01', INTERVAL 1 MONTH) AS t(d)
            )
            SELECT {', '.join(select_cols)}
            FROM m
            {' '.join(joins)}
            ORDER BY 1
        ) TO '{(OUT_DIR / 'macro_mensual.parquet').as_posix()}' (FORMAT PARQUET)
        """
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--salarios-id", default=None, help="ID de serie datos.gob.ar (índice de salarios)")
    ap.add_argument("--salarios-id-2", default=None, help="ID opcional de una segunda serie salarial")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()

    download_riesgo_pais(con)
    for casa in ("oficial", "blue", "bolsa", "contadoconliqui"):
        try:
            download_dolar(con, casa)
        except Exception as exc:  # noqa: BLE001
            print(f"  (omitido dólar {casa}: {exc})")
    try:
        download_inflacion(con)
    except Exception as exc:  # noqa: BLE001
        print(f"  (omitida inflación: {exc})")

    if args.salarios_id:
        download_serie_datosgob(con, args.salarios_id, "indice_salarios")
    if args.salarios_id_2:
        download_serie_datosgob(con, args.salarios_id_2, "indice_salarios_2")

    build_panel(con)

    n, nulls = con.execute(
        f"SELECT COUNT(*), COUNT(*) FILTER (WHERE riesgo_pais_prom IS NULL) FROM '{(OUT_DIR / 'macro_mensual.parquet').as_posix()}'"
    ).fetchone()
    print(f"\nPanel macro_mensual.parquet: {n} meses ({START} a {END}); riesgo país sin dato en {nulls} meses.")


if __name__ == "__main__":
    main()
