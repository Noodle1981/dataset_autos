# Plan de implementación

Documento de contexto para continuar el trabajo (en otra sesión o carpeta con Git).

## 1. Hallazgos del dataset
- Rango: 2018-01 a 2026-11 (último archivo `*-202611.csv`).
- Esquema común de 25 columnas en las 6 carpetas:
  `tramite_tipo, tramite_fecha, fecha_inscripcion_inicial, registro_seccional_codigo, registro_seccional_descripcion, registro_seccional_provincia, automotor_origen, automotor_anio_modelo, automotor_tipo_codigo, automotor_tipo_descripcion, automotor_marca_codigo, automotor_marca_descripcion, automotor_modelo_codigo, automotor_modelo_descripcion, automotor_uso_codigo, automotor_uso_descripcion, titular_tipo_persona, titular_domicilio_localidad, titular_domicilio_provincia, titular_genero, titular_anio_nacimiento, titular_pais_nacimiento, titular_porcentaje_titularidad, titular_domicilio_provincia_id, titular_pais_nacimiento_id`
- **Cada fila es un trámite, no un vehículo.** No hay patente ni ID: no se puede seguir un auto individual; se predicen conteos agregados.

### Problemas de calidad detectados (resolver en el ETL)
1. Archivos viejos con todo entre comillas; los nuevos sin comillas.
2. Columnas `titular_domicilio_provincia_indec_id` / `titular_pais_nacimiento_indec_id` pasaron a `*_id` → renombrar.
3. Valores inconsistentes entre épocas: "Argentina" vs "ARGENTINA"; códigos `"06"` vs `50`; provincias tipo "SGO.DEL ESTERO" vs "Santiago del Estero". Normalizar a mayúsculas, sin tildes, y mapear provincias a un catálogo.
4. Campos vacíos (ej. `automotor_tipo_codigo` en archivos viejos) → preferir las descripciones.
5. Nombres de archivo no uniformes en transferencias (`2018-09` vs `201801`) → derivar el período de `tramite_fecha`, no del nombre.
6. `embargos/` tiene 5 ZIP (2018–2022) que podrían duplicar los CSV → verificar antes de cargar.
7. Titularidad compartida: un auto puede aparecer en varias filas (`titular_porcentaje_titularidad`) → conservar titular principal o ponderar.
8. Género con valores "No identificado" y "No aplica" (personas jurídicas) → categoría aparte; separar personas físicas de jurídicas.
9. Posibles diferencias entre provincia del registro y del titular → usar la del titular para perfiles.
10. Verificar codificación (UTF-8 vs latin-1) y fechas fuera de rango.

## 2. Pipeline ETL (local, no Colab)
Herramientas: Python + DuckDB/Polars + Parquet (procesar por archivo, bajo consumo de RAM).
1. Leer cada CSV con todos los campos como texto.
2. Normalizar nombres de columnas, textos y valores.
3. Agregar `evento` (bajas, embargos, ...), `anio_mes`, `edad_titular` (= año del trámite − año de nacimiento), `antiguedad_auto`.
4. Validar: fechas, duplicados, conteo de filas por archivo vs. salida.
5. Guardar `data/parquet/<evento>/anio=YYYY/*.parquet`.
6. Orden de trabajo: `bajas` (el más chico, para validar el método) → `robos` → `embargos` → `prendas` → `inscripciones` → `transferencias`.

## 3. Análisis descriptivo
- Marca/modelo por género, rango etario (ej. <25, 25–34, 35–44, 45–54, 55–64, 65+) y provincia.
- **Nuevo vs usado:** inscripciones iniciales = 0 km; transferencias = usados. Antigüedad por tramos (0–3, 4–10, 10+).
- Cruce con prendas (financiación) y robos (riesgo, siempre relativo al parque).
- Evolución 2018–2026 de los perfiles.
- Filtrar personas jurídicas (concesionarias, flotas) o analizarlas por separado.

## 4. Modelos supervisados
- Alcance: **todos los eventos** (inscripciones, transferencias, embargos, robos/recuperos, prendas, bajas), no solo compras.
- Target: conteo mensual por evento × **etiquetas** (provincia, marca, modelo, tipo, género, rango etario, persona física/jurídica). La salida de cada modelo es una predicción etiquetada: `evento, etiqueta(s), mes, predicción`.
- Etiquetas = columnas categóricas normalizadas en el ETL; definir combinaciones útiles (ej. evento×provincia, evento×marca, evento×provincia×marca) y un mínimo de volumen por serie (las muy chicas se agrupan en "OTROS").
- Opciones de modelado: un modelo global por evento con las etiquetas como features categóricas (LightGBM), o un modelo por segmento para los de mayor volumen.
- Features: rezagos (1, 2, 3, 6, 12), medias móviles, mes, estacionalidad, feriados, tendencia.
- Modelos: baselines (mismo mes del año anterior, media móvil) → LightGBM/XGBoost; opcional Prophet/ETS.
- **Validación temporal:** train 2018–2025, test 2026-01 a 2026-11. Walk-forward para robustez. Métricas: MAE, RMSE, MAPE/sMAPE, comparadas con baselines.
- Cuidado con 2020 (pandemia, outlier) y diciembre 2026 (incompleto).
- Un modelo por evento, o uno global con `evento` como variable.

### Enfoque por provincia y población (a futuro)
- Eje principal: crecimiento de cada evento **por provincia** (evolución mensual/anual y tasa de crecimiento).
- Incorporar más adelante datos de **población** por provincia (INDEC: censo 2010/2022 y proyecciones) como fuente externa.
- Relacionar crecimiento poblacional con **parque motor**: parque aproximado = inscripciones + transferencias − bajas acumuladas (aprox., sin ID de vehículo).
- Indicadores: vehículos por 1.000 habitantes, inscripciones/robos/embargos per cápita, elasticidad crecimiento población vs. parque.
- La población puede entrar también como feature de los modelos (predicciones en tasa per cápita).

## 5. Entregables
- Parquets limpios, notebooks de exploración, scripts reproducibles en `etl/`.
- Reporte con métricas y gráficos agregados en `reports/`.
- Opcional: dashboard (Streamlit) con agregados por provincia/género/edad.

## 5b. Objetivo: concurso "Contar con Datos" (UdeSA)
Concurso nacional de visualización de datos del Data Science Lab de UdeSA: https://www.udesa.edu.ar/contar-con-datos
- Categorías: **Exploración Interactiva** (dashboard) e **Historia Visual** (una visualización de alto impacto).
- Datos: deben ser **públicos** y con fuente citada (DNRPA datos abiertos + INDEC población). Libertad temática.
- Criterios del jurado: rigor metodológico, impacto/relevancia social, claridad, originalidad, calidad de diseño.
- Requisitos: mayores de 18, residentes en Argentina; individual o en equipo. Convocatorias suelen abrir ~agosto y cerrar ~sept-oct: **confirmar fechas y bases de la próxima edición en el sitio**.
- No se permite reemplazar el análisis por visualizaciones generadas por IA: el análisis debe ser propio y documentado.
- Implicancia: dashboard (Streamlit) y/o historia visual con agregados por provincia, cita de fuentes y metodología reproducible en el repo. Nunca filas crudas.
- Tentativo: ETL y análisis (ene–mar), modelos y población (abr–jun), dashboard/historia (jul–ago), pulido y presentación antes del cierre.

## 6. Git / publicación
- Crear repo en la carpeta de trabajo; `.gitignore` con:
  ```
  bajas/ embargos/ inscripciones/ prendas/ robos/ transferencias/
  data/
  models/
  *.csv
  *.zip
  *.parquet
  ```
- Versionar solo código, documentación y reportes agregados.
- Privacidad: no publicar filas crudas ni muestras con género/edad/localidad combinados.

## 7. Próximos pasos
1. Pasar el `.git` de la carpeta definitiva.
2. Crear estructura (`etl/`, `data/`, etc.) y `.gitignore`.
3. Escribir y validar el ETL con `bajas`.
4. Extender a los demás eventos.
5. Análisis descriptivo → modelos.

## Preguntas abiertas
- RAM disponible en la PC (define el tamaño de los lotes en transferencias).
- Eventos y segmentos prioritarios para predecir.
- Confirmar si los ZIP de embargos duplican los CSV.
