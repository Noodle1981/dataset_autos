"""Entrenamiento, validación y proyección 2027 del Modelo A ('Puro').

Usa exclusivamente la historia de la propia serie (lags, medias móviles, calendario,
tendencia y bandera de pandemia 2020) y compara siempre contra el Baseline Estacional.

Uso:
    python ml/train_model_a.py --evento inscripciones
"""

from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

# Permitir ejecutar directamente como script desde la raíz del repo
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ml.common import (
    DIMENSIONS,
    FORECAST_MONTHS,
    MODEL_TRAIN_START,
    PRED_DIR,
    PURE_FEATURES,
    TEST_END,
    TEST_MONTHS,
    TRAIN_END,
    VALID_EVENTS,
    WF_MONTHS,
    apply_prediction_intervals,
    build_estimator,
    build_supervised_df,
    compute_horizon_sigmas,
    compute_sample_weights,
    fit_estimator,
    load_event_series,
    recursive_forecast,
    seasonal_naive_forecast,
    select_best_algorithm_cv,
    summarize_dimension_metrics,
    upsert_metrics,
    walk_forward_forecast,
    write_parquet_duckdb,
)


def run_model_a(evento: str, top_n_marcas: int = 15) -> None:
    t0 = time.perf_counter()
    print(f"=== Modelo A (Puro) | evento={evento} ===")
    full_series = load_event_series(evento, top_n_marcas=top_n_marcas)
    print(
        f"Series cargadas: {len(full_series):,} filas "
        f"({full_series[['dimension', 'etiqueta']].drop_duplicates().shape[0]} series x 107 meses)"
    )

    all_pred_frames: list[pd.DataFrame] = []
    all_metric_frames: list[pd.DataFrame] = []
    summary_lines: list[dict[str, object]] = []

    for dim in DIMENSIONS:
        dim_t0 = time.perf_counter()
        s_dim = full_series[full_series["dimension"] == dim].copy()
        is_panel = dim != "global"
        sup_df = build_supervised_df(s_dim, macro_lag_df=None)
        input_cols = (["etiqueta"] + PURE_FEATURES) if is_panel else list(PURE_FEATURES)

        # 1) Selección de algoritmo exclusivamente en CV pre-2026 (2023–2025)
        best_algo, cv_scores, best_cv_df = select_best_algorithm_cv(
            series_dim_df=s_dim,
            sup_df=sup_df,
            feature_cols=PURE_FEATURES,
            is_panel=is_panel,
            macro_lag_df=None,
        )
        all_metric_frames.append(
            summarize_dimension_metrics(
                best_cv_df, evento, dim, "A", "A_puro", best_algo, "cv_pre2026"
            )
        )

        # 2) Holdout 2026 recursivo (train <= 2025-12)
        tr_2025 = sup_df[
            (sup_df["anio_mes"] >= MODEL_TRAIN_START) & (sup_df["anio_mes"] <= TRAIN_END)
        ].dropna(subset=PURE_FEATURES)
        assert tr_2025["anio_mes"].max() == TRAIN_END, "Fuga detectada en split de Test 2026"
        w_2025 = compute_sample_weights(tr_2025["anio_mes"])
        model_2025 = build_estimator(best_algo, PURE_FEATURES, is_panel)
        fit_estimator(model_2025, tr_2025[input_cols], tr_2025["y_log"].values, w_2025)

        test_pred = recursive_forecast(
            model=model_2025,
            series_dim_df=s_dim,
            cutoff_mes=TRAIN_END,
            target_months=TEST_MONTHS,
            feature_cols=PURE_FEATURES,
            is_panel=is_panel,
            macro_lag_df=None,
        )
        test_actual = s_dim[s_dim["anio_mes"].isin(TEST_MONTHS)][["etiqueta", "anio_mes", "y"]].copy()
        test_actual["y_log"] = np.log1p(test_actual["y"].values)
        test_eval = test_pred.merge(test_actual, on=["etiqueta", "anio_mes"], how="inner")

        # Baseline estacional en Test 2026
        base_test = seasonal_naive_forecast(s_dim, TRAIN_END, TEST_MONTHS).merge(
            test_actual[["etiqueta", "anio_mes", "y"]], on=["etiqueta", "anio_mes"], how="inner"
        )

        m_a_test = summarize_dimension_metrics(
            test_eval, evento, dim, "A", "A_puro", best_algo, "test_2026"
        )
        m_b_test = summarize_dimension_metrics(
            base_test, evento, dim, "BASELINE", "naive_estacional", "seasonal_naive", "test_2026"
        )
        all_metric_frames.extend([m_a_test, m_b_test])

        # 3) Walk-forward 1-paso (2024-01..2026-11, 35 meses)
        wf_eval = walk_forward_forecast(
            algo_name=best_algo,
            sup_df=sup_df,
            feature_cols=PURE_FEATURES,
            wf_months=WF_MONTHS,
            is_panel=is_panel,
        )
        # Baseline estacional 1-paso para los mismos 35 meses
        base_wf = sup_df[sup_df["anio_mes"].isin(WF_MONTHS)][
            ["etiqueta", "anio_mes", "y", "log_lag_12"]
        ].copy()
        base_wf["y_pred"] = np.clip(np.expm1(base_wf["log_lag_12"].values), 0.0, None)
        base_wf["horizonte"] = 1

        m_a_wf = summarize_dimension_metrics(
            wf_eval, evento, dim, "A", "A_puro", best_algo, "walk_forward"
        )
        m_b_wf = summarize_dimension_metrics(
            base_wf, evento, dim, "BASELINE", "naive_estacional", "seasonal_naive", "walk_forward"
        )
        all_metric_frames.extend([m_a_wf, m_b_wf])

        # 4) Proyección 2027 (2026-12..2027-12) reentrenando con toda la historia
        tr_all = sup_df[
            (sup_df["anio_mes"] >= MODEL_TRAIN_START) & (sup_df["anio_mes"] <= TEST_END)
        ].dropna(subset=PURE_FEATURES)
        assert tr_all["anio_mes"].max() == TEST_END
        w_all = compute_sample_weights(tr_all["anio_mes"])
        model_full = build_estimator(best_algo, PURE_FEATURES, is_panel)
        fit_estimator(model_full, tr_all[input_cols], tr_all["y_log"].values, w_all)

        fc_raw = recursive_forecast(
            model=model_full,
            series_dim_df=s_dim,
            cutoff_mes=TEST_END,
            target_months=FORECAST_MONTHS,
            feature_cols=PURE_FEATURES,
            is_panel=is_panel,
            macro_lag_df=None,
        )
        sigmas = compute_horizon_sigmas(pd.concat([best_cv_df, test_eval], ignore_index=True))
        fc_2027 = apply_prediction_intervals(fc_raw, sigmas)

        # Ensamblar registros de predicciones para esta dimensión
        hist_out = s_dim[["etiqueta", "anio_mes", "y"]].copy()
        hist_out["evento"] = evento
        hist_out["dimension"] = dim
        hist_out["modelo"] = "A"
        hist_out["variante"] = "A_puro"
        hist_out["algoritmo"] = best_algo
        hist_out["tipo"] = "historico"
        hist_out["escenario"] = "real"
        hist_out["horizonte"] = 0
        hist_out["y_pred"] = np.nan
        hist_out["y_pred_low"] = np.nan
        hist_out["y_pred_high"] = np.nan
        hist_out["y_baseline"] = np.nan

        test_out = test_eval[["etiqueta", "anio_mes", "horizonte", "y", "y_pred"]].copy()
        test_out = test_out.merge(
            base_test[["etiqueta", "anio_mes", "y_pred"]].rename(columns={"y_pred": "y_baseline"}),
            on=["etiqueta", "anio_mes"],
            how="left",
        )
        test_out["evento"] = evento
        test_out["dimension"] = dim
        test_out["modelo"] = "A"
        test_out["variante"] = "A_puro"
        test_out["algoritmo"] = best_algo
        test_out["tipo"] = "test_2026"
        test_out["escenario"] = "inercial"
        test_out = apply_prediction_intervals(
            test_out.assign(y_pred_log=np.log1p(test_out["y_pred"].values)), sigmas
        ).drop(columns=["y_pred_log"])

        wf_out = wf_eval[["etiqueta", "anio_mes", "horizonte", "y", "y_pred"]].copy()
        wf_out = wf_out.merge(
            base_wf[["etiqueta", "anio_mes", "y_pred"]].rename(columns={"y_pred": "y_baseline"}),
            on=["etiqueta", "anio_mes"],
            how="left",
        )
        wf_out["evento"] = evento
        wf_out["dimension"] = dim
        wf_out["modelo"] = "A"
        wf_out["variante"] = "A_puro"
        wf_out["algoritmo"] = best_algo
        wf_out["tipo"] = "walk_forward"
        wf_out["escenario"] = "inercial"
        wf_out["y_pred_low"] = np.nan
        wf_out["y_pred_high"] = np.nan

        base_fc = seasonal_naive_forecast(s_dim, TEST_END, FORECAST_MONTHS)
        fc_out = fc_2027[["etiqueta", "anio_mes", "horizonte", "y_pred", "y_pred_low", "y_pred_high"]].copy()
        fc_out = fc_out.merge(
            base_fc[["etiqueta", "anio_mes", "y_pred"]].rename(columns={"y_pred": "y_baseline"}),
            on=["etiqueta", "anio_mes"],
            how="left",
        )
        fc_out["evento"] = evento
        fc_out["dimension"] = dim
        fc_out["modelo"] = "A"
        fc_out["variante"] = "A_puro"
        fc_out["algoritmo"] = best_algo
        fc_out["tipo"] = "forecast_2027"
        fc_out["escenario"] = "inercial"
        fc_out["y"] = np.nan

        cols_out = [
            "evento", "dimension", "etiqueta", "modelo", "variante", "algoritmo",
            "tipo", "escenario", "anio_mes", "horizonte",
            "y", "y_pred", "y_pred_low", "y_pred_high", "y_baseline",
        ]
        all_pred_frames.extend([hist_out[cols_out], test_out[cols_out], wf_out[cols_out], fc_out[cols_out]])

        # Resumen en consola
        key_et = "TOTAL" if dim == "global" else "__RESUMEN_PONDERADO__"
        b_t_smape = float(m_b_test.loc[m_b_test["etiqueta"] == key_et, "smape"].iloc[0])
        a_t_smape = float(m_a_test.loc[m_a_test["etiqueta"] == key_et, "smape"].iloc[0])
        a_t_mae = float(m_a_test.loc[m_a_test["etiqueta"] == key_et, "mae"].iloc[0])
        b_w_smape = float(m_b_wf.loc[m_b_wf["etiqueta"] == key_et, "smape"].iloc[0])
        a_w_smape = float(m_a_wf.loc[m_a_wf["etiqueta"] == key_et, "smape"].iloc[0])
        vol_2027 = float(fc_out[fc_out["anio_mes"].str.startswith("2027-")]["y_pred"].sum())
        vol_2026_11 = float(test_actual["y"].sum())

        scores_str = " | ".join(f"{k}:{v:.2f}%" for k, v in cv_scores.items())
        print(
            f"\n[{dim}] ganador CV pre-2026: {best_algo} ({scores_str}) "
            f"({time.perf_counter() - dim_t0:.1f}s)"
        )
        summary_lines.append(
            {
                "dimension": dim,
                "algo": best_algo,
                "cv_pre2026_smape": round(cv_scores[best_algo], 2),
                "base_test26_smape": round(b_t_smape, 2),
                "A_test26_smape": round(a_t_smape, 2),
                "mejora_test26_%": round((b_t_smape - a_t_smape) / b_t_smape * 100.0, 1),
                "A_test26_mae": round(a_t_mae, 1),
                "base_wf_smape": round(b_w_smape, 2),
                "A_wf_smape": round(a_w_smape, 2),
                "mejora_wf_%": round((b_w_smape - a_w_smape) / b_w_smape * 100.0, 1),
                "real_2026_11m": round(vol_2026_11),
                "proy_2027_12m": round(vol_2027),
            }
        )

    pred_df = pd.concat(all_pred_frames, ignore_index=True)
    pred_path = PRED_DIR / "modelo=A" / evento / "predicciones.parquet"
    write_parquet_duckdb(pred_df, pred_path)

    metrics_df = pd.concat(all_metric_frames, ignore_index=True)
    upsert_metrics(metrics_df)

    print("\n--- RESUMEN MODELO A (PURO) ---")
    print(pd.DataFrame(summary_lines).to_string(index=False))
    print(f"\nGuardado: {pred_path} ({len(pred_df):,} filas)")
    print(f"Tiempo total: {time.perf_counter() - t0:.1f}s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Entrena Modelo A (puro) para un evento DNRPA.")
    parser.add_argument("--evento", default="inscripciones", choices=VALID_EVENTS)
    parser.add_argument("--top-marcas", type=int, default=15)
    args = parser.parse_args()
    run_model_a(args.evento, top_n_marcas=args.top_marcas)


if __name__ == "__main__":
    main()
