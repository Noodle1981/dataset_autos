"""Entrenamiento, ablación y escenarios 2027 del Modelo B ('Macro').

Reutiliza exactamente las mismas series, splits, algoritmos base y métricas que el
Modelo A, agregando variables macroeconómicas rezagadas sin fuga de información
(salarios con lag >= 4 meses, inflación con lag >= 2, dólar y riesgo país con lag >= 1).

Realiza ablación por grupos de variables (A_puro, B_dolar, B_riesgo_pais, B_salarios,
B_inflacion, B_todo) y selecciona la variante principal de B únicamente por CV pre-2026.

Uso:
    python ml/train_model_b.py --evento inscripciones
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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ml.common import (
    ALL_MACRO_COLS,
    DIMENSIONS,
    FORECAST_MONTHS,
    MACRO_GROUPS,
    METRICS_PATH,
    MODEL_TRAIN_START,
    PRED_DIR,
    PURE_FEATURES,
    SCENARIOS_PATH,
    TEST_END,
    TEST_MONTHS,
    TRAIN_END,
    VALID_EVENTS,
    WF_MONTHS,
    apply_prediction_intervals,
    build_estimator,
    build_macro_2027_scenarios,
    build_macro_lag_features,
    build_supervised_df,
    compute_horizon_sigmas,
    compute_sample_weights,
    evaluate_cv_folds,
    fit_estimator,
    load_event_series,
    load_macro_panel,
    read_parquet_duckdb,
    recursive_forecast,
    seasonal_naive_forecast,
    summarize_dimension_metrics,
    upsert_metrics,
    walk_forward_forecast,
    weighted_smape_from_eval,
    write_parquet_duckdb,
)

ABLATION_VARIANTS: dict[str, list[str]] = {
    "A_puro": list(PURE_FEATURES),
    "B_dolar": list(PURE_FEATURES) + list(MACRO_GROUPS["dolar"]),
    "B_riesgo_pais": list(PURE_FEATURES) + list(MACRO_GROUPS["riesgo_pais"]),
    "B_salarios": list(PURE_FEATURES) + list(MACRO_GROUPS["salarios"]),
    "B_inflacion": list(PURE_FEATURES) + list(MACRO_GROUPS["inflacion"]),
    "B_todo": list(PURE_FEATURES) + list(ALL_MACRO_COLS),
}
MACRO_ONLY_VARIANTS: tuple[str, ...] = (
    "B_dolar",
    "B_riesgo_pais",
    "B_salarios",
    "B_inflacion",
    "B_todo",
)


def _get_model_a_algo_map(evento: str) -> dict[str, str]:
    """Recupera el algoritmo ganador de Modelo A por dimensión para comparación justa."""
    if not METRICS_PATH.exists():
        raise FileNotFoundError(
            "Primero ejecutá `python ml/train_model_a.py --evento ...` para crear metricas.parquet."
        )
    m = read_parquet_duckdb(METRICS_PATH)
    sub = m[(m["evento"] == evento) & (m["variante"] == "A_puro") & (m["eval_mode"] == "test_2026")]
    algo_map: dict[str, str] = {}
    for dim in DIMENSIONS:
        dsub = sub[sub["dimension"] == dim]
        if dsub.empty:
            raise ValueError(f"Faltan métricas de Modelo A para {evento}/{dim}.")
        algo_map[dim] = str(dsub["algoritmo"].iloc[0])
    return algo_map


def run_model_b(evento: str, top_n_marcas: int = 15) -> None:
    t0 = time.perf_counter()
    print(f"=== Modelo B (Macro + Ablación) | evento={evento} ===")

    algo_map = _get_model_a_algo_map(evento)
    full_series = load_event_series(evento, top_n_marcas=top_n_marcas)
    macro_raw = load_macro_panel()
    macro_lags_obs = build_macro_lag_features(macro_raw)

    # Verificar estrictamente que salarios con lag >= 4 NO tiene NaN en 2019-01..2026-11
    obs_window = macro_lags_obs[
        (macro_lags_obs["anio_mes"] >= MODEL_TRAIN_START)
        & (macro_lags_obs["anio_mes"] <= TEST_END)
    ]
    sal_nulls = int(obs_window[MACRO_GROUPS["salarios"]].isna().sum().sum())
    assert sal_nulls == 0, f"Hay {sal_nulls} NaNs en features de salarios en 2019-01..2026-11"
    all_macro_nulls = int(obs_window[ALL_MACRO_COLS].isna().sum().sum())
    assert all_macro_nulls == 0, f"Hay {all_macro_nulls} NaNs en features macro en 2019-01..2026-11"
    print(
        f"Macro validado sin NaNs ni leakage en {MODEL_TRAIN_START}..{TEST_END} "
        f"(salarios lag>=4, inflación lag>=2, dólar/RP lag>=1)."
    )

    # Construir escenarios macro 2027 (incluye regla explícita para salarios 2026-09..11)
    macro_scenarios, scenario_summary = build_macro_2027_scenarios(macro_raw)
    write_parquet_duckdb(scenario_summary, SCENARIOS_PATH)

    for sc_name, sc_lags in macro_scenarios.items():
        sc_win = sc_lags[sc_lags["anio_mes"].isin(FORECAST_MONTHS)]
        n_na = int(sc_win[ALL_MACRO_COLS].isna().sum().sum())
        assert n_na == 0, f"Escenario {sc_name} tiene {n_na} NaNs en 2026-12..2027-12"

    all_ablation_rows: list[pd.DataFrame] = []
    all_pred_frames: list[pd.DataFrame] = []
    all_metric_frames: list[pd.DataFrame] = []
    comparison_summary: list[dict[str, object]] = []
    scenario_summary_lines: list[dict[str, object]] = []

    for dim in DIMENSIONS:
        dim_t0 = time.perf_counter()
        algo = algo_map[dim]
        is_panel = dim != "global"
        s_dim = full_series[full_series["dimension"] == dim].copy()
        sup_df = build_supervised_df(s_dim, macro_lag_df=macro_lags_obs)

        test_actual = s_dim[s_dim["anio_mes"].isin(TEST_MONTHS)][["etiqueta", "anio_mes", "y"]].copy()
        test_actual["y_log"] = np.log1p(test_actual["y"].values)
        base_test = seasonal_naive_forecast(s_dim, TRAIN_END, TEST_MONTHS).merge(
            test_actual[["etiqueta", "anio_mes", "y"]], on=["etiqueta", "anio_mes"], how="inner"
        )
        base_wf = sup_df[sup_df["anio_mes"].isin(WF_MONTHS)][
            ["etiqueta", "anio_mes", "y", "log_lag_12"]
        ].copy()
        base_wf["y_pred"] = np.clip(np.expm1(base_wf["log_lag_12"].values), 0.0, None)
        base_wf["horizonte"] = 1

        cv_scores: dict[str, float] = {}
        cv_dfs: dict[str, pd.DataFrame] = {}
        test_dfs: dict[str, pd.DataFrame] = {}
        wf_dfs: dict[str, pd.DataFrame] = {}

        # Ablación completa de las 6 variantes (usando mismo algoritmo que A para aislar efecto macro)
        for var_name, feat_cols in ABLATION_VARIANTS.items():
            input_cols = (["etiqueta"] + feat_cols) if is_panel else list(feat_cols)

            # 1) CV pre-2026
            cv_smape, cv_df = evaluate_cv_folds(
                algo_name=algo,
                series_dim_df=s_dim,
                sup_df=sup_df,
                feature_cols=feat_cols,
                is_panel=is_panel,
                macro_lag_df=macro_lags_obs if var_name != "A_puro" else None,
            )
            cv_scores[var_name] = cv_smape
            cv_dfs[var_name] = cv_df

            # 2) Holdout 2026 recursivo
            tr_2025 = sup_df[
                (sup_df["anio_mes"] >= MODEL_TRAIN_START) & (sup_df["anio_mes"] <= TRAIN_END)
            ].dropna(subset=feat_cols)
            assert tr_2025["anio_mes"].max() == TRAIN_END
            w_2025 = compute_sample_weights(tr_2025["anio_mes"])
            model_2025 = build_estimator(algo, feat_cols, is_panel)
            fit_estimator(model_2025, tr_2025[input_cols], tr_2025["y_log"].values, w_2025)
            test_pred = recursive_forecast(
                model=model_2025,
                series_dim_df=s_dim,
                cutoff_mes=TRAIN_END,
                target_months=TEST_MONTHS,
                feature_cols=feat_cols,
                is_panel=is_panel,
                macro_lag_df=macro_lags_obs if var_name != "A_puro" else None,
            )
            test_eval = test_pred.merge(test_actual, on=["etiqueta", "anio_mes"], how="inner")
            test_dfs[var_name] = test_eval

            # 3) Walk-forward 1-paso (2024-01..2026-11)
            wf_eval = walk_forward_forecast(
                algo_name=algo,
                sup_df=sup_df,
                feature_cols=feat_cols,
                wf_months=WF_MONTHS,
                is_panel=is_panel,
            )
            wf_dfs[var_name] = wf_eval

            # Guardar tabla de ablación (nivel resumen ponderado / global)
            t_smape = weighted_smape_from_eval(test_eval)
            w_smape = weighted_smape_from_eval(wf_eval)
            modelo_lbl = "A" if var_name == "A_puro" else "B"

            for eval_mode, df_ev, smape_val in (
                ("cv_pre2026", cv_df, cv_smape),
                ("test_2026", test_eval, t_smape),
                ("walk_forward", wf_eval, w_smape),
            ):
                m_df = summarize_dimension_metrics(
                    df_ev, evento, dim, modelo_lbl, var_name, algo, eval_mode
                )
                key_et = "TOTAL" if dim == "global" else "__RESUMEN_PONDERADO__"
                row = m_df[m_df["etiqueta"] == key_et].iloc[0]
                all_ablation_rows.append(
                    pd.DataFrame(
                        [
                            {
                                "evento": evento,
                                "dimension": dim,
                                "algoritmo": algo,
                                "variante": var_name,
                                "eval_mode": eval_mode,
                                "n_features": len(feat_cols),
                                "mae": float(row["mae"]),
                                "rmse": float(row["rmse"]),
                                "smape": float(smape_val),
                            }
                        ]
                    )
                )

            # Guardar todas las variantes B en metricas.parquet (no sobrescribir A_puro)
            if var_name != "A_puro":
                for eval_mode, df_ev in (
                    ("cv_pre2026", cv_df),
                    ("test_2026", test_eval),
                    ("walk_forward", wf_eval),
                ):
                    all_metric_frames.append(
                        summarize_dimension_metrics(
                            df_ev, evento, dim, "B", var_name, algo, eval_mode
                        )
                    )

        # Seleccionar la mejor variante macro ÚNICAMENTE por CV pre-2026
        selected_var = min(MACRO_ONLY_VARIANTS, key=lambda v: cv_scores[v])
        selected_cols = ABLATION_VARIANTS[selected_var]
        selected_input_cols = (["etiqueta"] + selected_cols) if is_panel else list(selected_cols)

        # Guardar también como alias 'B_seleccionado' en metricas.parquet
        for eval_mode, df_ev in (
            ("cv_pre2026", cv_dfs[selected_var]),
            ("test_2026", test_dfs[selected_var]),
            ("walk_forward", wf_dfs[selected_var]),
        ):
            all_metric_frames.append(
                summarize_dimension_metrics(
                    df_ev, evento, dim, "B", "B_seleccionado", algo, eval_mode
                )
            )

        # Calibración de bandas 80% para la variante seleccionada
        sigmas = compute_horizon_sigmas(
            pd.concat([cv_dfs[selected_var], test_dfs[selected_var]], ignore_index=True)
        )

        # 4) Entrenar variante seleccionada en 2019-01..2026-11 y proyectar 3 escenarios 2027
        tr_all = sup_df[
            (sup_df["anio_mes"] >= MODEL_TRAIN_START) & (sup_df["anio_mes"] <= TEST_END)
        ].dropna(subset=selected_cols)
        assert tr_all["anio_mes"].max() == TEST_END
        w_all = compute_sample_weights(tr_all["anio_mes"])
        model_full = build_estimator(algo, selected_cols, is_panel)
        fit_estimator(model_full, tr_all[selected_input_cols], tr_all["y_log"].values, w_all)

        # Construir predicciones parquet de Modelo B (variante seleccionada)
        test_out = test_dfs[selected_var][["etiqueta", "anio_mes", "horizonte", "y", "y_pred"]].copy()
        test_out = test_out.merge(
            base_test[["etiqueta", "anio_mes", "y_pred"]].rename(columns={"y_pred": "y_baseline"}),
            on=["etiqueta", "anio_mes"],
            how="left",
        )
        test_out["evento"] = evento
        test_out["dimension"] = dim
        test_out["modelo"] = "B"
        test_out["variante"] = selected_var
        test_out["algoritmo"] = algo
        test_out["tipo"] = "test_2026"
        test_out["escenario"] = "macro_real"
        test_out = apply_prediction_intervals(
            test_out.assign(y_pred_log=np.log1p(test_out["y_pred"].values)), sigmas
        ).drop(columns=["y_pred_log"])

        wf_out = wf_dfs[selected_var][["etiqueta", "anio_mes", "horizonte", "y", "y_pred"]].copy()
        wf_out = wf_out.merge(
            base_wf[["etiqueta", "anio_mes", "y_pred"]].rename(columns={"y_pred": "y_baseline"}),
            on=["etiqueta", "anio_mes"],
            how="left",
        )
        wf_out["evento"] = evento
        wf_out["dimension"] = dim
        wf_out["modelo"] = "B"
        wf_out["variante"] = selected_var
        wf_out["algoritmo"] = algo
        wf_out["tipo"] = "walk_forward"
        wf_out["escenario"] = "macro_real"
        wf_out["y_pred_low"] = np.nan
        wf_out["y_pred_high"] = np.nan

        cols_out = [
            "evento", "dimension", "etiqueta", "modelo", "variante", "algoritmo",
            "tipo", "escenario", "anio_mes", "horizonte",
            "y", "y_pred", "y_pred_low", "y_pred_high", "y_baseline",
        ]
        all_pred_frames.extend([test_out[cols_out], wf_out[cols_out]])

        base_fc = seasonal_naive_forecast(s_dim, TEST_END, FORECAST_MONTHS)
        sc_vols: dict[str, float] = {}
        for sc_name, sc_lags in macro_scenarios.items():
            fc_raw = recursive_forecast(
                model=model_full,
                series_dim_df=s_dim,
                cutoff_mes=TEST_END,
                target_months=FORECAST_MONTHS,
                feature_cols=selected_cols,
                is_panel=is_panel,
                macro_lag_df=sc_lags,
            )
            fc_sc = apply_prediction_intervals(fc_raw, sigmas)
            fc_out = fc_sc[["etiqueta", "anio_mes", "horizonte", "y_pred", "y_pred_low", "y_pred_high"]].copy()
            fc_out = fc_out.merge(
                base_fc[["etiqueta", "anio_mes", "y_pred"]].rename(columns={"y_pred": "y_baseline"}),
                on=["etiqueta", "anio_mes"],
                how="left",
            )
            fc_out["evento"] = evento
            fc_out["dimension"] = dim
            fc_out["modelo"] = "B"
            fc_out["variante"] = selected_var
            fc_out["algoritmo"] = algo
            fc_out["tipo"] = "forecast_2027"
            fc_out["escenario"] = sc_name
            fc_out["y"] = np.nan
            all_pred_frames.append(fc_out[cols_out])
            sc_vols[sc_name] = float(fc_out[fc_out["anio_mes"].str.startswith("2027-")]["y_pred"].sum())

        a_t = weighted_smape_from_eval(test_dfs["A_puro"])
        b_sel_t = weighted_smape_from_eval(test_dfs[selected_var])
        b_all_t = weighted_smape_from_eval(test_dfs["B_todo"])
        a_w = weighted_smape_from_eval(wf_dfs["A_puro"])
        b_sel_w = weighted_smape_from_eval(wf_dfs[selected_var])
        b_all_w = weighted_smape_from_eval(wf_dfs["B_todo"])

        print(
            f"\n[{dim}] algo={algo} | B_seleccionado (CV pre-2026)={selected_var} "
            f"({time.perf_counter() - dim_t0:.1f}s)"
        )
        comparison_summary.append(
            {
                "dimension": dim,
                "algo": algo,
                "B_sel": selected_var,
                "A_test26": round(a_t, 2),
                "B_sel_test26": round(b_sel_t, 2),
                "d_sel_t26": round(a_t - b_sel_t, 2),
                "B_todo_test26": round(b_all_t, 2),
                "A_wf": round(a_w, 2),
                "B_sel_wf": round(b_sel_w, 2),
                "d_sel_wf": round(a_w - b_sel_w, 2),
                "B_todo_wf": round(b_all_w, 2),
            }
        )
        scenario_summary_lines.append(
            {
                "dimension": dim,
                "B_sel": selected_var,
                "base_2027": round(sc_vols["base"]),
                "optimista_2027": round(sc_vols["optimista"]),
                "pesimista_2027": round(sc_vols["pesimista"]),
            }
        )

    ablation_df = pd.concat(all_ablation_rows, ignore_index=True)
    ablation_path = PRED_DIR / "modelo=B" / evento / "ablacion.parquet"
    write_parquet_duckdb(ablation_df, ablation_path)

    pred_df = pd.concat(all_pred_frames, ignore_index=True)
    pred_path = PRED_DIR / "modelo=B" / evento / "predicciones.parquet"
    write_parquet_duckdb(pred_df, pred_path)

    metrics_df = pd.concat(all_metric_frames, ignore_index=True)
    upsert_metrics(metrics_df)

    # Imprimir tablas completas
    print("\n--- TABLA DE ABLACIÓN (sMAPE % por dimensión y evaluación) ---")
    piv = ablation_df.pivot_table(
        index=["dimension", "variante"],
        columns="eval_mode",
        values="smape",
        aggfunc="first",
    ).round(2)
    print(piv[["cv_pre2026", "test_2026", "walk_forward"]].to_string())

    print("\n--- COMPARACIÓN A vs B (d = A - B; positivo = B mejora a A) ---")
    print(pd.DataFrame(comparison_summary).to_string(index=False))

    print("\n--- PROYECCIÓN 2027 POR ESCENARIO MACRO ---")
    print(pd.DataFrame(scenario_summary_lines).to_string(index=False))

    print(f"\nGuardado: {pred_path} ({len(pred_df):,} filas)")
    print(f"Guardado: {ablation_path} ({len(ablation_df):,} filas)")
    print(f"Guardado: {SCENARIOS_PATH} ({len(scenario_summary):,} filas)")
    print(f"Tiempo total: {time.perf_counter() - t0:.1f}s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Entrena Modelo B (macro) para un evento DNRPA.")
    parser.add_argument("--evento", default="inscripciones", choices=VALID_EVENTS)
    parser.add_argument("--top-marcas", type=int, default=15)
    args = parser.parse_args()
    run_model_b(args.evento, top_n_marcas=args.top_marcas)


if __name__ == "__main__":
    main()
