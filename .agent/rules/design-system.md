---
description: Regla de diseño UI/UX por defecto para el proyecto Dataset Autos (DNRPA).
---

# Regla de Diseño UI/UX

Al crear, rediseñar o modificar cualquier interfaz web, dashboard, gráfico o componente frontend en este repositorio:

1. **Usar directamente la skill `design-system`** ubicada en `.agent/skills/design-system/SKILL.md` sin pedirle al usuario que vuelva a elegir paleta, tipografía ni estilo.
2. Mantener siempre la estética **Dark Mode OLED + Neon tipo terminal CEX** (`#0B0E14` / `#121722` / `#00E5FF` / `#00E676` / `#FF3B69`), tipografía `Fira Sans` + `Fira Code` (`tabular-nums`), iconos SVG (Lucide) y solo datos agregados (nunca filas crudas).
3. Solo consultar al usuario si pide explícitamente un cambio de estilo o una pantalla con requisitos funcionales ambiguos.
