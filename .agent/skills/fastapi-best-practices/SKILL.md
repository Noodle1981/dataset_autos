---
name: fastapi-best-practices
description: >-
  Buenas prácticas oficiales de FastAPI + Pydantic v2 + DuckDB sobre Parquet para el proyecto
  Dataset Autos (DNRPA): estructura modular, consultas parametrizadas seguras, tipado estricto,
  rendimiento sin bloquear el event loop y privacidad (solo datos agregados).
---

# FastAPI + DuckDB Best Practices — Dataset Autos (DNRPA)

Guía de arquitectura, seguridad y rendimiento para el backend en FastAPI de este repositorio.

## 1. Estructura de Carpetas Recomendada
```text
api/
  main.py            # App FastAPI, lifespan, CORS, montaje de estáticos y routers
  config.py          # Configuración con pydantic-settings (rutas, CORS, límites)
  db.py              # Conexión DuckDB de solo lectura / helpers seguros sobre Parquet
  schemas/           # Modelos Pydantic v2 de request/response
  routers/           # Endpoints agrupados por dominio (overview, eventos, rankings, health)
  services/          # Lógica de consulta agregada y cache
web/                 # Frontend estático o build de React servido por FastAPI
```

## 2. Reglas de Seguridad y Privacidad (Obligatorias)
- **Consultas SQL siempre parametrizadas:** nunca interpolar parámetros del usuario (`provincia`, `marca`, `anio`, etc.) con f-strings en DuckDB. Usar placeholders (`?` o `$param`).
- **Whitelist estricta de identificadores:** `evento`, `subtipo`, `campo de ordenamiento` y `agrupación` se validan con `Literal[...]` o `Enum` de Pydantic antes de tocar SQL.
- **Privacidad DNRPA:** jamás exponer endpoints que devuelvan filas crudas ni combinaciones de localidad + género + año de nacimiento. Todos los endpoints devuelven **agregados** (`COUNT`, `SUM`, promedios, percentiles) y se puede aplicar `HAVING COUNT(*) >= 5` en cortes muy granulares.
- **CORS restringido:** nunca usar `allow_origins=["*"]` junto con `allow_credentials=True`; declarar orígenes explícitos en `config.py`.
- **Sin detalles internos en errores:** capturar excepciones inesperadas sin filtrar rutas del disco ni trazas SQL al cliente.

## 3. Rendimiento con DuckDB + FastAPI
- **No bloquear el event loop:** los endpoints que ejecutan consultas DuckDB (I/O y CPU sincrónico) deben declararse como `def` (FastAPI los corre en su threadpool) o usar `run_in_threadpool`, nunca `async def` con llamadas bloqueantes directas.
- **Aprovechar Hive Partitioning:** leer `read_parquet('data/parquet/<evento>/**/*.parquet', hive_partitioning=true)` y filtrar por `anio` en el `WHERE` para que DuckDB saltee archivos innecesarios.
- **Conexiones seguras por hilo:** en DuckDB, crear una conexión liviana o usar `con.cursor()` por consulta (no compartir el mismo cursor concurrentemente entre requests).
- **Cache en memoria:** cachear respuestas agregadas frecuentes (ej. ticker global, lista de provincias/marcas) con `functools.lru_cache` o TTL corto.

## 4. Pydantic v2 y Contratos de API
- Definir `response_model` explícito en todos los endpoints para garantizar documentación OpenAPI (`/docs`) exacta y evitar fugas de campos.
- Usar `Query(...)` con límites explícitos (`ge=2018, le=2026`, `limit: int = Query(20, ge=1, le=100)`).
- Exponer `/api/health` verificando que existan los Parquet esperados y que DuckDB responda.

## 5. Verificación antes de entregar
- [ ] `GET /api/health` responde `200 OK`
- [ ] Todos los filtros usan `Literal`/`Enum` o parámetros SQL (`?`)
- [ ] Ningún endpoint devuelve filas crudas
- [ ] Endpoints de DuckDB definidos como `def` (no bloquean el loop)
- [ ] Documentación automática visible y válida en `/docs`
