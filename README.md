# Dataset Autos (DNRPA) – Análisis y modelos de ML

Proyecto de análisis y predicción sobre trámites del Registro Automotor argentino (DNRPA), 2018-01 a 2026-11.

## Objetivos
1. **Descriptivo (todos los eventos):** perfil de cada evento, no solo quién compra: inscripciones (0 km), transferencias (usados), embargos, robos/recuperos, prendas y bajas, cruzados por género, rango etario, provincia, marca/modelo, tipo y antigüedad.
2. **Predictivo:** modelos supervisados de series temporales para **cada evento** (inscripciones, transferencias, embargos, robos, prendas, bajas). Cada predicción se hace **por etiqueta/segmento** (provincia, marca, modelo, tipo de vehículo, género, rango etario, persona física/jurídica) y se devuelve con su etiqueta, p. ej. "robos · Córdoba · Fiat · 2027-01".
   - Entrenamiento: 2018–2025 · Test: 2026-01 a 2026-11 (diciembre 2026 incompleto/ausente).
3. **Portfolio / valor comercial:** informes y dashboard con agregados (nunca filas crudas).

## Datos (fuente: DNRPA, datos abiertos)
| Carpeta | Evento | Archivos | Tamaño aprox. |
|---|---|---|---|
| `bajas/` | Bajas de automotores | 95 CSV | 79 MB |
| `embargos/` | Medidas judiciales / embargos y levantamientos | 107 CSV + 5 ZIP (2018–2022) | 141 MB |
| `inscripciones/` | Inscripciones iniciales (0 km) | 107 CSV | 1,1 GB |
| `prendas/` | Prendas | 107 CSV | 667 MB |
| `robos/` | Denuncias de robo y recuperos | 95 CSV | 79 MB |
| `transferencias/` | Transferencias (usados) | 107 CSV | 3,7 GB |

Total ≈ 5,8 GB, archivos mensuales organizados en subcarpetas por año.
Las seis tablas comparten esquema (25 columnas): trámite (`tramite_tipo`, `tramite_fecha`), registro seccional, automotor (marca, modelo, año, tipo, uso, origen) y titular (persona física/jurídica, género, año de nacimiento, provincia, % titularidad).

## Estructura propuesta
```
dataset_autos/
  bajas/ embargos/ inscripciones/ prendas/ robos/ transferencias/   # CSV crudos (NO versionar)
  etl/            # scripts de limpieza y conversión a parquet
  data/parquet/   # salida del ETL (NO versionar)
  notebooks/      # exploración
  models/         # modelos entrenados (NO versionar)
  reports/        # métricas y gráficos agregados
  README.md
  implementacion.md
```

## Importante
- **No subir datos a Git.** Usar `.gitignore` para excluir carpetas de datos, `*.csv`, `*.zip`, `*.parquet` y `models/`.
- **Privacidad:** los datos incluyen género, año de nacimiento y localidad del titular. Publicar solo agregados.
- Ver el plan detallado en [implementacion.md](implementacion.md).
