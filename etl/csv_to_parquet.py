"""
ETL: Convierte los CSV crudos de DNRPA a Parquet particionado por año usando DuckDB.

Uso:
    python etl/csv_to_parquet.py --evento bajas
    python etl/csv_to_parquet.py --evento bajas --evento robos
    python etl/csv_to_parquet.py --all
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import time
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW_CANDIDATES = [
    PROJECT_ROOT / "data" / "dataset_autos",
    PROJECT_ROOT,
]
DEFAULT_OUT_DIR = PROJECT_ROOT / "data" / "parquet"
EVENTOS_VALIDOS = [
    "bajas",
    "robos",
    "embargos",
    "prendas",
    "inscripciones",
    "transferencias",
]


def resolve_raw_dir(evento: str, raw_root: Path | None = None) -> Path:
    """Encuentra la carpeta de CSV crudos para un evento."""
    if raw_root is not None:
        candidate = raw_root / evento
        if candidate.is_dir():
            return candidate
        raise FileNotFoundError(f"No se encontró la carpeta: {candidate}")

    for base in DEFAULT_RAW_CANDIDATES:
        candidate = base / evento
        if candidate.is_dir():
            return candidate

    raise FileNotFoundError(
        f"No se encontró la carpeta '{evento}' en {[str(p) for p in DEFAULT_RAW_CANDIDATES]}"
    )


def get_dir_size_mb(paths: list[Path]) -> float:
    return sum(p.stat().st_size for p in paths if p.is_file()) / (1024 * 1024)


def build_etl_sql(evento: str, csv_files: list[str], available_cols: set[str]) -> str:
    """Construye la consulta SQL de normalización en DuckDB."""
    has_prov_indec = "titular_domicilio_provincia_indec_id" in available_cols
    has_prov_id = "titular_domicilio_provincia_id" in available_cols
    has_pais_indec = "titular_pais_nacimiento_indec_id" in available_cols
    has_pais_id = "titular_pais_nacimiento_id" in available_cols

    if has_prov_id and has_prov_indec:
        prov_id_expr = "COALESCE(NULLIF(TRIM(titular_domicilio_provincia_id), ''), NULLIF(TRIM(titular_domicilio_provincia_indec_id), ''))"
    elif has_prov_id:
        prov_id_expr = "NULLIF(TRIM(titular_domicilio_provincia_id), '')"
    elif has_prov_indec:
        prov_id_expr = "NULLIF(TRIM(titular_domicilio_provincia_indec_id), '')"
    else:
        prov_id_expr = "NULL::VARCHAR"

    if has_pais_id and has_pais_indec:
        pais_id_expr = "COALESCE(NULLIF(TRIM(titular_pais_nacimiento_id), ''), NULLIF(TRIM(titular_pais_nacimiento_indec_id), ''))"
    elif has_pais_id:
        pais_id_expr = "NULLIF(TRIM(titular_pais_nacimiento_id), '')"
    elif has_pais_indec:
        pais_id_expr = "NULLIF(TRIM(titular_pais_nacimiento_indec_id), '')"
    else:
        pais_id_expr = "NULL::VARCHAR"

    files_sql = ", ".join("'" + f.replace("'", "''") + "'" for f in csv_files)

    # Normalización de provincias a nombres estándar (mayúsculas sin tildes)
    def norm_prov(col: str) -> str:
        return f"""
        CASE
            WHEN norm_txt({col}) IN (
                'CABA', 'C.A.B.A.', 'CAPITAL FEDERAL',
                'C.AUTONOMA DE BS.AS', 'C.AUTONOMA DE BS.AS.',
                'CIUDAD AUTONOMA DE BS.AS.', 'CIUDAD AUTONOMA DE BUENOS AIRES',
                'CIUDAD DE BUENOS AIRES'
            ) OR norm_txt({col}) LIKE 'C.AUTONOMA%'
                THEN 'CIUDAD AUTONOMA DE BUENOS AIRES'
            WHEN norm_txt({col}) IN ('SGO.DEL ESTERO', 'SGO. DEL ESTERO', 'SANTIAGO DEL ESTERO')
                THEN 'SANTIAGO DEL ESTERO'
            WHEN norm_txt({col}) LIKE 'TIERRA DEL FUEGO%' OR norm_txt({col}) LIKE 'T.DEL FUEGO%' OR norm_txt({col}) LIKE 'T. DEL FUEGO%'
                THEN 'TIERRA DEL FUEGO'
            ELSE norm_txt({col})
        END
        """

    return f"""
    WITH raw AS (
        SELECT *
        FROM read_csv(
            [{files_sql}],
            all_varchar = true,
            union_by_name = true,
            header = true,
            delim = ',',
            quote = '"',
            escape = '"',
            null_padding = true,
            filename = true
        )
    ),
    typed AS (
        SELECT
            '{evento}'::VARCHAR AS evento,
            norm_txt(tramite_tipo) AS tramite_tipo,
            TRY_CAST(TRIM(tramite_fecha) AS DATE) AS tramite_fecha,
            TRY_CAST(TRIM(fecha_inscripcion_inicial) AS DATE) AS fecha_inscripcion_inicial,
            NULLIF(TRIM(registro_seccional_codigo), '') AS registro_seccional_codigo,
            norm_txt(registro_seccional_descripcion) AS registro_seccional_descripcion,
            {norm_prov('registro_seccional_provincia')} AS registro_seccional_provincia,
            norm_txt(automotor_origen) AS automotor_origen,
            TRY_CAST(NULLIF(TRIM(automotor_anio_modelo), '') AS INTEGER) AS automotor_anio_modelo,
            NULLIF(TRIM(automotor_tipo_codigo), '') AS automotor_tipo_codigo,
            norm_txt(automotor_tipo_descripcion) AS automotor_tipo_descripcion,
            NULLIF(TRIM(automotor_marca_codigo), '') AS automotor_marca_codigo,
            norm_txt(automotor_marca_descripcion) AS automotor_marca_descripcion,
            NULLIF(TRIM(automotor_modelo_codigo), '') AS automotor_modelo_codigo,
            norm_txt(automotor_modelo_descripcion) AS automotor_modelo_descripcion,
            NULLIF(TRIM(automotor_uso_codigo), '') AS automotor_uso_codigo,
            norm_txt(automotor_uso_descripcion) AS automotor_uso_descripcion,
            norm_txt(titular_tipo_persona) AS titular_tipo_persona,
            norm_txt(titular_domicilio_localidad) AS titular_domicilio_localidad,
            {norm_prov('titular_domicilio_provincia')} AS titular_domicilio_provincia,
            norm_txt(titular_genero) AS titular_genero,
            TRY_CAST(NULLIF(TRIM(titular_anio_nacimiento), '') AS INTEGER) AS titular_anio_nacimiento,
            norm_txt(titular_pais_nacimiento) AS titular_pais_nacimiento,
            TRY_CAST(NULLIF(TRIM(titular_porcentaje_titularidad), '') AS INTEGER) AS titular_porcentaje_titularidad,
            {prov_id_expr} AS titular_domicilio_provincia_id,
            {pais_id_expr} AS titular_pais_nacimiento_id
        FROM raw
    ),
    enriched AS (
        SELECT
            *,
            EXTRACT(YEAR FROM tramite_fecha)::INTEGER AS anio,
            STRFTIME(tramite_fecha, '%Y-%m') AS anio_mes,
            CASE
                WHEN REGEXP_REPLACE(REGEXP_REPLACE(automotor_marca_descripcion, '[-]+', ' ', 'g'), '\\s+', ' ', 'g') IN ('VW', 'V.W.', 'VOLKSWAGEN ARGENTINA')
                    THEN 'VOLKSWAGEN'
                WHEN REGEXP_REPLACE(REGEXP_REPLACE(automotor_marca_descripcion, '[-]+', ' ', 'g'), '\\s+', ' ', 'g') IN ('M. BENZ', 'M.BENZ')
                    THEN 'MERCEDES BENZ'
                ELSE TRIM(REGEXP_REPLACE(REGEXP_REPLACE(automotor_marca_descripcion, '[-]+', ' ', 'g'), '\\s+', ' ', 'g'))
            END AS marca_limpia,
            CASE
                WHEN automotor_anio_modelo BETWEEN 1900 AND (EXTRACT(YEAR FROM tramite_fecha)::INTEGER + 1)
                    THEN automotor_anio_modelo
                WHEN fecha_inscripcion_inicial IS NOT NULL
                     AND EXTRACT(YEAR FROM fecha_inscripcion_inicial)::INTEGER BETWEEN 1900 AND (EXTRACT(YEAR FROM tramite_fecha)::INTEGER + 1)
                    THEN EXTRACT(YEAR FROM fecha_inscripcion_inicial)::INTEGER
                ELSE NULL
            END AS anio_modelo_limpio,
            CASE
                WHEN evento = 'robos' THEN
                    CASE WHEN tramite_tipo LIKE '%RECUPERO%' THEN 'RECUPERO' ELSE 'ROBO' END
                WHEN evento = 'embargos' THEN
                    CASE WHEN tramite_tipo LIKE '%LEVANTAMIENTO%' THEN 'LEVANTAMIENTO' ELSE 'EMBARGO' END
                WHEN evento = 'bajas' THEN
                    CASE
                        WHEN tramite_tipo LIKE '%RECUPERACION%' THEN 'BAJA_CON_RECUPERACION'
                        WHEN tramite_tipo LIKE '%EXPORT%' THEN 'BAJA_EXPORTACION'
                        WHEN tramite_tipo LIKE '%DEST%' THEN 'BAJA_DESTRUCCION'
                        ELSE 'OTRA_BAJA'
                    END
                WHEN evento = 'inscripciones' THEN
                    CASE
                        WHEN tramite_tipo LIKE '%IMPORTADO%' THEN 'IMPORTADO'
                        WHEN tramite_tipo LIKE '%NACIONAL%' THEN 'NACIONAL'
                        WHEN tramite_tipo LIKE '%CLASICO%' THEN 'AUTO_CLASICO'
                        ELSE 'OTRA_INSCRIPCION'
                    END
                WHEN evento = 'transferencias' THEN
                    CASE
                        WHEN tramite_tipo LIKE '%IMPORTADO%' THEN 'IMPORTADO'
                        WHEN tramite_tipo LIKE '%NACIONAL%' THEN 'NACIONAL'
                        ELSE 'OTRA_TRANSFERENCIA'
                    END
                ELSE 'PRENDA'
            END AS subtipo,
            CASE
                WHEN titular_porcentaje_titularidad BETWEEN 1 AND 100
                    THEN (titular_porcentaje_titularidad / 100.0)::DOUBLE
                ELSE 1.0::DOUBLE
            END AS peso_tramite,
            CASE
                WHEN titular_tipo_persona = 'FISICA'
                     AND titular_anio_nacimiento IS NOT NULL
                     AND tramite_fecha IS NOT NULL
                     AND (EXTRACT(YEAR FROM tramite_fecha)::INTEGER - titular_anio_nacimiento) BETWEEN 16 AND 110
                THEN (EXTRACT(YEAR FROM tramite_fecha)::INTEGER - titular_anio_nacimiento)
                ELSE NULL
            END AS edad_titular
        FROM typed
    ),
    final AS (
        SELECT
            *,
            NULLIF(
                SPLIT_PART(
                    TRIM(
                        CASE
                            WHEN automotor_modelo_descripcion LIKE (marca_limpia || ' %')
                                THEN SUBSTR(automotor_modelo_descripcion, LENGTH(marca_limpia) + 2)
                            ELSE automotor_modelo_descripcion
                        END
                    ),
                    ' ',
                    1
                ),
                ''
            ) AS modelo_base,
            CASE
                WHEN anio_modelo_limpio IS NOT NULL
                     AND anio IS NOT NULL
                     AND (anio - anio_modelo_limpio) BETWEEN -1 AND 120
                THEN GREATEST(anio - anio_modelo_limpio, 0)
                ELSE NULL
            END AS antiguedad_auto,
            CASE
                WHEN titular_tipo_persona = 'JURIDICA' THEN 'NO APLICA'
                WHEN edad_titular IS NULL THEN 'DESCONOCIDO'
                WHEN edad_titular < 25 THEN '<25'
                WHEN edad_titular BETWEEN 25 AND 34 THEN '25-34'
                WHEN edad_titular BETWEEN 35 AND 44 THEN '35-44'
                WHEN edad_titular BETWEEN 45 AND 54 THEN '45-54'
                WHEN edad_titular BETWEEN 55 AND 64 THEN '55-64'
                ELSE '65+'
            END AS rango_etario
        FROM enriched
    )
    SELECT *
    FROM final
    WHERE anio IS NOT NULL
    """


def process_evento(evento: str, raw_root: Path | None, out_root: Path) -> None:
    t0 = time.perf_counter()
    raw_dir = resolve_raw_dir(evento, raw_root)
    csv_files = sorted(glob.glob(str(raw_dir / "**" / "*.csv"), recursive=True))
    if not csv_files:
        raise FileNotFoundError(f"No se encontraron archivos .csv en {raw_dir}")

    csv_paths = [Path(f) for f in csv_files]
    csv_mb = get_dir_size_mb(csv_paths)
    out_dir = out_root / evento

    print(f"\n=== Procesando evento: {evento} ===")
    print(f"Origen: {raw_dir} ({len(csv_files)} CSV, {csv_mb:.1f} MB)")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect()
    con.execute(
        "CREATE MACRO norm_txt(s) AS NULLIF(UPPER(TRIM(strip_accents(s))), '');"
    )

    # Detectar columnas disponibles en la unión de encabezados
    files_sql = ", ".join("'" + f.replace("'", "''") + "'" for f in csv_files)
    cols_df = con.execute(
        f"""
        DESCRIBE SELECT * FROM read_csv(
            [{files_sql}],
            all_varchar = true,
            union_by_name = true,
            header = true,
            delim = ',',
            quote = '"',
            escape = '"',
            null_padding = true
        ) LIMIT 0
        """
    ).fetchall()
    available_cols = {row[0] for row in cols_df}

    # Contar filas crudas para validación
    raw_count = con.execute(
        f"""
        SELECT COUNT(*) FROM read_csv(
            [{files_sql}],
            all_varchar = true,
            union_by_name = true,
            header = true,
            delim = ',',
            quote = '"',
            escape = '"',
            null_padding = true
        )
        """
    ).fetchone()[0]

    etl_sql = build_etl_sql(evento, csv_files, available_cols)
    out_posix = out_dir.as_posix()

    con.execute(
        f"""
        COPY ({etl_sql})
        TO '{out_posix}'
        (FORMAT PARQUET, PARTITION_BY (anio), COMPRESSION ZSTD)
        """
    )

    parquet_files = sorted(out_dir.rglob("*.parquet"))
    parquet_mb = get_dir_size_mb(parquet_files)

    out_stats = con.execute(
        f"""
        SELECT
            COUNT(*) AS total_filas,
            MIN(tramite_fecha) AS fecha_min,
            MAX(tramite_fecha) AS fecha_max,
            COUNT(DISTINCT anio) AS cant_anios
        FROM read_parquet('{out_posix}/**/*.parquet', hive_partitioning = true)
        """
    ).fetchone()

    elapsed = time.perf_counter() - t0
    dropped = raw_count - out_stats[0]
    ratio = (csv_mb / parquet_mb) if parquet_mb > 0 else 0

    print(f"Salida:  {out_dir} ({len(parquet_files)} archivos Parquet, {parquet_mb:.1f} MB | {ratio:.1f}x más liviano)")
    print(f"Filas:   {out_stats[0]:,} guardadas / {raw_count:,} crudas (descartadas sin fecha válida: {dropped:,})")
    print(f"Rango:   {out_stats[1]} a {out_stats[2]} ({out_stats[3]} años)")
    print(f"Tiempo:  {elapsed:.2f} s")

    con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="ETL DNRPA CSV -> Parquet")
    parser.add_argument(
        "--evento",
        action="append",
        choices=EVENTOS_VALIDOS,
        help="Evento a procesar (puede repetirse).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Procesar todos los eventos disponibles.",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Carpeta raíz que contiene las subcarpetas de eventos.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Carpeta de salida para los Parquet (default: data/parquet).",
    )
    args = parser.parse_args()

    if args.all:
        eventos = EVENTOS_VALIDOS
    elif args.evento:
        eventos = args.evento
    else:
        eventos = ["bajas"]

    for ev in eventos:
        process_evento(ev, args.raw_dir, args.out_dir)


if __name__ == "__main__":
    main()
