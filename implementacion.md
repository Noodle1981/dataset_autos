# Plan de implementación — Dataset Autos (DNRPA)

Documento de contexto y estado real del proyecto (actualizado).

## 1. Hallazgos del dataset
- **Rango:** `2018-01` a `2026-11` (107 meses completos en los 6 eventos; diciembre 2026 ausente).
- **Volumen total:** **23.531.512 filas** en 642 archivos CSV (`5,85 GB` crudos → `411,9 MB` en Parquet ZSTD).
- **Esquema común de 25 columnas crudas** en las 6 carpetas (`bajas`, `robos`, `embargos`, `prendas`, `inscripciones`, `transferencias`):
  `tramite_tipo, tramite_fecha, fecha_inscripcion_inicial, registro_seccional_codigo, registro_seccional_descripcion, registro_seccional_provincia, automotor_origen, automotor_anio_modelo, automotor_tipo_codigo, automotor_tipo_descripcion, automotor_marca_codigo, automotor_marca_descripcion, automotor_modelo_codigo, automotor_modelo_descripcion, automotor_uso_codigo, automotor_uso_descripcion, titular_tipo_persona, titular_domicilio_localidad, titular_domicilio_provincia, titular_genero, titular_anio_nacimiento, titular_pais_nacimiento, titular_porcentaje_titularidad, titular_domicilio_provincia_id, titular_pais_nacimiento_id`
- **Cada fila es un trámite (o cotitular), no un vehículo con patente:** no se sigue un auto individual; se analizan y predicen conteos agregados.

### Problemas de calidad resueltos en el ETL (`etl/csv_to_parquet.py`)
1. **Encabezados inconsistentes entre años:** comillas variables y renombrado `*_indec_id` → `*_id` unificados con `union_by_name=true` y `COALESCE`.
2. **Textos y provincias:** normalizados a mayúsculas sin tildes; provincias unificadas en exactamente las **24 jurisdicciones argentinas** (ej. `C.AUTONOMA DE BS.AS` → `CIUDAD AUTONOMA DE BUENOS AIRES`, `T.DEL FUEGO` → `TIERRA DEL FUEGO`).
3. **Años de modelo inválidos/nulos (`anio_modelo_limpio`):** de `126.780` registros con año nulo o fuera de rango (`20`, `0`, `9999`, etc.), se rescataron **126.767 (99,99%)** usando `YEAR(fecha_inscripcion_inicial)`, conservando autos clásicos reales (`1920–1949`) y sin borrar filas.
4. **Marcas y modelos fragmentados (`marca_limpia` y `modelo_base`):** limpieza de guiones/espacios/alias (`MERCEDES-BENZ` → `MERCEDES BENZ`) y extracción de modelo base (reducción de `189.620` modelos crudos a `29.792` familias base, ej. `VOLKSWAGEN GOL`, `TOYOTA HILUX`, `FIAT CRONOS`).
5. **Subtipos mezclados (`subtipo`):** separación explícita dentro de cada evento (`ROBO` vs `RECUPERO`, `EMBARGO` vs `LEVANTAMIENTO`, `NACIONAL` vs `IMPORTADO`, etc.).
6. **Titularidad compartida (`peso_tramite`):** `titular_porcentaje_titularidad / 100.0` (default `1.0`) para medir tanto trámites (`COUNT(*)`) como vehículos estimados (`SUM(peso_tramite)`) sin eliminar cotitulares.
7. **Edades inválidas en personas físicas (`0,02%`):** se conservan las filas con `edad_titular = NULL` y `rango_etario = 'DESCONOCIDO'`.
8. **ZIPs de `embargos/`:** eliminados para evitar duplicación; los 6 eventos tienen exactamente 107 CSV.

---

## 2. Pipeline ETL — COMPLETADO
- **Script:** `etl/csv_to_parquet.py` (Python + DuckDB + Parquet ZSTD con Hive Partitioning `data/parquet/<evento>/anio=YYYY/`).
- **Resultado validado (0 filas perdidas):**
  - `robos`: 333.236 filas (`7,0 MB`)
  - `bajas`: 340.070 filas (`7,9 MB`)
  - `embargos`: 523.555 filas (`11,9 MB`)
  - `prendas`: 2.745.561 filas (`42,2 MB`)
  - `inscripciones`: 4.413.272 filas (`55,6 MB`)
  - `transferencias`: 15.175.818 filas (`287,3 MB`)

---

## 2b. Datos macroeconómicos — DESCARGADOS
- **Script:** `etl/macro_download.py` → `data/macro/macro_mensual.parquet` (107 meses, `2018-01` a `2026-11`, misma ventana que los trámites) + crudos en `data/macro/raw/`.
- **Fuentes públicas sin API key:** ArgentinaDatos (riesgo país, dólares, inflación) y API de Series de Tiempo de datos.gob.ar (índice de salarios INDEC).

| Variable | Columnas | Cobertura | Observación |
|---|---|---|---|
| Riesgo país | `riesgo_pais_prom`, `riesgo_pais_cierre` | 107/107 | Salta de ~480 (ago-2026) a ~920 (nov-2026): cambio de régimen en el test |
| Dólar oficial / blue / CCL | `dolar_*_prom`, `dolar_*_cierre` | 107/107 | Permite medir brecha cambiaria |
| Dólar MEP (bolsa) | `dolar_bolsa_*` | 98/107 | Faltan los primeros 9 meses de 2018 (la serie no existía) |
| Inflación mensual | `inflacion_mensual_pct` | 107/107 | Para deflactar y calcular salario real |
| Índice de salarios (total registrado y privado registrado) | `indice_salarios`, `indice_salarios_2` | 104/107 | **Faltan `2026-09` a `2026-11`** (el INDEC publica con ~4 meses de rezago) |

> [!IMPORTANT]
> Los salarios faltantes no se inventan en silencio: o se usan solo con rezago ≥ 4 meses (lo realmente disponible al predecir), o se completan con una regla explícita y documentada.

---

## 3. Arquitectura Web (FastAPI + Terminal Dark OLED / Neon)
El dashboard se estructura como **dos vistas principales** dentro de la misma aplicación web (compartiendo la barra superior y el ticker de los 6 eventos), siguiendo las skills del proyecto (`.agent/skills/design-system/SKILL.md` y `.agent/skills/fastapi-best-practices/SKILL.md`).

### Vista 1: `Mercado` (Histórico 2018–2026) — COMPLETADA
Responde **qué pasó y cuál es la situación actual** en tiempo real sobre los Parquet con DuckDB:
- **Backend (`api/`):** `main.py`, `config.py`, `db.py`, `schemas.py`, `routers/analytics.py`.
  - Endpoints `def` (no bloquean el event loop), SQL parametrizado (`?`), validación Pydantic v2 y privacidad estricta (solo agregados, mínimo 5 trámites en tabla de modelos).
  - `/api/health`, `/api/overview/ticker`, `/api/filters/{evento}`, `/api/dashboard/{evento}`.
- **Frontend (`web/`):** `index.html`, `styles.css`, `app.js` (Tailwind + ECharts + Lucide SVG).
  - Ticker superior tipo CEX con los 6 eventos y variación YoY %.
  - Filtros: rango de años (`2018–2026`, `Train 18–25`, `Test 2026`), subtipo, provincia, marca, tipo de persona y toggle `Trámites` vs `Vehículos est.`.
  - 4 KPI cards, serie mensual con bandas de `2020 (Pandemia)` y `2026 (Test)`, ranking interactivo tipo *order-book* (Provincias / Marcas), demografía (rango etario, género, subtipo, origen) y tabla *Markets* Top 40 Marca + Modelo Base.
- **Ejecución local:**
  ```powershell
  python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
  ```

### Vista 2: `Predicciones 2027` (Validación 2026 + Proyección 2027) — COMPLETADA
Vista unificada dentro de la misma aplicación web (`Mercado` | `Predicciones 2027`) para comparar cara a cara **Modelo A (Puro)** y **Modelo B (Macro)**:
- **Backend (`api/routers/predictions.py`):**
  - Endpoints `def` sobre DuckDB con SQL parametrizado (`?`), Pydantic v2 y whitelists `Literal`:
  - `GET /api/predictions/segments/{evento}` (segmentos por dimensión y descripción de los 3 escenarios macro).
  - `GET /api/predictions/dashboard/{evento}` (serie unificada Real + A + B + banda 80%, totales 2027, métricas, ablación y ranking).
- **Frontend (`web/predictions.js` + `web/index.html` + `web/styles.css`):**
  - Selector de modo (`Comparar A vs B` · `Solo A (Puro)` · `Solo B (Macro)`), escenario macro 2027 (`Base` / `Optimista` / `Pesimista`), dimensión (`Global`, `Provincia`, `Marca`, `Rango Etario`), evaluación (`Test 2026` vs `Walk-Forward 24–26`) y ventana (`2023–27` vs `2018–27`).
  - 4 KPI cards (proyección 2027 A con banda 80%, proyección 2027 B con rango pesimista/optimista, precisión A vs baseline, precisión B con `Δ vs A`).
  - Gráfico ECharts `Real vs Predicho` + panel lateral de **Ablación Macro** + tabla *Markets* buscable y ordenable (clic en fila carga ese segmento/evento).
- **Desacoplamiento:** los modelos se entrenan offline (`ml/train_model_a.py` y `ml/train_model_b.py`) y guardan predicciones + métricas en `data/predictions/*.parquet`. FastAPI sirve esos Parquet en ~200 ms sin entrenar en vivo.

---

## 4. Modelos supervisados — estrategia de DOS modelos (`ml/`)
Se entrenan **dos familias de modelos por separado** para poder medir qué aporta cada fuente de información. Primero se construye y se valida el modelo "puro"; sus buenas prácticas (validación, hiperparámetros, tratamiento de 2020, manejo de series chicas) se reutilizan al agregar las variables externas.

### Modelo A — "Puro" (solo la historia de la propia serie)
- **Qué usa:** únicamente el pasado del conteo mensual: rezagos (`lag_1, 2, 3, 6, 12`), medias móviles (`ma_3, 6, 12`), mes (codificación cíclica `sin/cos`), tendencia y bandera de pandemia (`es_2020`).
- **Para qué sirve:** fija el **techo de lo predecible sin información externa**. Es el pronóstico "inercial": siempre disponible, estable y sin supuestos sobre el futuro.
- **Valor diferencial:** proyección 2027 directa, sin escenarios.

### Modelo B — "Macro" (la misma serie + variables externas)
- **Qué usa:** todo lo del Modelo A **más** variables de `data/macro/macro_mensual.parquet`:
  - Dólar: nivel, variación mensual, brecha oficial/blue y rezagos (`1, 3, 6` meses).
  - Riesgo país: nivel y variación.
  - Salario real: `indice_salarios` deflactado por inflación acumulada.
  - Inflación mensual.
- **Para qué sirve:** captura lo que mueve al mercado (poder adquisitivo, expectativas, acceso a divisas) y permite **escenarios "what-if"**.
- **Valor diferencial:** proyección 2027 bajo escenarios **base / optimista / pesimista** de dólar y salarios.

### Reglas para que la comparación A vs B sea justa
1. **Mismas series, mismo split y mismas métricas** en ambos modelos; solo cambian las variables.
2. **Split temporal estricto:** train `2018-01..2025-12`, test `2026-01..2026-11`. Además, **walk-forward** (reentrenar mes a mes) para no depender de un único período de test.
3. **Baseline obligatorio:** naive estacional (mismo mes del año anterior). Ambos modelos deben superarlo para tener sentido.
4. **El Modelo A debe ser fuerte**, no un modelo "de paja"; si no, la mejora de B no significaría nada.
5. **Ablación por grupos de variables:** A → A+dólar → A+riesgo país → A+salarios → A+todo, para saber **cuál fuente realmente aporta**.
6. **Sin fuga de información (leakage):** solo se usan valores macro que estarían disponibles al momento de predecir (los salarios con rezago ≥ 4 meses). Nada de usar el dólar del mes que se quiere predecir si no se dispondría de él.
7. **Cuidado con el sobreajuste:** solo 107 puntos por serie. Pocos features, modelos simples y regularizados.
8. **Resultado honesto:** el valor de B es `Δ error = error(A) − error(B)` por evento y segmento. Si B no mejora en 2026 (cambio de régimen en el riesgo país), también es un hallazgo y se reporta.

### Alcance, granularidad y métricas
- **Eventos:** los 6 (`inscripciones`, `transferencias`, `prendas`, `embargos`, `robos`, `bajas`). Se empieza por `inscripciones` y `transferencias`, el corazón del mercado.
- **Segmentos:** `evento` (global), `evento × provincia`, `evento × marca` (top por volumen, resto en `OTRAS`), `evento × rango_etario`.
- **Algoritmos:** `HistGradientBoostingRegressor` (scikit-learn) o `LightGBM`; opcional ETS como referencia clásica.
- **Métricas en test 2026:** `MAE`, `RMSE`, `sMAPE`, y mejora porcentual contra el baseline y de B contra A.
- **Proyección:** `2026-12` a `2027-12` (recursiva mes a mes).
- **Salidas:** `data/predictions/modelo=A|B/<evento>/...parquet` + `data/predictions/metricas.parquet`. FastAPI las sirve sin entrenar en vivo.

### Resultados obtenidos en los 6 eventos (`ml/common.py`, `ml/train_model_a.py`, `ml/train_model_b.py`)
- **Algoritmo ganador (CV pre-2026, `global`):** `ridge` en `inscripciones`, `embargos` y `bajas`; `hgb` en `transferencias` y `robos`; `lgbm` en `prendas`.
- **Validación `Test 2026` (11m recursivo, `sMAPE %` global):** `transferencias` **6.46%** (A) / 6.46% (B) · `prendas` **6.94%** (A) vs 17.01% baseline · `inscripciones` **9.20%** (A) vs 13.52% baseline · `robos` **11.81%** (B `inflacion`) / 11.85% (A) vs 24.67% baseline · `embargos` 25.48% (A) · `bajas` 27.37% (A) vs 25.65% baseline.
- **Validación `Walk-Forward 2024–2026` (35m 1-paso, `sMAPE %` global):** las variables macro **mejoran** en `inscripciones` (`B_inflacion` **13.04%** vs 14.56% A, +1.52 pp), `transferencias` (`B_todo` **8.64%** vs 9.65% A, +1.02 pp), `prendas` (`B_dolar` **15.26%** vs 16.03% A, +0.77 pp) y `robos` (`B_inflacion` **10.09%** vs 10.61% A, +0.53 pp; en provincia `B_salarios` **10.77%** vs 12.66% A, +1.89 pp). En `embargos` (`Δ = 0.00 pp`) y `bajas` (`Δ = -0.09 pp`), el Modelo A puro es más confiable.
- **Proyecciones globales 2027 (Modelo A inercial / B base):** `inscripciones` 574.401 / 558.047 · `transferencias` 1.822.009 / 1.847.563 · `prendas` 403.004 / 393.287 · `embargos` 65.133 / 64.715 · `robos` 28.571 / 27.070 · `bajas` 30.417 / 30.009.

### Enfoque por provincia y población (fase posterior)
- Incorporar **población por provincia** (INDEC) para calcular tasas per cápita (vehículos cada 1.000 habitantes, robos/embargos/inscripciones per cápita) y la elasticidad crecimiento poblacional vs parque motor.
- Otras fuentes candidatas para el Modelo B: tasas de interés y crédito prendario (BCRA), precio de combustibles, regulación de importaciones.

---

## 5. Skills y reglas del proyecto
- `.agent/skills/design-system/SKILL.md` + `.agent/rules/design-system.md` (Dark OLED / Neon CEX)
- `.agent/skills/fastapi-best-practices/SKILL.md` (FastAPI + Pydantic v2 + DuckDB)
- `.agent/skills/ui-ux-pro-max/SKILL.md`
- `.agents/skills/vercel-react-best-practices/SKILL.md`
- `.agents/skills/security-audit/SKILL.md`
- `.agents/skills/scikit-learn/SKILL.md`

---

## 6. Git y privacidad
- `.gitignore` excluye `bajas/`, `embargos/`, `inscripciones/`, `prendas/`, `robos/`, `transferencias/`, `data/`, `models/`, `*.csv`, `*.zip`, `*.parquet`.
- Versionar solo código (`etl/`, `api/`, `web/`, `ml/`), documentación y reportes agregados.
- **Privacidad:** nunca publicar ni exponer filas crudas con datos personales.

## 7. Próximos pasos
1. ~~ETL de trámites a Parquet~~ ✅ · ~~Vista `Mercado` (FastAPI + web)~~ ✅ · ~~Descarga de datos macro (107 meses)~~ ✅
2. ~~**Modelo A (puro):** `ml/train_model_a.py` (6 eventos, CV pre-2026 + Test 2026 + Walk-Forward + Proyección 2027)~~ ✅
3. ~~**Modelo B (macro + ablación):** `ml/train_model_b.py` (6 eventos, sin fuga, 3 escenarios 2027)~~ ✅
4. ~~**Comparación A vs B:** `data/predictions/metricas.parquet` (7.176 filas) + `ablacion.parquet` por evento~~ ✅
5. ~~**API:** endpoints `/api/predictions/segments/{evento}` y `/api/predictions/dashboard/{evento}` en FastAPI~~ ✅
6. ~~**Vista `Predicciones 2027`:** vista unificada A vs B, escenarios, ablación macro y tabla *Markets* de proyección 2027~~ ✅
7. (Opcional) Población INDEC por provincia, tasas BCRA, variables cruzadas entre eventos (ej. `prendas`→`embargos`, `robos`→`bajas`) y primera vertical comercial (índice de riesgo de robo para seguros).
