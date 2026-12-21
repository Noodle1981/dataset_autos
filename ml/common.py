"""Núcleo compartido para Modelo A (puro) y Modelo B (macro).

Garantiza exactamente las mismas series, splits temporales, baseline estacional,
features puras, estimadores, motor recursivo, bandas de incertidumbre y métricas.
Usa DuckDB para leer/escribir Parquet (pyarrow no es requerido).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import duckdb
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import RidgeCV
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

# ---------------------------------------------------------------------------
# Constantes y rutas
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PARQUET_DIR = PROJECT_ROOT / "data" / "parquet"
MACRO_PATH = PROJECT_ROOT / "data" / "macro" / "macro_mensual.parquet"
PRED_DIR = PROJECT_ROOT / "data" / "predictions"
METRICS_PATH = PRED_DIR / "metricas.parquet"
SCENARIOS_PATH = PRED_DIR / "escenarios_macro_2027.parquet"

HIST_START = "2018-01"
MODEL_TRAIN_START = "2019-01"  # Desde 2019-01 existe lag_12 sin NaN
TRAIN_END = "2025-12"
TEST_START = "2026-01"
TEST_END = "2026-11"
WF_START = "2024-01"  # 35 meses walk-forward: 2024-01..2026-11

DIMENSIONS: tuple[str, ...] = ("global", "provincia", "marca", "rango_etario")
VALID_EVENTS: tuple[str, ...] = (
    "inscripciones",
    "transferencias",
    "prendas",
    "embargos",
    "robos",
    "bajas",
)

CV_FOLDS: tuple[tuple[str, list[str]], ...] = (
    ("2022-12", [f"2023-{m:02d}" for m in range(1, 13)]),
    ("2023-12", [f"2024-{m:02d}" for m in range(1, 13)]),
    ("2024-12", [f"2025-{m:02d}" for m in range(1, 13)]),
)

FORECAST_MONTHS: list[str] = ["2026-12"] + [f"2027-{m:02d}" for m in range(1, 13)]
TEST_MONTHS: list[str] = [f"2026-{m:02d}" for m in range(1, 12)]
WF_MONTHS: list[str] = (
    [f"2024-{m:02d}" for m in range(1, 13)]
    + [f"2025-{m:02d}" for m in range(1, 13)]
    + [f"2026-{m:02d}" for m in range(1, 12)]
)
ALL_HIST_MONTHS: list[str] = [
    f"{y}-{m:02d}"
    for y in range(2018, 2027)
    for m in range(1, 13)
    if not (y == 2026 and m == 12)
]
ALL_CALENDAR_MONTHS: list[str] = ALL_HIST_MONTHS + FORECAST_MONTHS

PURE_FEATURES: list[str] = [
    "log_lag_1",
    "log_lag_2",
    "log_lag_3",
    "log_lag_6",
    "log_lag_12",
    "log_ma_3",
    "log_ma_6",
    "log_ma_12",
    "log_momentum_3_12",
    "mes_sin",
    "mes_cos",
    "mes_sin2",
    "mes_cos2",
    "es_enero",
    "es_diciembre",
    "trend",
    "es_2020",
    "es_lockdown",
]

MACRO_GROUPS: dict[str, list[str]] = {
    "dolar": [
        "brecha_pct_lag1",
        "brecha_pct_lag3",
        "log_dolar_blue_real_lag1",
        "log_dolar_blue_real_lag3",
        "dolar_blue_var1m_lag1",
    ],
    "riesgo_pais": [
        "log_riesgo_pais_lag1",
        "log_riesgo_pais_lag3",
        "riesgo_pais_var1m_lag1",
    ],
    "inflacion": [
        "inflacion_mensual_pct_lag2",
        "inflacion_ma3_lag2",
    ],
    "salarios": [
        "log_salario_real_lag4",
        "log_salario_usd_blue_lag4",
        "log_salario_usd_blue_lag6",
    ],
}

ALL_MACRO_COLS: list[str] = [
    col for cols in MACRO_GROUPS.values() for col in cols
]

CANDIDATE_ALGOS: tuple[str, ...] = ("ridge", "hgb", "lgbm", "blend_ridge_hgb")

LOCKDOWN_MONTHS: frozenset[str] = frozenset({"2020-03", "2020-04", "2020-05"})
LOCKDOWN_ECHO_MONTHS: frozenset[str] = frozenset({"2021-03", "2021-04", "2021-05"})
Z_80: float = 1.28155  # Cuantil normal estándar para intervalo 80%


# ---------------------------------------------------------------------------
# Utilidades de calendario
# ---------------------------------------------------------------------------
def month_to_idx(anio_mes: str) -> int:
    """Índice entero de meses desde 2018-01 (0..119)."""
    y, m = int(anio_mes[:4]), int(anio_mes[5:7])
    return (y - 2018) * 12 + (m - 1)


def calendar_features_for_month(anio_mes: str) -> dict[str, float]:
    """Features determinísticas de calendario, tendencia y pandemia."""
    y = int(anio_mes[:4])
    m = int(anio_mes[5:7])
    t_idx = month_to_idx(anio_mes)
    ang = 2.0 * np.pi * m / 12.0
    ang2 = 4.0 * np.pi * m / 12.0
    return {
        "mes_sin": float(np.sin(ang)),
        "mes_cos": float(np.cos(ang)),
        "mes_sin2": float(np.sin(ang2)),
        "mes_cos2": float(np.cos(ang2)),
        "es_enero": 1.0 if m == 1 else 0.0,
        "es_diciembre": 1.0 if m == 12 else 0.0,
        "trend": float(t_idx) / 100.0,
        "es_2020": 1.0 if y == 2020 else 0.0,
        "es_lockdown": 1.0 if anio_mes in LOCKDOWN_MONTHS else 0.0,
    }


def compute_sample_weights(anio_mes_series: Iterable[str]) -> np.ndarray:
    """Reduce influencia del cierre registral de 2020 y su eco en lag_12 de 2021."""
    items = list(anio_mes_series)
    weights = np.ones(len(items), dtype=float)
    for i, ym in enumerate(items):
        if ym in LOCKDOWN_MONTHS:
            weights[i] = 0.15
        elif ym in LOCKDOWN_ECHO_MONTHS:
            weights[i] = 0.40
    return weights


# ---------------------------------------------------------------------------
# Lectura / escritura Parquet vía DuckDB (sin pyarrow)
# ---------------------------------------------------------------------------
def write_parquet_duckdb(df: pd.DataFrame, path: Path) -> None:
    """Escribe un DataFrame a Parquet ZSTD usando DuckDB."""
    path.parent.mkdir(parents=True, exist_ok=True)
    posix_path = path.as_posix().replace("'", "''")
    con = duckdb.connect(database=":memory:")
    try:
        con.register("_df", df)
        con.execute(
            f"COPY _df TO '{posix_path}' (FORMAT PARQUET, COMPRESSION ZSTD)"
        )
    finally:
        con.close()


def read_parquet_duckdb(path: Path) -> pd.DataFrame:
    """Lee un archivo Parquet a DataFrame usando DuckDB."""
    con = duckdb.connect(database=":memory:")
    try:
        return con.execute(
            "SELECT * FROM read_parquet(?)", [path.as_posix()]
        ).fetchdf()
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Carga de series mensuales por evento y dimensión
# ---------------------------------------------------------------------------
def load_event_series(evento: str, top_n_marcas: int = 15) -> pd.DataFrame:
    """Carga y construye la grilla mensual completa (107 meses) para 4 dimensiones.

    El Top N de marcas se calcula únicamente sobre train (anio <= 2025) para evitar fuga.
    """
    if evento not in VALID_EVENTS:
        raise ValueError(f"Evento inválido: {evento}")
    ev_dir = PARQUET_DIR / evento
    if not ev_dir.is_dir():
        raise FileNotFoundError(f"No existe el directorio Parquet: {ev_dir}")
    glob_path = (ev_dir / "*" / "*.parquet").as_posix()

    con = duckdb.connect(database=":memory:")
    try:
        # 1) Global
        df_global = con.execute(
            """
            SELECT anio_mes, COUNT(*)::DOUBLE AS y
            FROM read_parquet(?, hive_partitioning=true)
            GROUP BY anio_mes
            ORDER BY anio_mes
            """,
            [glob_path],
        ).fetchdf()
        df_global["dimension"] = "global"
        df_global["etiqueta"] = "TOTAL"

        # 2) Provincia (titular_domicilio_provincia IS NOT NULL)
        df_prov = con.execute(
            """
            SELECT titular_domicilio_provincia AS etiqueta, anio_mes, COUNT(*)::DOUBLE AS y
            FROM read_parquet(?, hive_partitioning=true)
            WHERE titular_domicilio_provincia IS NOT NULL
            GROUP BY 1, 2
            ORDER BY 1, 2
            """,
            [glob_path],
        ).fetchdf()
        df_prov["dimension"] = "provincia"

        # 3) Marca: Top N calculado SOLO en train (anio <= 2025)
        top_marcas = [
            str(r[0])
            for r in con.execute(
                """
                SELECT marca_limpia
                FROM read_parquet(?, hive_partitioning=true)
                WHERE anio <= 2025 AND marca_limpia IS NOT NULL
                GROUP BY 1
                ORDER BY COUNT(*) DESC
                LIMIT ?
                """,
                [glob_path, int(top_n_marcas)],
            ).fetchall()
        ]
        marcas_sql = ",".join("'" + m.replace("'", "''") + "'" for m in top_marcas)
        df_marca = con.execute(
            f"""
            SELECT
                CASE
                    WHEN marca_limpia IN ({marcas_sql}) THEN marca_limpia
                    ELSE 'OTRAS'
                END AS etiqueta,
                anio_mes,
                COUNT(*)::DOUBLE AS y
            FROM read_parquet(?, hive_partitioning=true)
            GROUP BY 1, 2
            ORDER BY 1, 2
            """,
            [glob_path],
        ).fetchdf()
        df_marca["dimension"] = "marca"

        # 4) Rango etario
        df_rango = con.execute(
            """
            SELECT COALESCE(rango_etario, 'DESCONOCIDO') AS etiqueta,
                   anio_mes,
                   COUNT(*)::DOUBLE AS y
            FROM read_parquet(?, hive_partitioning=true)
            GROUP BY 1, 2
            ORDER BY 1, 2
            """,
            [glob_path],
        ).fetchdf()
        df_rango["dimension"] = "rango_etario"
    finally:
        con.close()

    raw = pd.concat([df_global, df_prov, df_marca, df_rango], ignore_index=True)

    # Construir grilla completa de 107 meses por cada (dimension, etiqueta)
    pairs = raw[["dimension", "etiqueta"]].drop_duplicates().sort_values(["dimension", "etiqueta"])
    months_df = pd.DataFrame({"anio_mes": ALL_HIST_MONTHS})
    grid = pairs.merge(months_df, how="cross")
    full = grid.merge(raw, on=["dimension", "etiqueta", "anio_mes"], how="left")
    full["y"] = full["y"].fillna(0.0).astype("float64")
    full["evento"] = evento
    full["t_idx"] = full["anio_mes"].map(month_to_idx).astype("int64")
    full["anio"] = full["anio_mes"].str[:4].astype("int64")
    full["mes"] = full["anio_mes"].str[5:7].astype("int64")

    cols = ["evento", "dimension", "etiqueta", "anio_mes", "t_idx", "anio", "mes", "y"]
    return full[cols].sort_values(["dimension", "etiqueta", "anio_mes"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Carga y transformación de variables macroeconómicas (sin fuga)
# ---------------------------------------------------------------------------
def load_macro_panel() -> pd.DataFrame:
    """Lee macro_mensual.parquet ordenado por anio_mes."""
    df = read_parquet_duckdb(MACRO_PATH).sort_values("anio_mes").reset_index(drop=True)
    return df


def _derive_macro_base(df: pd.DataFrame) -> pd.DataFrame:
    """Calcula variables macro reales/estacionarias a partir de la serie cruda."""
    out = df.sort_values("anio_mes").reset_index(drop=True).copy()
    out["ipc_acum"] = 100.0 * (1.0 + out["inflacion_mensual_pct"] / 100.0).cumprod()
    out["brecha_pct"] = (out["dolar_blue_prom"] / out["dolar_oficial_prom"] - 1.0) * 100.0
    out["log_dolar_blue_real"] = np.log(out["dolar_blue_prom"] / out["ipc_acum"] * 100.0)
    out["dolar_blue_var1m"] = out["dolar_blue_prom"].pct_change(1) * 100.0
    out["log_riesgo_pais"] = np.log(out["riesgo_pais_prom"])
    out["riesgo_pais_var1m"] = out["riesgo_pais_prom"].pct_change(1) * 100.0
    out["inflacion_ma3"] = out["inflacion_mensual_pct"].rolling(3).mean()
    out["log_salario_real"] = np.log(out["indice_salarios"] / out["ipc_acum"] * 100.0)
    out["log_salario_usd_blue"] = np.log(out["indice_salarios"] / out["dolar_blue_prom"])
    return out


def build_macro_lag_features(macro_df: pd.DataFrame) -> pd.DataFrame:
    """Genera rezagos estrictamente sin fuga de información.

    - dolar y riesgo_pais: lag 1 y 3 (disponibles al cierre del mes anterior)
    - inflacion: lag 2 (el IPC de t-1 se publica a mediados del mes t)
    - salarios: lag 4 y 6 (rezago ~4 meses de publicación del INDEC)
    """
    b = _derive_macro_base(macro_df)
    feats = pd.DataFrame({"anio_mes": b["anio_mes"]})
    # dolar
    feats["brecha_pct_lag1"] = b["brecha_pct"].shift(1)
    feats["brecha_pct_lag3"] = b["brecha_pct"].shift(3)
    feats["log_dolar_blue_real_lag1"] = b["log_dolar_blue_real"].shift(1)
    feats["log_dolar_blue_real_lag3"] = b["log_dolar_blue_real"].shift(3)
    feats["dolar_blue_var1m_lag1"] = b["dolar_blue_var1m"].shift(1)
    # riesgo_pais
    feats["log_riesgo_pais_lag1"] = b["log_riesgo_pais"].shift(1)
    feats["log_riesgo_pais_lag3"] = b["log_riesgo_pais"].shift(3)
    feats["riesgo_pais_var1m_lag1"] = b["riesgo_pais_var1m"].shift(1)
    # inflacion
    feats["inflacion_mensual_pct_lag2"] = b["inflacion_mensual_pct"].shift(2)
    feats["inflacion_ma3_lag2"] = b["inflacion_ma3"].shift(2)
    # salarios (lag >= 4 obligatorio)
    feats["log_salario_real_lag4"] = b["log_salario_real"].shift(4)
    feats["log_salario_usd_blue_lag4"] = b["log_salario_usd_blue"].shift(4)
    feats["log_salario_usd_blue_lag6"] = b["log_salario_usd_blue"].shift(6)
    return feats


def build_macro_2027_scenarios(
    macro_raw_df: pd.DataFrame,
) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    """Extiende la serie macro para 2026-12..2027-12 bajo 3 escenarios.

    Regla explícita para el rezago de publicación INDEC en indice_salarios
    (2026-09..2026-11 son NaN en los datos crudos y se necesitan recién desde
    2027-01 por lag_4): mantener el salario real constante al último dato
    observado (2026-08):
        indice_salarios(t) = indice_salarios(t-1) * (1 + inflacion_mensual_pct(t)/100)
    Luego, para 2026-12..2027-12 se aplican los supuestos de cada escenario.
    """
    base_raw = macro_raw_df.sort_values("anio_mes").reset_index(drop=True).copy()
    last_row = base_raw.iloc[-1]
    last_inf = float(last_row["inflacion_mensual_pct"])
    last_rp = float(last_row["riesgo_pais_prom"])
    last_of = float(last_row["dolar_oficial_prom"])
    last_bl = float(last_row["dolar_blue_prom"])
    last_brecha_ratio = last_bl / last_of

    # Relleno explícito 2026-09..2026-11 de indice_salarios (salario real constante)
    salary_filled = base_raw[["anio_mes", "inflacion_mensual_pct", "indice_salarios"]].copy()
    imputed_mask = salary_filled["indice_salarios"].isna()
    for idx in salary_filled.index[imputed_mask]:
        prev_sal = float(salary_filled.loc[idx - 1, "indice_salarios"])
        inf_m = float(salary_filled.loc[idx, "inflacion_mensual_pct"])
        salary_filled.loc[idx, "indice_salarios"] = prev_sal * (1.0 + inf_m / 100.0)
    base_raw["indice_salarios"] = salary_filled["indice_salarios"]

    last_sal = float(base_raw.iloc[-1]["indice_salarios"])
    n_f = len(FORECAST_MONTHS)  # 13 meses: 2026-12..2027-12

    scenario_specs = {
        "base": {
            "inf_path": np.full(n_f, 1.8),
            "of_growth": np.full(n_f, 0.015),
            "brecha_target": np.linspace(last_brecha_ratio, 1.02, n_f),
            "rp_path": np.linspace(last_rp, 650.0, n_f),
            "sal_real_growth": np.full(n_f, 0.002),
            "descripcion": "Estabilidad moderada: inf 1.8%/m, dólar +1.5%/m, brecha ~2%, RP->650, sal. real +0.2%/m",
        },
        "optimista": {
            "inf_path": np.linspace(max(last_inf, 1.8), 1.1, n_f),
            "of_growth": np.full(n_f, 0.010),
            "brecha_target": np.linspace(last_brecha_ratio, 1.01, n_f),
            "rp_path": np.linspace(last_rp, 400.0, n_f),
            "sal_real_growth": np.full(n_f, 0.008),
            "descripcion": "Desinflación y compresión de riesgo: inf->1.1%/m, dólar +1.0%/m, brecha ~1%, RP->400, sal. real +0.8%/m",
        },
        "pesimista": {
            "inf_path": np.linspace(max(last_inf, 2.0), 3.5, n_f),
            "of_growth": np.full(n_f, 0.038),
            "brecha_target": np.linspace(last_brecha_ratio, 1.25, n_f),
            "rp_path": np.linspace(last_rp, 1200.0, n_f),
            "sal_real_growth": np.full(n_f, -0.008),
            "descripcion": "Estrés cambiario: inf->3.5%/m, dólar of +3.8%/m, brecha->25%, RP->1200, sal. real -0.8%/m",
        },
    }

    lags_by_scenario: dict[str, pd.DataFrame] = {}
    summary_rows: list[pd.DataFrame] = []

    for sc_name, spec in scenario_specs.items():
        ext_rows = []
        cur_of = last_of
        cur_sal = last_sal
        for i, ym in enumerate(FORECAST_MONTHS):
            inf_m = float(spec["inf_path"][i])
            cur_of = cur_of * (1.0 + float(spec["of_growth"][i]))
            cur_bl = cur_of * float(spec["brecha_target"][i])
            cur_rp = float(spec["rp_path"][i])
            cur_sal = cur_sal * (1.0 + inf_m / 100.0) * (1.0 + float(spec["sal_real_growth"][i]))
            ext_rows.append(
                {
                    "anio_mes": ym,
                    "dolar_oficial_prom": cur_of,
                    "dolar_blue_prom": cur_bl,
                    "riesgo_pais_prom": cur_rp,
                    "inflacion_mensual_pct": inf_m,
                    "indice_salarios": cur_sal,
                }
            )
        ext_df = pd.DataFrame(ext_rows)
        cols_keep = [
            "anio_mes",
            "dolar_oficial_prom",
            "dolar_blue_prom",
            "riesgo_pais_prom",
            "inflacion_mensual_pct",
            "indice_salarios",
        ]
        combined_raw = pd.concat([base_raw[cols_keep], ext_df], ignore_index=True)
        lags_by_scenario[sc_name] = build_macro_lag_features(combined_raw)

        # Tabla resumen para API / inspección
        derived = _derive_macro_base(combined_raw)
        derived["escenario"] = sc_name
        derived["es_proyeccion"] = derived["anio_mes"].isin(FORECAST_MONTHS)
        derived["salario_imputado_constante"] = derived["anio_mes"].isin(
            ["2026-09", "2026-10", "2026-11"]
        )
        derived["descripcion"] = spec["descripcion"]
        summary_rows.append(
            derived[
                [
                    "escenario",
                    "anio_mes",
                    "es_proyeccion",
                    "salario_imputado_constante",
                    "dolar_oficial_prom",
                    "dolar_blue_prom",
                    "brecha_pct",
                    "riesgo_pais_prom",
                    "inflacion_mensual_pct",
                    "indice_salarios",
                    "log_salario_real",
                    "log_salario_usd_blue",
                    "descripcion",
                ]
            ].tail(16)  # 2026-09..2027-12
        )

    summary_df = pd.concat(summary_rows, ignore_index=True)
    return lags_by_scenario, summary_df


# ---------------------------------------------------------------------------
# Construcción de matriz supervisada (lags puros + macro opcional)
# ---------------------------------------------------------------------------
def build_supervised_df(
    series_dim_df: pd.DataFrame,
    macro_lag_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Construye features puras en espacio log1p(y) y une macro rezagada opcional."""
    df = series_dim_df.sort_values(["etiqueta", "anio_mes"]).copy()
    df["y_log"] = np.log1p(df["y"].values)

    grp = df.groupby("etiqueta", sort=False)["y_log"]
    for lag in (1, 2, 3, 6, 12):
        df[f"log_lag_{lag}"] = grp.shift(lag)

    shifted = grp.shift(1)
    df["log_ma_3"] = shifted.groupby(df["etiqueta"], sort=False).transform(
        lambda s: s.rolling(3, min_periods=1).mean()
    )
    df["log_ma_6"] = shifted.groupby(df["etiqueta"], sort=False).transform(
        lambda s: s.rolling(6, min_periods=1).mean()
    )
    df["log_ma_12"] = shifted.groupby(df["etiqueta"], sort=False).transform(
        lambda s: s.rolling(12, min_periods=1).mean()
    )
    df["log_momentum_3_12"] = df["log_ma_3"] - df["log_ma_12"]

    cal_rows = [calendar_features_for_month(ym) for ym in df["anio_mes"]]
    cal_df = pd.DataFrame(cal_rows, index=df.index)
    df = pd.concat([df, cal_df], axis=1)

    if macro_lag_df is not None:
        df = df.merge(macro_lag_df, on="anio_mes", how="left")

    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Estimadores candidatos (scikit-learn + LightGBM)
# ---------------------------------------------------------------------------
@dataclass
class BlendRegressor:
    """Promedio 50/50 en espacio logarítmico de Ridge y HistGradientBoosting."""

    est_a: Pipeline
    est_b: Pipeline

    def fit(self, X: pd.DataFrame, y: np.ndarray, sample_weight: np.ndarray | None = None) -> "BlendRegressor":
        if sample_weight is not None:
            self.est_a.fit(X, y, model__sample_weight=sample_weight)
            self.est_b.fit(X, y, model__sample_weight=sample_weight)
        else:
            self.est_a.fit(X, y)
            self.est_b.fit(X, y)
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return 0.5 * self.est_a.predict(X) + 0.5 * self.est_b.predict(X)


def _make_preprocessor(num_cols: list[str], is_panel: bool, scale_num: bool) -> ColumnTransformer:
    if scale_num:
        num_pipe = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
            ]
        )
    else:
        num_pipe = "passthrough"

    transformers = [("num", num_pipe, list(num_cols))]
    if is_panel:
        transformers.append(
            ("cat", OneHotEncoder(sparse_output=False, handle_unknown="ignore"), ["etiqueta"])
        )
    return ColumnTransformer(
        transformers=transformers,
        remainder="drop",
        verbose_feature_names_out=False,
    )


def build_estimator(algo_name: str, num_cols: list[str], is_panel: bool):
    """Construye uno de los estimadores regularizados para series cortas."""
    if algo_name == "ridge":
        pipe = Pipeline(
            [
                ("prep", _make_preprocessor(num_cols, is_panel, scale_num=True)),
                ("model", RidgeCV(alphas=np.logspace(-1, 4, 25))),
            ]
        )
        return pipe

    if algo_name == "hgb":
        prep = _make_preprocessor(num_cols, is_panel, scale_num=False)
        pipe = Pipeline(
            [
                ("prep", prep),
                (
                    "model",
                    HistGradientBoostingRegressor(
                        max_depth=3,
                        max_leaf_nodes=7,
                        min_samples_leaf=8,
                        l2_regularization=3.0,
                        learning_rate=0.05,
                        max_iter=100,
                        max_bins=64,
                        random_state=42,
                    ),
                ),
            ]
        )
        return pipe

    if algo_name == "lgbm":
        prep = _make_preprocessor(num_cols, is_panel, scale_num=False)
        prep.set_output(transform="pandas")
        pipe = Pipeline(
            [
                ("prep", prep),
                (
                    "model",
                    LGBMRegressor(
                        max_depth=3,
                        num_leaves=7,
                        min_child_samples=8,
                        reg_lambda=3.0,
                        learning_rate=0.05,
                        n_estimators=150,
                        subsample=0.8,
                        subsample_freq=1,
                        colsample_bytree=0.8,
                        random_state=42,
                        verbose=-1,
                        n_jobs=1,
                    ),
                ),
            ]
        )
        return pipe

    if algo_name == "blend_ridge_hgb":
        return BlendRegressor(
            est_a=build_estimator("ridge", num_cols, is_panel),
            est_b=build_estimator("hgb", num_cols, is_panel),
        )

    raise ValueError(f"Algoritmo desconocido: {algo_name}")


def fit_estimator(model, X_train: pd.DataFrame, y_train: np.ndarray, sample_weight: np.ndarray):
    """Entrena Pipeline o BlendRegressor pasando sample_weight correctamente."""
    if isinstance(model, BlendRegressor):
        model.fit(X_train, y_train, sample_weight=sample_weight)
    else:
        model.fit(X_train, y_train, model__sample_weight=sample_weight)
    return model


# ---------------------------------------------------------------------------
# Motor de pronóstico recursivo y baseline estacional
# ---------------------------------------------------------------------------
def _make_step_features(
    etiquetas: list[str],
    history_log: dict[str, list[float]],
    ym: str,
    macro_row: dict[str, float] | None,
    feature_cols: list[str],
    is_panel: bool,
) -> pd.DataFrame:
    cal = calendar_features_for_month(ym)
    rows: list[dict[str, float | str]] = []
    for et in etiquetas:
        h = history_log[et]
        row: dict[str, float | str] = {}
        if is_panel:
            row["etiqueta"] = et
        row["log_lag_1"] = h[-1]
        row["log_lag_2"] = h[-2]
        row["log_lag_3"] = h[-3]
        row["log_lag_6"] = h[-6]
        row["log_lag_12"] = h[-12]
        ma3 = float(np.mean(h[-3:]))
        ma6 = float(np.mean(h[-6:]))
        ma12 = float(np.mean(h[-12:]))
        row["log_ma_3"] = ma3
        row["log_ma_6"] = ma6
        row["log_ma_12"] = ma12
        row["log_momentum_3_12"] = ma3 - ma12
        row.update(cal)
        if macro_row is not None:
            row.update(macro_row)
        rows.append(row)

    cols = (["etiqueta"] + feature_cols) if is_panel else list(feature_cols)
    return pd.DataFrame(rows)[cols]


def recursive_forecast(
    model,
    series_dim_df: pd.DataFrame,
    cutoff_mes: str,
    target_months: list[str],
    feature_cols: list[str],
    is_panel: bool,
    macro_lag_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Pronostica recursivamente mes a mes usando únicamente historia <= cutoff_mes."""
    hist_df = series_dim_df[series_dim_df["anio_mes"] <= cutoff_mes].sort_values(
        ["etiqueta", "anio_mes"]
    )
    etiquetas = sorted(hist_df["etiqueta"].unique().tolist())

    history_log: dict[str, list[float]] = {}
    max_hist_log: dict[str, float] = {}
    for et, grp in hist_df.groupby("etiqueta", sort=False):
        vals = np.log1p(grp["y"].values.astype("float64"))
        history_log[et] = vals.tolist()
        max_hist_log[et] = float(np.max(vals))

    macro_lookup: dict[str, dict[str, float]] = {}
    macro_cols = [c for c in feature_cols if c not in PURE_FEATURES]
    if macro_cols:
        if macro_lag_df is None:
            raise ValueError("Se requieren variables macro pero macro_lag_df es None.")
        sub_m = macro_lag_df[macro_lag_df["anio_mes"].isin(target_months)]
        for _, r in sub_m.iterrows():
            macro_lookup[str(r["anio_mes"])] = {c: float(r[c]) for c in macro_cols}
        missing = [ym for ym in target_months if ym not in macro_lookup]
        if missing:
            raise ValueError(f"Faltan filas macro para los meses: {missing}")

    out_rows: list[dict[str, object]] = []
    for h_step, ym in enumerate(target_months, start=1):
        macro_row = macro_lookup.get(ym) if macro_cols else None
        X_step = _make_step_features(
            etiquetas, history_log, ym, macro_row, feature_cols, is_panel
        )
        preds_log = np.asarray(model.predict(X_step), dtype="float64")
        for i, et in enumerate(etiquetas):
            upper = max_hist_log[et] + 1.2
            p_log = float(np.clip(preds_log[i], 0.0, upper))
            history_log[et].append(p_log)
            y_hat = float(max(np.expm1(p_log), 0.0))
            out_rows.append(
                {
                    "etiqueta": et,
                    "anio_mes": ym,
                    "horizonte": h_step,
                    "y_pred_log": p_log,
                    "y_pred": y_hat,
                }
            )

    return pd.DataFrame(out_rows)


def seasonal_naive_forecast(
    series_dim_df: pd.DataFrame,
    cutoff_mes: str,
    target_months: list[str],
) -> pd.DataFrame:
    """Baseline estacional: y_hat(t) = y(t - 12), recursivo si t-12 > cutoff_mes."""
    hist_df = series_dim_df[series_dim_df["anio_mes"] <= cutoff_mes].sort_values(
        ["etiqueta", "anio_mes"]
    )
    etiquetas = sorted(hist_df["etiqueta"].unique().tolist())
    history: dict[str, list[float]] = {
        et: grp["y"].values.astype("float64").tolist()
        for et, grp in hist_df.groupby("etiqueta", sort=False)
    }

    rows: list[dict[str, object]] = []
    for h_step, ym in enumerate(target_months, start=1):
        for et in etiquetas:
            y_hat = float(max(history[et][-12], 0.0))
            history[et].append(y_hat)
            rows.append(
                {
                    "etiqueta": et,
                    "anio_mes": ym,
                    "horizonte": h_step,
                    "y_pred": y_hat,
                }
            )
    return pd.DataFrame(rows)


def walk_forward_forecast(
    algo_name: str,
    sup_df: pd.DataFrame,
    feature_cols: list[str],
    wf_months: list[str],
    is_panel: bool,
) -> pd.DataFrame:
    """Validación walk-forward 1-paso: reentrena mes a mes usando solo <= t-1."""
    input_cols = (["etiqueta"] + feature_cols) if is_panel else list(feature_cols)
    valid_df = sup_df[sup_df["anio_mes"] >= MODEL_TRAIN_START].copy()
    valid_df = valid_df.dropna(subset=feature_cols)

    out_parts: list[pd.DataFrame] = []
    for ym in wf_months:
        tr = valid_df[valid_df["anio_mes"] < ym]
        te = valid_df[valid_df["anio_mes"] == ym]
        if te.empty:
            continue
        w = compute_sample_weights(tr["anio_mes"])
        model = build_estimator(algo_name, feature_cols, is_panel)
        fit_estimator(model, tr[input_cols], tr["y_log"].values, w)
        preds_log = np.asarray(model.predict(te[input_cols]), dtype="float64")
        max_logs = tr.groupby("etiqueta")["y_log"].max().to_dict()
        upper_arr = np.array([max_logs.get(et, 15.0) + 1.2 for et in te["etiqueta"]])
        preds_log = np.clip(preds_log, 0.0, upper_arr)
        y_hat = np.clip(np.expm1(preds_log), 0.0, None)
        part = te[["etiqueta", "anio_mes", "y", "y_log"]].copy()
        part["horizonte"] = 1
        part["y_pred_log"] = preds_log
        part["y_pred"] = y_hat
        out_parts.append(part)

    return pd.concat(out_parts, ignore_index=True)


# ---------------------------------------------------------------------------
# Métricas y evaluación
# ---------------------------------------------------------------------------
def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    """Calcula MAE, RMSE y sMAPE (%) evitando divisiones por cero."""
    yt = np.asarray(y_true, dtype="float64")
    yp = np.asarray(y_pred, dtype="float64")
    err = yp - yt
    mae = float(np.mean(np.abs(err)))
    rmse = float(np.sqrt(np.mean(err ** 2)))
    denom = np.abs(yt) + np.abs(yp)
    smape_terms = np.where(denom > 0.0, 200.0 * np.abs(err) / denom, 0.0)
    smape = float(np.mean(smape_terms))
    return {"mae": mae, "rmse": rmse, "smape": smape}


def summarize_dimension_metrics(
    eval_df: pd.DataFrame,
    evento: str,
    dimension: str,
    modelo: str,
    variante: str,
    algoritmo: str,
    eval_mode: str,
) -> pd.DataFrame:
    """Calcula métricas por etiqueta y resumen ponderado por volumen real."""
    rows: list[dict[str, object]] = []
    per_label_weights: list[float] = []
    per_label_smape: list[float] = []
    per_label_mae: list[float] = []
    per_label_rmse: list[float] = []

    for et, grp in eval_df.groupby("etiqueta", sort=True):
        m = compute_metrics(grp["y"].values, grp["y_pred"].values)
        vol = float(np.sum(grp["y"].values))
        rows.append(
            {
                "evento": evento,
                "dimension": dimension,
                "etiqueta": str(et),
                "modelo": modelo,
                "variante": variante,
                "algoritmo": algoritmo,
                "eval_mode": eval_mode,
                "n_meses": int(len(grp)),
                "volumen_real": vol,
                "mae": m["mae"],
                "rmse": m["rmse"],
                "smape": m["smape"],
            }
        )
        per_label_weights.append(max(vol, 1.0))
        per_label_smape.append(m["smape"])
        per_label_mae.append(m["mae"])
        per_label_rmse.append(m["rmse"])

    # Resumen ponderado por volumen real de cada segmento
    if dimension != "global" and len(rows) > 1:
        w = np.asarray(per_label_weights, dtype="float64")
        w = w / np.sum(w)
        # Error global agregado por mes para MAE/RMSE de total y sMAPE ponderado
        agg_tot = eval_df.groupby("anio_mes", as_index=False)[["y", "y_pred"]].sum()
        m_tot = compute_metrics(agg_tot["y"].values, agg_tot["y_pred"].values)
        rows.append(
            {
                "evento": evento,
                "dimension": dimension,
                "etiqueta": "__RESUMEN_PONDERADO__",
                "modelo": modelo,
                "variante": variante,
                "algoritmo": algoritmo,
                "eval_mode": eval_mode,
                "n_meses": int(len(agg_tot)),
                "volumen_real": float(agg_tot["y"].sum()),
                "mae": float(np.sum(w * np.asarray(per_label_mae))),
                "rmse": float(np.sum(w * np.asarray(per_label_rmse))),
                "smape": float(np.sum(w * np.asarray(per_label_smape))),
                # Referencia extra en caso de agregación sumada: m_tot["smape"]
            }
        )
        _ = m_tot

    return pd.DataFrame(rows)


def weighted_smape_from_eval(eval_df: pd.DataFrame) -> float:
    """sMAPE ponderado por volumen real entre etiquetas."""
    vols: list[float] = []
    smapes: list[float] = []
    for _, grp in eval_df.groupby("etiqueta", sort=False):
        m = compute_metrics(grp["y"].values, grp["y_pred"].values)
        vols.append(max(float(grp["y"].sum()), 1.0))
        smapes.append(m["smape"])
    w = np.asarray(vols, dtype="float64")
    return float(np.sum((w / np.sum(w)) * np.asarray(smapes)))


# ---------------------------------------------------------------------------
# Selección pre-2026 (CV expansivo recursivo) y calibración de bandas 80%
# ---------------------------------------------------------------------------
def evaluate_cv_folds(
    algo_name: str,
    series_dim_df: pd.DataFrame,
    sup_df: pd.DataFrame,
    feature_cols: list[str],
    is_panel: bool,
    macro_lag_df: pd.DataFrame | None = None,
) -> tuple[float, pd.DataFrame]:
    """Evalúa un algoritmo/variante en los 3 folds pre-2026 (2023, 2024, 2025)."""
    input_cols = (["etiqueta"] + feature_cols) if is_panel else list(feature_cols)
    valid_df = sup_df[sup_df["anio_mes"] >= MODEL_TRAIN_START].dropna(subset=feature_cols)

    fold_preds: list[pd.DataFrame] = []
    for cutoff, target_months in CV_FOLDS:
        tr = valid_df[valid_df["anio_mes"] <= cutoff]
        w = compute_sample_weights(tr["anio_mes"])
        model = build_estimator(algo_name, feature_cols, is_panel)
        fit_estimator(model, tr[input_cols], tr["y_log"].values, w)
        preds = recursive_forecast(
            model=model,
            series_dim_df=series_dim_df,
            cutoff_mes=cutoff,
            target_months=target_months,
            feature_cols=feature_cols,
            is_panel=is_panel,
            macro_lag_df=macro_lag_df,
        )
        actuals = series_dim_df[series_dim_df["anio_mes"].isin(target_months)][
            ["etiqueta", "anio_mes", "y"]
        ].copy()
        actuals["y_log"] = np.log1p(actuals["y"].values)
        merged = preds.merge(actuals, on=["etiqueta", "anio_mes"], how="inner")
        fold_preds.append(merged)

    cv_df = pd.concat(fold_preds, ignore_index=True)
    score = weighted_smape_from_eval(cv_df)
    return score, cv_df


def select_best_algorithm_cv(
    series_dim_df: pd.DataFrame,
    sup_df: pd.DataFrame,
    feature_cols: list[str],
    is_panel: bool,
    macro_lag_df: pd.DataFrame | None = None,
    candidates: tuple[str, ...] = CANDIDATE_ALGOS,
) -> tuple[str, dict[str, float], pd.DataFrame]:
    """Elige el mejor algoritmo usando ÚNICAMENTE CV pre-2026 (2023–2025)."""
    scores: dict[str, float] = {}
    cv_dfs: dict[str, pd.DataFrame] = {}
    for algo in candidates:
        sc, cv_df = evaluate_cv_folds(
            algo_name=algo,
            series_dim_df=series_dim_df,
            sup_df=sup_df,
            feature_cols=feature_cols,
            is_panel=is_panel,
            macro_lag_df=macro_lag_df,
        )
        scores[algo] = sc
        cv_dfs[algo] = cv_df

    best_algo = min(scores, key=scores.get)
    return best_algo, scores, cv_dfs[best_algo]


def compute_horizon_sigmas(residual_df: pd.DataFrame) -> dict[int, float]:
    """Calcula desviación estándar empírica de residuos log por horizonte h=1..13."""
    df = residual_df.copy()
    df["err_log"] = df["y_pred_log"] - df["y_log"]
    sigmas: dict[int, float] = {}
    global_std = float(np.sqrt(np.mean(df["err_log"].values ** 2))) if not df.empty else 0.15
    global_std = max(global_std, 0.05)

    for h in range(1, 14):
        sub = df[df["horizonte"] == h]["err_log"].values
        if len(sub) >= 3:
            s = float(np.sqrt(np.mean(sub ** 2)))
        else:
            # Extrapolación suave para h=13 si no existe en folds de 12 meses
            prev = sigmas.get(h - 1, global_std)
            s = prev * np.sqrt(h / max(h - 1, 1))
        sigmas[h] = max(s, 0.04)

    # Monotonicidad suave: evitar bandas que se achiquen artificialmente en horizontes largos
    running_max = 0.0
    for h in range(1, 14):
        running_max = max(running_max, sigmas[h])
        sigmas[h] = 0.5 * sigmas[h] + 0.5 * running_max
    return sigmas


def apply_prediction_intervals(
    forecast_df: pd.DataFrame,
    sigmas: dict[int, float],
    z: float = Z_80,
) -> pd.DataFrame:
    """Agrega y_pred_low y y_pred_high (intervalo empírico 80%) en escala original."""
    out = forecast_df.copy()
    s_arr = out["horizonte"].map(lambda h: sigmas.get(int(h), sigmas[12])).values
    low_log = np.clip(out["y_pred_log"].values - z * s_arr, 0.0, None)
    high_log = out["y_pred_log"].values + z * s_arr
    out["y_pred_low"] = np.clip(np.expm1(low_log), 0.0, None)
    out["y_pred_high"] = np.clip(np.expm1(high_log), 0.0, None)
    return out


# ---------------------------------------------------------------------------
# Persistencia incremental y comparación A vs B en metricas.parquet
# ---------------------------------------------------------------------------
def upsert_metrics(new_df: pd.DataFrame) -> pd.DataFrame:
    """Actualiza data/predictions/metricas.parquet sin borrar otros eventos/modelos."""
    if METRICS_PATH.exists():
        existing = read_parquet_duckdb(METRICS_PATH)
        # Eliminar las llaves (evento, modelo, variante, eval_mode) que se están reemplazando
        keys = new_df[["evento", "modelo", "variante", "eval_mode"]].drop_duplicates()
        keys["_drop"] = True
        merged = existing.merge(
            keys, on=["evento", "modelo", "variante", "eval_mode"], how="left"
        )
        kept = merged[merged["_drop"].isna()].drop(columns=["_drop"])
        # Quitar columnas derivadas viejas antes de recalcular
        for c in (
            "mejora_vs_baseline_smape_pct",
            "delta_smape_a_menos_b",
            "delta_mae_a_menos_b",
        ):
            if c in kept.columns:
                kept = kept.drop(columns=[c])
        combined = pd.concat([kept, new_df], ignore_index=True)
    else:
        combined = new_df.copy()

    # Calcular mejora porcentual vs BASELINE
    base_ref = combined[combined["modelo"] == "BASELINE"][
        ["evento", "dimension", "etiqueta", "eval_mode", "smape"]
    ].rename(columns={"smape": "_base_smape"})
    combined = combined.merge(
        base_ref, on=["evento", "dimension", "etiqueta", "eval_mode"], how="left"
    )
    combined["mejora_vs_baseline_smape_pct"] = np.where(
        combined["_base_smape"] > 0,
        (combined["_base_smape"] - combined["smape"]) / combined["_base_smape"] * 100.0,
        np.nan,
    )
    combined = combined.drop(columns=["_base_smape"])

    # Calcular Δ error = error(A_puro) - error(modelo) (> 0 significa que mejora a A)
    a_ref = combined[combined["variante"] == "A_puro"][
        ["evento", "dimension", "etiqueta", "eval_mode", "smape", "mae"]
    ].rename(columns={"smape": "_a_smape", "mae": "_a_mae"})
    combined = combined.merge(
        a_ref, on=["evento", "dimension", "etiqueta", "eval_mode"], how="left"
    )
    combined["delta_smape_a_menos_b"] = np.where(
        combined["modelo"] == "B",
        combined["_a_smape"] - combined["smape"],
        np.nan,
    )
    combined["delta_mae_a_menos_b"] = np.where(
        combined["modelo"] == "B",
        combined["_a_mae"] - combined["mae"],
        np.nan,
    )
    combined = combined.drop(columns=["_a_smape", "_a_mae"])

    combined = combined.sort_values(
        ["evento", "dimension", "eval_mode", "modelo", "variante", "etiqueta"]
    ).reset_index(drop=True)
    write_parquet_duckdb(combined, METRICS_PATH)
    return combined
