/* DNRPA Terminal — Vista 2: Predicciones 2027 (Modelo A Puro vs Modelo B Macro) */

window.PredictionsView = (() => {
  const fmtInt = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
  const fmtDec = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const fmtDec2 = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  const state = {
    evento: 'inscripciones',
    dimension: 'global',
    etiqueta: 'TOTAL',
    escenario: 'base',
    evalMode: 'test_2026',
    desde: '2023-01',
    modelMode: 'both', // 'both' | 'A' | 'B'
    sortKey: 'proy_2027_a',
    sortDir: 'desc',
    searchQuery: '',
    lastData: null,
    bound: false,
    loadedKey: '',
    callbacks: { onSelectEvent: null, setLoading: null },
  };

  let predChart = null;

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function formatGrowthBadge(val) {
    if (val === null || val === undefined) {
      return { text: 'N/D', cls: 'badge-flat' };
    }
    const sign = val > 0 ? '+' : '';
    const text = `${sign}${fmtDec.format(val)}%`;
    if (val > 0.2) return { text, cls: 'badge-up' };
    if (val < -0.2) return { text, cls: 'badge-down' };
    return { text, cls: 'badge-flat' };
  }

  function setLoading(flag) {
    if (state.callbacks.setLoading) state.callbacks.setLoading(flag);
  }

  async function fetchJson(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async function loadSegments() {
    const sel = document.getElementById('predEtiqueta');
    if (state.dimension === 'global') {
      state.etiqueta = 'TOTAL';
      sel.classList.add('hidden');
      sel.innerHTML = '<option value="TOTAL">TOTAL</option>';
      return;
    }

    const data = await fetchJson(
      `/api/predictions/segments/${encodeURIComponent(state.evento)}?dimension=${encodeURIComponent(state.dimension)}`
    );
    const labels = data.etiquetas || [];
    if (!labels.includes(state.etiqueta)) {
      state.etiqueta = labels[0] || 'TOTAL';
    }
    sel.innerHTML = labels
      .map(
        (lb) =>
          `<option value="${esc(lb)}" ${lb === state.etiqueta ? 'selected' : ''}>${esc(lb)}</option>`
      )
      .join('');
    sel.classList.remove('hidden');
  }

  async function loadDashboard() {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        dimension: state.dimension,
        etiqueta: state.etiqueta,
        escenario: state.escenario,
        eval_mode: state.evalMode,
        desde: state.desde,
      });
      const data = await fetchJson(
        `/api/predictions/dashboard/${encodeURIComponent(state.evento)}?${params.toString()}`
      );
      state.lastData = data;
      state.etiqueta = data.etiqueta;
      state.loadedKey = `${state.evento}|${state.dimension}|${state.etiqueta}|${state.escenario}|${state.evalMode}|${state.desde}`;

      renderHeaderContext(data);
      renderKpis(data);
      renderMainChart(data);
      renderAblation(data);
      renderTable(data);
    } catch (err) {
      console.error('Error cargando predicciones:', err);
      const body = document.getElementById('predTableBody');
      if (body) {
        body.innerHTML = `<tr><td colspan="9" class="text-center text-xs text-[#FF3B69] py-8">No se pudieron cargar las predicciones para ${esc(state.evento)}.</td></tr>`;
      }
    } finally {
      setLoading(false);
    }
  }

  function renderHeaderContext(data) {
    const descEl = document.getElementById('predScenarioDesc');
    const scLabel =
      data.escenario === 'optimista'
        ? 'Optimista'
        : data.escenario === 'pesimista'
          ? 'Pesimista'
          : 'Base';
    descEl.textContent = `Escenario ${scLabel}: ${data.escenario_descripcion}`;
    descEl.title = data.escenario_descripcion;

    document.getElementById('predAlgoBadge').textContent = `algo: ${data.algoritmo}`;

    const winEl = document.getElementById('predWinnerBadge');
    const evalLbl = data.eval_mode === 'test_2026' ? 'Test 2026' : 'WF 24–26';
    if (data.ganador_eval === 'B') {
      winEl.textContent = `Menor error ${evalLbl}: Modelo B`;
      winEl.className = 'text-[11px] font-mono-num px-2 py-0.5 rounded badge-model-b';
    } else if (data.ganador_eval === 'A') {
      winEl.textContent = `Menor error ${evalLbl}: Modelo A`;
      winEl.className = 'text-[11px] font-mono-num px-2 py-0.5 rounded badge-model-a';
    } else {
      winEl.textContent = `Empate ${evalLbl}: A ≈ B`;
      winEl.className = 'text-[11px] font-mono-num px-2 py-0.5 rounded badge-warn';
    }

    document.getElementById('predEventDot').style.background = data.color;
    const segSuffix = data.dimension === 'global' ? 'Total País' : `${data.etiqueta}`;
    document.getElementById('predChartTitle').textContent =
      `${data.label} · ${segSuffix} · Proyección 2027`;

    document.getElementById('predAblationEvalLabel').textContent = evalLbl;
    const dimNames = {
      global: 'Proyección 2027 por Evento (6 carpetas)',
      provincia: `Proyección 2027 por Provincia · ${data.label}`,
      marca: `Proyección 2027 por Marca · ${data.label}`,
      rango_etario: `Proyección 2027 por Rango Etario · ${data.label}`,
    };
    document.getElementById('predTableTitle').textContent = dimNames[data.dimension] || 'Proyección 2027';
  }

  function renderKpis(data) {
    const t = data.totales_2027;
    const ma = data.metrica_a;
    const mb = data.metrica_b;

    // Card 1: Modelo A 2027
    document.getElementById('predKpiA27').textContent = fmtInt.format(t.proy_2027_a);
    const ga = formatGrowthBadge(t.crecimiento_a_pct);
    const gaEl = document.getElementById('predKpiAGrowth');
    gaEl.textContent = `${ga.text} vs 26`;
    gaEl.className = `text-xs font-mono-num px-2 py-0.5 rounded ${ga.cls}`;
    document.getElementById('predKpiABand').textContent =
      `Banda 80%: ${fmtInt.format(t.proy_2027_a_low)} – ${fmtInt.format(t.proy_2027_a_high)}`;

    // Card 2: Modelo B 2027
    const scShort = data.escenario.charAt(0).toUpperCase() + data.escenario.slice(1);
    document.getElementById('predKpiBTitle').textContent = `Proyección 2027 · B (${scShort})`;
    document.getElementById('predKpiB27').textContent = fmtInt.format(t.proy_2027_b_escenario);
    const gb = formatGrowthBadge(t.crecimiento_b_pct);
    const gbEl = document.getElementById('predKpiBGrowth');
    gbEl.textContent = `${gb.text} vs 26`;
    gbEl.className = `text-xs font-mono-num px-2 py-0.5 rounded ${gb.cls}`;
    document.getElementById('predKpiBRange').textContent =
      `Pes ${fmtInt.format(t.proy_2027_b_pesimista)} · Opt ${fmtInt.format(t.proy_2027_b_optimista)}`;

    // Card 3: Precisión Modelo A
    document.getElementById('predKpiASmape').textContent = ma ? `${fmtDec2.format(ma.smape)}%` : 'N/D';
    const baseDeltaEl = document.getElementById('predKpiABaseDelta');
    if (ma && ma.mejora_vs_baseline_pct !== null) {
      const m = ma.mejora_vs_baseline_pct;
      const sign = m > 0 ? '+' : '';
      baseDeltaEl.textContent = `${sign}${fmtDec.format(m)}% vs base`;
      baseDeltaEl.className = `text-xs font-mono-num px-2 py-0.5 rounded ${m > 0.2 ? 'badge-up' : m < -0.2 ? 'badge-down' : 'badge-flat'}`;
    } else {
      baseDeltaEl.textContent = 'vs base: N/D';
      baseDeltaEl.className = 'text-xs font-mono-num px-2 py-0.5 rounded badge-flat';
    }
    const baseSm = data.metrica_baseline ? `${fmtDec2.format(data.metrica_baseline.smape)}%` : 'N/D';
    document.getElementById('predKpiAMae').textContent =
      ma ? `sMAPE · MAE ${fmtInt.format(ma.mae)} · Base ${baseSm}` : 'Sin métrica';

    // Card 4: Precisión Modelo B
    document.getElementById('predKpiBSmape').textContent = mb ? `${fmtDec2.format(mb.smape)}%` : 'N/D';
    const deltaAEl = document.getElementById('predKpiBDeltaA');
    if (mb && mb.delta_a_menos_b_smape !== null) {
      const d = mb.delta_a_menos_b_smape;
      const sign = d > 0 ? '+' : '';
      deltaAEl.textContent = `${sign}${fmtDec2.format(d)} pp`;
      deltaAEl.title = 'Positivo: Modelo B tiene menor error que Modelo A';
      deltaAEl.className = `text-xs font-mono-num px-2 py-0.5 rounded ${d > 0.05 ? 'badge-up' : d < -0.05 ? 'badge-down' : 'badge-warn'}`;
    } else {
      deltaAEl.textContent = 'Δ A−B: N/D';
      deltaAEl.className = 'text-xs font-mono-num px-2 py-0.5 rounded badge-flat';
    }
    document.getElementById('predKpiBVar').textContent =
      mb ? `Variante sel. (CV): ${data.b_variante_seleccionada}` : 'Sin métrica';
  }

  function renderMainChart(data) {
    const container = document.getElementById('predMainChart');
    if (!container || container.offsetParent === null) return;
    if (!predChart) {
      predChart = echarts.init(container);
    }

    const dates = data.serie.map((p) => p.anio_mes);
    const yReal = data.serie.map((p) => p.y_real);
    const yA = data.serie.map((p) => p.y_a);
    const yB = data.serie.map((p) => p.y_b);

    // Banda 80% de incertidumbre (solo cuando se muestra A)
    const showA = state.modelMode === 'both' || state.modelMode === 'A';
    const showB = state.modelMode === 'both' || state.modelMode === 'B';

    const bandLow = data.serie.map((p) =>
      p.anio_mes >= '2026-12' && p.y_a_low !== null ? p.y_a_low : null
    );
    const bandSpread = data.serie.map((p) =>
      p.anio_mes >= '2026-12' && p.y_a_low !== null && p.y_a_high !== null
        ? Math.max(0, p.y_a_high - p.y_a_low)
        : null
    );

    const markAreas = [];
    const evalMonths = dates.filter((d) =>
      data.eval_mode === 'test_2026' ? d >= '2026-01' && d <= '2026-11' : d >= '2024-01' && d <= '2026-11'
    );
    if (evalMonths.length >= 2) {
      markAreas.push([
        {
          xAxis: evalMonths[0],
          itemStyle: { color: 'rgba(148, 163, 184, 0.06)' },
          label: {
            show: true,
            position: 'insideTop',
            color: '#64748B',
            fontSize: 10,
            fontFamily: 'Fira Code, monospace',
          },
          name: data.eval_mode === 'test_2026' ? 'Test 2026' : 'WF 24–26',
        },
        { xAxis: evalMonths[evalMonths.length - 1] },
      ]);
    }
    if (dates.includes('2026-12') && dates.includes('2027-12')) {
      markAreas.push([
        {
          xAxis: '2026-12',
          itemStyle: { color: 'rgba(0, 229, 255, 0.07)' },
          label: {
            show: true,
            position: 'insideTop',
            color: '#00E5FF',
            fontSize: 10,
            fontFamily: 'Fira Code, monospace',
          },
          name: 'Proy. 2027',
        },
        { xAxis: '2027-12' },
      ]);
    }

    const series = [];

    if (showA) {
      series.push(
        {
          name: '_band_low',
          type: 'line',
          stack: 'band80',
          data: bandLow,
          lineStyle: { opacity: 0 },
          symbol: 'none',
          silent: true,
          tooltip: { show: false },
        },
        {
          name: 'Banda 80% (A)',
          type: 'line',
          stack: 'band80',
          data: bandSpread,
          lineStyle: { opacity: 0 },
          areaStyle: { color: 'rgba(0, 229, 255, 0.14)' },
          symbol: 'none',
          silent: true,
          tooltip: { show: false },
        }
      );
    }

    series.push({
      name: 'Real DNRPA',
      type: 'line',
      data: yReal,
      smooth: 0.18,
      showSymbol: false,
      lineStyle: { color: '#F1F5F9', width: 2.2 },
      itemStyle: { color: '#F1F5F9' },
      markArea: markAreas.length ? { silent: true, data: markAreas } : undefined,
      markLine: dates.includes('2026-11')
        ? {
            silent: true,
            symbol: 'none',
            lineStyle: { color: '#475569', type: 'dashed', width: 1 },
            label: {
              formatter: 'Último real',
              color: '#94A3B8',
              fontSize: 10,
              fontFamily: 'Fira Code, monospace',
              position: 'insideEndTop',
            },
            data: [{ xAxis: '2026-11' }],
          }
        : undefined,
    });

    if (showA) {
      series.push({
        name: 'Modelo A (Puro)',
        type: 'line',
        data: yA,
        smooth: 0.18,
        showSymbol: false,
        lineStyle: { color: '#00E5FF', width: 2.2, type: 'dashed' },
        itemStyle: { color: '#00E5FF' },
      });
    }

    if (showB) {
      const scCap = data.escenario.charAt(0).toUpperCase() + data.escenario.slice(1);
      series.push({
        name: `Modelo B (${scCap})`,
        type: 'line',
        data: yB,
        smooth: 0.18,
        showSymbol: false,
        lineStyle: { color: '#A855F7', width: 2.2, type: 'dashed' },
        itemStyle: { color: '#A855F7' },
      });
    }

    predChart.setOption(
      {
        backgroundColor: 'transparent',
        animationDuration: 320,
        tooltip: {
          trigger: 'axis',
          backgroundColor: '#121722',
          borderColor: '#334155',
          textStyle: { color: '#F1F5F9', fontFamily: 'Fira Code, monospace', fontSize: 12 },
          formatter: (params) => {
            if (!params || !params.length) return '';
            const idx = params[0].dataIndex;
            const pt = data.serie[idx];
            const lines = [`<div style="color:#94A3B8;margin-bottom:4px;">${esc(pt.anio_mes)}</div>`];
            params.forEach((p) => {
              if (!p.seriesName || p.seriesName.startsWith('_') || p.seriesName === 'Banda 80% (A)') return;
              if (p.value === null || p.value === undefined) return;
              lines.push(
                `<div style="display:flex;justify-content:space-between;gap:16px;">
                  <span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${p.color};margin-right:6px;"></span>${esc(p.seriesName)}</span>
                  <strong>${fmtInt.format(p.value)}</strong>
                </div>`
              );
            });
            if (showA && pt.y_a_low !== null && pt.y_a_high !== null && pt.anio_mes >= '2026-12') {
              lines.push(
                `<div style="color:#64748B;font-size:11px;margin-top:4px;border-top:1px solid #1F2937;padding-top:3px;">Banda 80% (A): ${fmtInt.format(pt.y_a_low)} – ${fmtInt.format(pt.y_a_high)}</div>`
              );
            }
            return lines.join('');
          },
        },
        grid: { left: 58, right: 18, top: 26, bottom: 52 },
        xAxis: {
          type: 'category',
          data: dates,
          boundaryGap: false,
          axisLine: { lineStyle: { color: '#1F2937' } },
          axisLabel: { color: '#94A3B8', fontFamily: 'Fira Code, monospace', fontSize: 11 },
        },
        yAxis: {
          type: 'value',
          scale: true,
          splitLine: { lineStyle: { color: '#1F2937', type: 'dashed' } },
          axisLabel: {
            color: '#94A3B8',
            fontFamily: 'Fira Code, monospace',
            fontSize: 11,
            formatter: (v) => (v >= 1000 ? `${(v / 1000).toFixed(0)}k` : v),
          },
        },
        dataZoom: [
          { type: 'inside' },
          {
            type: 'slider',
            height: 18,
            bottom: 6,
            borderColor: '#1F2937',
            backgroundColor: '#0B0E14',
            fillerColor: 'rgba(168, 85, 247, 0.14)',
            handleStyle: { color: '#A855F7', borderColor: '#A855F7' },
            textStyle: { color: '#94A3B8', fontFamily: 'Fira Code, monospace', fontSize: 10 },
          },
        ],
        series,
      },
      true
    );
  }

  function renderAblation(data) {
    const el = document.getElementById('predAblationList');
    const items = data.ablacion || [];
    if (!items.length) {
      el.innerHTML = `<div class="text-xs text-[#64748B] py-6 text-center">Sin datos de ablación.</div>`;
      return;
    }

    const maxSmape = Math.max(...items.map((i) => i.smape), 1);

    el.innerHTML = items
      .map((item, idx) => {
        const pct = Math.max(8, (item.smape / maxSmape) * 100);
        let barColor = '#A855F7';
        let tagHtml = '';
        if (item.is_pure) {
          barColor = '#00E5FF';
          tagHtml = `<span class="text-[10px] font-mono-num px-1.5 py-0.2 rounded badge-model-a">REF A</span>`;
        } else if (item.is_baseline) {
          barColor = '#64748B';
          tagHtml = `<span class="text-[10px] font-mono-num px-1.5 py-0.2 rounded badge-flat">BASE</span>`;
        } else if (item.is_selected) {
          barColor = '#00E676';
          tagHtml = `<span class="text-[10px] font-mono-num px-1.5 py-0.2 rounded badge-model-b">SEL B</span>`;
        }

        let deltaHtml = '';
        if (!item.is_pure && !item.is_baseline && item.delta_vs_a !== null) {
          const d = item.delta_vs_a;
          const sign = d > 0 ? '+' : '';
          const cls = d > 0.05 ? 'text-[#00E676]' : d < -0.05 ? 'text-[#FF3B69]' : 'text-[#94A3B8]';
          deltaHtml = `<span class="text-[10px] font-mono-num ${cls}" title="A − variante (positivo = mejora)">${sign}${fmtDec2.format(d)}</span>`;
        }

        return `
          <div class="rounded-lg bg-[#0B0E14] border ${idx === 0 ? 'border-[#00E67655]' : 'border-[#1F2937]'} px-3 py-2">
            <div class="flex items-center justify-between gap-2 mb-1.5">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-[10px] font-mono-num text-[#64748B] w-3">${idx + 1}</span>
                <span class="text-xs font-medium text-[#F1F5F9] truncate">${esc(item.label)}</span>
                ${tagHtml}
              </div>
              <div class="flex items-center gap-2 shrink-0 font-mono-num">
                ${deltaHtml}
                <span class="text-xs font-semibold text-[#F1F5F9]">${fmtDec2.format(item.smape)}%</span>
              </div>
            </div>
            <div class="h-1.5 rounded-full bg-[#121722] overflow-hidden">
              <div class="h-full rounded-full transition-all duration-300" style="width:${pct.toFixed(1)}%; background:${barColor}"></div>
            </div>
          </div>
        `;
      })
      .join('');
  }

  function renderTable(data) {
    const tbody = document.getElementById('predTableBody');
    const rows = data?.ranking_segmentos || [];
    const q = state.searchQuery.trim().toUpperCase();
    const filtered = q
      ? rows.filter((r) => r.label.toUpperCase().includes(q) || r.clave.toUpperCase().includes(q))
      : [...rows];

    const { sortKey, sortDir } = state;
    const dir = sortDir === 'asc' ? 1 : -1;
    filtered.sort((a, b) => {
      const va = a[sortKey];
      const vb = b[sortKey];
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      if (typeof va === 'string') return va.localeCompare(vb) * dir;
      return (va - vb) * dir;
    });

    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="9" class="text-center text-xs text-[#64748B] py-8">Sin filas para mostrar.</td></tr>`;
      return;
    }

    tbody.innerHTML = filtered
      .map((r, i) => {
        const isCurrent =
          (data.dimension === 'global' && r.clave === state.evento) ||
          (data.dimension !== 'global' && r.clave === state.etiqueta);
        const gr = formatGrowthBadge(r.crecimiento_a_pct);
        const winCls =
          r.ganador === 'B' ? 'badge-model-b' : r.ganador === 'A' ? 'badge-model-a' : 'badge-warn';
        const winText = r.ganador === 'EMPATE' ? 'A≈B' : r.ganador;

        return `
          <tr class="cursor-pointer ${isCurrent ? 'bg-[#182030]' : ''}" data-pred-row="${esc(r.clave)}">
            <td class="font-mono-num text-xs text-[#64748B]">${i + 1}</td>
            <td class="font-medium text-[#F1F5F9]">${esc(r.label)}</td>
            <td class="text-right font-mono-num text-[#94A3B8]">${fmtInt.format(r.real_2026_11m)}</td>
            <td class="text-right font-mono-num font-semibold text-[#00E5FF]">${fmtInt.format(r.proy_2027_a)}</td>
            <td class="text-right font-mono-num font-semibold text-[#C084FC]">${fmtInt.format(r.proy_2027_b)}</td>
            <td class="text-right"><span class="inline-block text-[11px] font-mono-num px-2 py-0.5 rounded ${gr.cls}">${gr.text}</span></td>
            <td class="text-right font-mono-num text-[#F1F5F9]">${r.smape_a !== null ? `${fmtDec2.format(r.smape_a)}%` : 'N/D'}</td>
            <td class="text-right font-mono-num text-[#F1F5F9]">${r.smape_b !== null ? `${fmtDec2.format(r.smape_b)}%` : 'N/D'}</td>
            <td class="text-center"><span class="inline-block text-[10px] font-mono-num px-2 py-0.5 rounded ${winCls}">${winText}</span></td>
          </tr>
        `;
      })
      .join('');

    tbody.querySelectorAll('[data-pred-row]').forEach((tr) => {
      tr.addEventListener('click', () => {
        const key = tr.getAttribute('data-pred-row');
        if (!key) return;
        if (state.dimension === 'global') {
          if (state.callbacks.onSelectEvent && key !== state.evento) {
            state.callbacks.onSelectEvent(key);
          }
        } else {
          state.etiqueta = key;
          document.getElementById('predEtiqueta').value = key;
          loadDashboard();
        }
      });
    });
  }

  function bindEventsOnce() {
    if (state.bound) return;
    state.bound = true;

    document.querySelectorAll('[data-pred-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('[data-pred-mode]').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        state.modelMode = btn.getAttribute('data-pred-mode');
        if (state.lastData) renderMainChart(state.lastData);
      });
    });

    document.querySelectorAll('[data-pred-escenario]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('[data-pred-escenario]').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        state.escenario = btn.getAttribute('data-pred-escenario');
        loadDashboard();
      });
    });

    document.querySelectorAll('[data-pred-eval]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('[data-pred-eval]').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        state.evalMode = btn.getAttribute('data-pred-eval');
        loadDashboard();
      });
    });

    document.querySelectorAll('[data-pred-desde]').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('[data-pred-desde]').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        state.desde = btn.getAttribute('data-pred-desde');
        loadDashboard();
      });
    });

    document.getElementById('predDimension').addEventListener('change', async (e) => {
      state.dimension = e.target.value;
      await loadSegments();
      await loadDashboard();
    });

    document.getElementById('predEtiqueta').addEventListener('change', (e) => {
      state.etiqueta = e.target.value;
      loadDashboard();
    });

    document.getElementById('predTableSearch').addEventListener('input', (e) => {
      state.searchQuery = e.target.value;
      if (state.lastData) renderTable(state.lastData);
    });

    document.querySelectorAll('#predMarketsTable th.sortable').forEach((th) => {
      th.addEventListener('click', () => {
        const key = th.getAttribute('data-pred-sort');
        if (state.sortKey === key) {
          state.sortDir = state.sortDir === 'desc' ? 'asc' : 'desc';
        } else {
          state.sortKey = key;
          state.sortDir = key === 'label' || key === 'smape_a' || key === 'smape_b' ? 'asc' : 'desc';
        }
        if (state.lastData) renderTable(state.lastData);
      });
    });
  }

  return {
    init(callbacks) {
      state.callbacks = { ...state.callbacks, ...callbacks };
      bindEventsOnce();
    },
    async onActivate(evento) {
      bindEventsOnce();
      const changedEvent = state.evento !== evento;
      state.evento = evento;
      await loadSegments();
      const expectedKey = `${state.evento}|${state.dimension}|${state.etiqueta}|${state.escenario}|${state.evalMode}|${state.desde}`;
      if (changedEvent || !state.lastData || state.loadedKey !== expectedKey) {
        await loadDashboard();
      } else {
        requestAnimationFrame(() => {
          if (predChart) predChart.resize();
          if (state.lastData) renderMainChart(state.lastData);
        });
      }
    },
    async onEventChange(evento) {
      state.evento = evento;
      await loadSegments();
      await loadDashboard();
    },
    resize() {
      if (predChart) predChart.resize();
    },
  };
})();
