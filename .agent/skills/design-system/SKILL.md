---
name: design-system
description: >-
  Sistema de diseño oficial del proyecto Dataset Autos (DNRPA): estética Dark OLED / Neon
  inspirada en terminales CEX de trading (uupm.cc/demo/cex-trading#markets), pensada para
  dashboards analíticos servidos con FastAPI. Usar automáticamente al crear o modificar
  cualquier vista, componente o gráfico web del proyecto.
---

# Design System — Dataset Autos (DNRPA) · Dark Trading Terminal

Sistema de diseño fijo del proyecto para evitar decisiones repetitivas al construir vistas web y dashboards sobre FastAPI.

## 1. Estética y Referencia
- **Estilo:** Dark Mode OLED + Neon accents tipo terminal CEX / analytics de alta densidad (`uupm.cc/demo/cex-trading#markets`).
- **Principio:** Alta densidad informativa sin ruido visual, números alineados en monoespaciado (`tabular-nums`), bordes finos de 1px y brillos neon sutiles solo en foco, activos y series principales.
- **Privacidad obligatoria:** Nunca mostrar filas crudas con datos personales; solo métricas agregadas, series temporales y rankings.

## 2. Paleta de Colores (CSS Variables)

```css
:root {
  /* Fondos y superficies */
  --bg-canvas: #0B0E14;       /* Fondo principal OLED */
  --bg-surface: #121722;      /* Cards, paneles, tablas */
  --bg-elevated: #182030;     /* Hover, inputs, headers de tabla */
  --border-subtle: #1F2937;   /* Bordes de 1px */
  --border-active: #00E5FF55; /* Borde activo / foco */

  /* Texto */
  --text-primary: #F1F5F9;    /* Títulos y KPIs */
  --text-secondary: #94A3B8;  /* Labels y ejes */
  --text-muted: #64748B;      /* Metadatos */

  /* Acentos Neon / Semánticos */
  --accent-cyan: #00E5FF;     /* Primario / evento activo / CTA */
  --accent-emerald: #00E676;  /* Variación positiva / inscripciones */
  --accent-rose: #FF3B69;     /* Variación negativa / robos / bajas */
  --accent-amber: #FFB020;    /* Alertas / embargos / prendas */
  --accent-violet: #A855F7;   /* Transferencias / series secundarias */
}
```

### Mapa de color por evento DNRPA
| Evento | Color principal |
|---|---|
| `inscripciones` (0 km) | `#00E676` (Emerald) |
| `transferencias` (usados) | `#00E5FF` (Cyan) |
| `prendas` | `#A855F7` (Violet) |
| `embargos` | `#FFB020` (Amber) |
| `robos` | `#FF3B69` (Rose) |
| `bajas` | `#94A3B8` (Slate) |

## 3. Tipografía
- **UI y títulos:** `Fira Sans` (400, 500, 600, 700).
- **Números, KPIs, tablas, ejes y tickers:** `Fira Code` (400, 500, 600) con `font-variant-numeric: tabular-nums`.
- **Importación Google Fonts:**
  ```html
  <link href="https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500;600&family=Fira+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
  ```

## 4. Estructura de Layout (Tipo CEX Markets)
1. **Top Bar + Ticker Strip (sticky):**
   - Logo/título a la izquierda, pills de los 6 eventos en el centro y estado del dataset (`23,5M trámites · 2018–2026`) a la derecha.
   - Tira compacta tipo ticker con el volumen y variación interanual (YoY %) de cada evento.
2. **Barra de Filtros Compacta:**
   - Selector de evento, subtipo, rango de años (`2018–2025` / `2026 test` / `Todos`), provincia, marca, tipo de persona (`FISICA`/`JURIDICA`) y toggle de métrica (`Trámites` vs `Vehículos est.`).
3. **KPI Strip (4 cards en grid responsive):**
   - Valor grande en `Fira Code`, badge verde/rojo de variación YoY %, subtítulo comparativo y mini sparkline opcional.
4. **Grilla Principal de Visualización (12 columnas):**
   - **8 cols:** Serie temporal mensual (área/línea con gradiente neon, tooltip oscuro y marcador visual para 2020 pandemia y 2026 test).
   - **4 cols:** Ranking lateral (Top provincias o Top marcas/modelos con barras horizontales proporcionales tipo order-book).
5. **Sección Inferior (Market Table + Demografía):**
   - Tabla interactiva estilo *Markets* (buscable, ordenable, header fijo, filas compactas de 40px, números alineados a la derecha).
   - Gráficos secundarios de perfil: género, rango etario y antigüedad del vehículo.

## 5. Stack Técnico por Defecto (FastAPI)
- **Backend:** FastAPI + DuckDB consultando directamente `data/parquet/<evento>/**/*.parquet`.
- **Frontend:** HTML + Tailwind CSS (CDN) + Apache ECharts o Chart.js (tema oscuro nativo) + iconos SVG de **Lucide** (nunca emojis como iconos).
- **Interactividad:** `fetch()` a `/api/...` con estados de carga *skeleton* oscuros y transiciones suaves (`150–250ms`).

## 6. Reglas Estrictas (Checklist)
- Nunca usar modo claro por defecto ni fondos blancos en gráficos.
- Nunca usar emojis como iconos de interfaz (usar SVG Lucide).
- Todos los elementos clicables con `cursor-pointer` y estado `:hover` / `:focus-visible` claro.
- Todos los números en tablas y KPIs formateados en español (`1.234.567`) y con `tabular-nums`.
- Responsive en desktop (`1440px`, `1024px`) y mobile (`768px`, `375px`).
