/* DNRPA Terminal — Frontend Controller (ECharts + FastAPI) */

const fmtInt = new Intl.NumberFormat('es-AR', { maximumFractionDigits: 0 });
const fmtDec = new Intl.NumberFormat('es-AR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

const state = {
  activeView: 'mercado',
  evento: 'transferencias',
  anioDesde: 2018,
  anioHasta: 2026,
  subtipo: '',
  provincia: '',
  marca: '',
  tipoPersona: 'TODAS',
  metrica: 'tramites',
  rankingTab: 'provincias',
  sortKey: 'valor',
  sortDir: 'desc',
  searchQuery: '',
  lastData: null,
  tickerItems: [],
};

const charts = {
  series: null,
  age: null,
  gender: null,
};

function escHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function setLoading(isLoading) {
  const el = document.getElementById('loadingIndicator');
  if (el) el.classList.toggle('hidden', !isLoading);
}

function formatYoyBadge(val) {
  if (val === null || val === undefined) {
    return { text: 'N/D', cls: 'badge-flat' };
  }
  const sign = val > 0 ? '+' : '';
  const text = `${sign}${fmtDec.format(val)}%`;
  if (val > 0.05) return { text, cls: 'badge-up' };
  if (val < -0.05) return { text, cls: 'badge-down' };
  return { text, cls: 'badge-flat' };
}

async function fetchJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/* ---------- Ticker Strip ---------- */
async function loadTicker() {
  const data = await fetchJson(`/api/overview/ticker?metrica=${encodeURIComponent(state.metrica)}`);
  state.tickerItems = data.items;
  const suffix = state.metrica === 'tramites' ? 'trámites' : 'vehículos est.';
  document.getElementById('globalTotalLabel').textContent = `${fmtInt.format(data.total_global)} ${suffix}`;
  renderTicker();
}

function renderTicker() {
  const strip = document.getElementById('tickerStrip');
  strip.innerHTML = state.tickerItems
    .map((item) => {
      const isActive = item.evento === state.evento;
      const yoy = formatYoyBadge(item.yoy_2025_pct);
      return `
        <button type="button"
                data-evento="${escHtml(item.evento)}"
                class="ticker-pill text-left px-3 py-2 flex flex-col gap-1 ${isActive ? 'active' : ''}"
                style="${isActive ? `--event-accent:${item.color}` : ''}">
          <div class="flex items-center justify-between gap-2 w-full">
            <span class="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-[#94A3B8]">
              <span class="w-2 h-2 rounded-full shrink-0" style="background:${item.color}"></span>
              ${escHtml(item.short)}
            </span>
            <span class="text-[10px] font-mono-num px-1.5 py-0.5 rounded ${yoy.cls}">${yoy.text}</span>
          </div>
          <div class="text-sm font-semibold font-mono-num text-[#F1F5F9]">${fmtInt.format(item.total)}</div>
        </button>
      `;
    })
    .join('');

  strip.querySelectorAll('[data-evento]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const next = btn.getAttribute('data-evento');
      if (next && next !== state.evento) {
        switchEvent(next);
      }
    });
  });
}

/* ---------- Filters ---------- */
async function loadEventFilters(evento) {
  const f = await fetchJson(`/api/filters/${encodeURIComponent(evento)}`);
  populateSelect('filterSubtipo', f.subtipos, 'Todos los subtipos', state.subtipo);
  populateSelect('filterProvincia', f.provincias, 'Todas las provincias', state.provincia);
  populateSelect('filterMarca', f.marcas, 'Todas las marcas', state.marca);
}

function populateSelect(id, options, placeholder, selectedValue) {
  const sel = document.getElementById(id);
  const exists = options.includes(selectedValue);
  sel.innerHTML =
    `<option value="">${escHtml(placeholder)}</option>` +
    options
      .map((opt) => `<option value="${escHtml(opt)}" ${exists && opt === selectedValue ? 'selected' : ''}>${escHtml(opt)}</option>`)
      .join('');
  if (!exists) sel.value = '';
}

function renderActiveFiltersBar() {
  const bar = document.getElementById('activeFiltersBar');
  const chips = [];
  if (state.subtipo) chips.push({ key: 'subtipo', label: `Subtipo: ${state.subtipo}` });
  if (state.provincia) chips.push({ key: 'provincia', label: `Provincia: ${state.provincia}` });
  if (state.marca) chips.push({ key: 'marca', label: `Marca: ${state.marca}` });
  if (state.tipoPersona !== 'TODAS') chips.push({ key: 'tipoPersona', label: `Persona: ${state.tipoPersona}` });

  if (!chips.length) {
    bar.classList.add('hidden');
    bar.innerHTML = '';
    return;
  }

  bar.classList.remove('hidden');
  bar.innerHTML =
    `<span class="text-[#64748B]">Filtros activos:</span>` +
    chips
      .map(
        (c) => `
        <button type="button" data-clear="${c.key}"
                class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[#121722] border border-[#00E5FF44] text-[#00E5FF] hover:bg-[#182030] cursor-pointer font-mono-num text-[11px]">
          <span>${escHtml(c.label)}</span>
          <span>&times;</span>
        </button>`
      )
      .join('');

  bar.querySelectorAll('[data-clear]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const k = btn.getAttribute('data-clear');
      if (k === 'tipoPersona') {
        state.tipoPersona = 'TODAS';
        document.getElementById('filterPersona').value = 'TODAS';
      } else {
        state[k] = '';
        const mapId = { subtipo: 'filterSubtipo', provincia: 'filterProvincia', marca: 'filterMarca' };
        document.getElementById(mapId[k]).value = '';
      }
      loadDashboard();
    });
  });
}

/* ---------- Dashboard Data ---------- */
async function loadDashboard() {
  setLoading(true);
  renderActiveFiltersBar();
  try {
    const params = new URLSearchParams({
      anio_desde: String(state.anioDesde),
      anio_hasta: String(state.anioHasta),
      tipo_persona: state.tipoPersona,
      metrica: state.metrica,
    });
    if (state.subtipo) params.set('subtipo', state.subtipo);
    if (state.provincia) params.set('provincia', state.provincia);
    if (state.marca) params.set('marca', state.marca);

    const data = await fetchJson(`/api/dashboard/${encodeURIComponent(state.evento)}?${params.toString()}`);
    state.lastData = data;
    document.documentElement.style.setProperty('--event-accent', data.color);

    renderKpis(data);
    renderMainSeries(data);
    renderOrderBook(data);
    renderDemografia(data);
    renderMarketTable();
  } catch (err) {
    console.error('Error cargando dashboard:', err);
  } finally {
    setLoading(false);
  }
}

function renderKpis(data) {
  const { kpis, label, color, metrica } = data;
  document.getElementById('kpiTotalTitle').textContent =
    metrica === 'tramites' ? 'Trámites del Período' : 'Vehículos Estimados';
  document.getElementById('kpiTotal').textContent = fmtInt.format(kpis.total);

  const yoy = formatYoyBadge(kpis.yoy_ultimo_anio_pct);
  const badge = document.getElementById('kpiYoyBadge');
  badge.textContent = yoy.text;
  badge.className = `text-xs font-mono-num px-2 py-0.5 rounded ${yoy.cls}`;
  document.getElementById('kpiYoyLabel').textContent = `YoY ${kpis.yoy_etiqueta}`;

  document.getElementById('kpiPromedio').textContent = fmtInt.format(kpis.promedio_mensual);
  document.getElementById('kpiMeses').textContent = `${kpis.meses_activos} meses`;

  document.getElementById('kpiAntiguedad').textContent =
    kpis.antiguedad_promedio !== null ? fmtDec.format(kpis.antiguedad_promedio) : 'N/D';

  document.getElementById('kpiEdad').textContent =
    kpis.edad_promedio !== null ? `${fmtDec.format(kpis.edad_promedio)} a.` : 'N/D';
  document.getElementById('kpiFisicaPct').textContent = `${fmtDec.format(kpis.pct_persona_fisica)}% Física`;
  document.getElementById('kpiCompartida').textContent =
    `Cotitularidad (% != 100): ${fmtDec.format(kpis.pct_titularidad_compartida)}%`;

  document.getElementById('eventDot').style.background = color;
  document.getElementById('chartTitle').querySelector('span:last-child').textContent =
    `${label} · Serie Mensual`;
}

function renderMainSeries(data) {
  if (!charts.series) {
    charts.series = echarts.init(document.getElementById('mainSeriesChart'));
  }

  const dates = data.serie_mensual.map((p) => p.anio_mes);
  const values = data.serie_mensual.map((p) => p.valor);
  const color = data.color;

  const markAreas = [];
  if (dates.includes('2020-01') && dates.includes('2020-12')) {
    markAreas.push([
      { xAxis: '2020-01', itemStyle: { color: 'rgba(255, 176, 32, 0.08)' } },
      { xAxis: '2020-12' },
    ]);
  }
  const has2026 = dates.filter((d) => d.startsWith('2026-'));
  if (has2026.length >= 2) {
    markAreas.push([
      { xAxis: has2026[0], itemStyle: { color: 'rgba(0, 229, 255, 0.08)' } },
      { xAxis: has2026[has2026.length - 1] },
    ]);
  }

  charts.series.setOption({
    backgroundColor: 'transparent',
    animationDuration: 350,
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#121722',
      borderColor: '#334155',
      textStyle: { color: '#F1F5F9', fontFamily: 'Fira Code, monospace', fontSize: 12 },
      valueFormatter: (v) => fmtInt.format(v),
    },
    grid: { left: 56, right: 18, top: 18, bottom: 52 },
    xAxis: {
      type: 'category',
      data: dates,
      boundaryGap: false,
      axisLine: { lineStyle: { color: '#1F2937' } },
      axisLabel: { color: '#94A3B8', fontFamily: 'Fira Code, monospace', fontSize: 11 },
    },
    yAxis: {
      type: 'value',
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
        fillerColor: 'rgba(0, 229, 255, 0.14)',
        handleStyle: { color: color, borderColor: color },
        textStyle: { color: '#94A3B8', fontFamily: 'Fira Code, monospace', fontSize: 10 },
      },
    ],
    series: [
      {
        name: data.label,
        type: 'line',
        smooth: 0.2,
        showSymbol: false,
        symbolSize: 6,
        data: values,
        lineStyle: { color: color, width: 2.2 },
        itemStyle: { color: color },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: `${color}44` },
            { offset: 1, color: `${color}03` },
          ]),
        },
        markArea: markAreas.length ? { silent: true, data: markAreas } : undefined,
      },
    ],
  }, true);
}

function renderOrderBook(data) {
  const container = document.getElementById('orderBookList');
  const items = state.rankingTab === 'provincias' ? data.top_provincias : data.top_marcas;
  const maxVal = items.length ? items[0].valor : 1;
  const color = data.color;

  if (!items.length) {
    container.innerHTML = `<div class="text-xs text-[#64748B] py-6 text-center">Sin datos para este filtro.</div>`;
    return;
  }

  container.innerHTML = items
    .map((item, idx) => {
      const pctBar = Math.max(4, (item.valor / maxVal) * 100);
      const isSelected =
        (state.rankingTab === 'provincias' && state.provincia === item.nombre) ||
        (state.rankingTab === 'marcas' && state.marca === item.nombre);

      return `
        <div class="ob-row px-2.5 py-2 flex items-center justify-between gap-2 ${isSelected ? 'ring-1 ring-[#00E5FF]' : ''}"
             data-ob-name="${escHtml(item.nombre)}">
          <div class="ob-fill" style="width:${pctBar.toFixed(1)}%; background:${color}"></div>
          <div class="relative z-10 flex items-center gap-2 min-w-0">
            <span class="text-[10px] font-mono-num text-[#64748B] w-4">${idx + 1}</span>
            <span class="text-xs font-medium text-[#F1F5F9] truncate">${escHtml(item.nombre)}</span>
          </div>
          <div class="relative z-10 flex items-center gap-2 shrink-0 font-mono-num">
            <span class="text-xs text-[#F1F5F9]">${fmtInt.format(item.valor)}</span>
            <span class="text-[11px] text-[#94A3B8] w-12 text-right">${fmtDec.format(item.share_pct)}%</span>
          </div>
        </div>
      `;
    })
    .join('');

  container.querySelectorAll('[data-ob-name]').forEach((row) => {
    row.addEventListener('click', () => {
      const name = row.getAttribute('data-ob-name');
      if (!name || name === 'SIN DATO') return;
      if (state.rankingTab === 'provincias') {
        state.provincia = state.provincia === name ? '' : name;
        document.getElementById('filterProvincia').value = state.provincia;
      } else {
        state.marca = state.marca === name ? '' : name;
        document.getElementById('filterMarca').value = state.marca;
      }
      loadDashboard();
    });
  });
}

function renderDemografia(data) {
  const { por_rango_etario, por_genero, por_subtipo, por_origen } = data.demografia;
  const accent = data.color;

  // 1. Age bar chart
  if (!charts.age) charts.age = echarts.init(document.getElementById('ageChart'));
  charts.age.setOption({
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#121722',
      borderColor: '#334155',
      textStyle: { color: '#F1F5F9', fontFamily: 'Fira Code, monospace', fontSize: 12 },
      valueFormatter: (v) => fmtInt.format(v),
    },
    grid: { left: 42, right: 12, top: 14, bottom: 28 },
    xAxis: {
      type: 'category',
      data: por_rango_etario.map((r) => r.nombre),
      axisLine: { lineStyle: { color: '#1F2937' } },
      axisLabel: { color: '#94A3B8', fontFamily: 'Fira Code, monospace', fontSize: 10 },
    },
    yAxis: {
      type: 'value',
      splitLine: { lineStyle: { color: '#1F2937', type: 'dashed' } },
      axisLabel: {
        color: '#94A3B8',
        fontFamily: 'Fira Code, monospace',
        fontSize: 10,
        formatter: (v) => (v >= 1000 ? `${(v / 1000).toFixed(0)}k` : v),
      },
    },
    series: [
      {
        type: 'bar',
        data: por_rango_etario.map((r) => r.valor),
        barMaxWidth: 26,
        itemStyle: { color: accent, borderRadius: [4, 4, 0, 0] },
      },
    ],
  }, true);

  // 2. Gender donut chart
  if (!charts.gender) charts.gender = echarts.init(document.getElementById('genderChart'));
  const genderPalette = ['#00E5FF', '#A855F7', '#FFB020', '#64748B', '#00E676'];
  charts.gender.setOption({
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'item',
      backgroundColor: '#121722',
      borderColor: '#334155',
      textStyle: { color: '#F1F5F9', fontFamily: 'Fira Code, monospace', fontSize: 12 },
      formatter: (p) => `${p.name}: ${fmtInt.format(p.value)} (${p.percent}%)`,
    },
    legend: {
      bottom: 0,
      textStyle: { color: '#94A3B8', fontSize: 11 },
      itemWidth: 10,
      itemHeight: 10,
    },
    color: genderPalette,
    series: [
      {
        type: 'pie',
        radius: ['46%', '72%'],
        center: ['50%', '43%'],
        avoidLabelOverlap: true,
        label: { show: false },
        itemStyle: { borderColor: '#121722', borderWidth: 2 },
        data: por_genero.map((g) => ({ name: g.nombre, value: g.valor })),
      },
    ],
  }, true);

  // 3. Subtipo & Origen compact bars
  renderMiniBars('subtipoBars', por_subtipo, accent);
  renderMiniBars('origenBars', por_origen.slice(0, 4), '#00E5FF');
}

function renderMiniBars(containerId, items, color) {
  const el = document.getElementById(containerId);
  if (!items.length) {
    el.innerHTML = `<div class="text-xs text-[#64748B]">Sin datos</div>`;
    return;
  }
  el.innerHTML = items
    .map(
      (item) => `
      <div>
        <div class="flex items-center justify-between text-xs mb-1">
          <span class="text-[#F1F5F9] truncate pr-2">${escHtml(item.nombre)}</span>
          <span class="font-mono-num text-[#94A3B8] shrink-0">${fmtInt.format(item.valor)} (${fmtDec.format(item.share_pct)}%)</span>
        </div>
        <div class="h-1.5 rounded-full bg-[#0B0E14] overflow-hidden">
          <div class="h-full rounded-full" style="width:${Math.min(100, item.share_pct)}%; background:${color}"></div>
        </div>
      </div>`
    )
    .join('');
}

/* ---------- Market Table ---------- */
function renderMarketTable() {
  const tbody = document.getElementById('marketTableBody');
  const rows = state.lastData?.market_modelos || [];
  const q = state.searchQuery.trim().toUpperCase();

  const filtered = q
    ? rows.filter((r) => r.marca.includes(q) || r.modelo.includes(q))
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
    tbody.innerHTML = `<tr><td colspan="7" class="text-center text-xs text-[#64748B] py-8">No hay modelos que coincidan con la búsqueda.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((r, i) => {
      const yoy = formatYoyBadge(r.yoy_2025_pct);
      const antig = r.antiguedad_promedio !== null ? `${fmtDec.format(r.antiguedad_promedio)} a.` : 'N/D';
      return `
        <tr>
          <td class="font-mono-num text-xs text-[#64748B]">${i + 1}</td>
          <td>
            <button type="button" data-table-marca="${escHtml(r.marca)}"
                    class="text-left font-medium text-[#F1F5F9] hover:text-[#00E5FF] transition cursor-pointer">
              ${escHtml(r.marca)}
            </button>
          </td>
          <td class="font-mono-num text-[#00E5FF]">${escHtml(r.modelo)}</td>
          <td class="text-right font-mono-num font-medium text-[#F1F5F9]">${fmtInt.format(r.valor)}</td>
          <td class="text-right font-mono-num text-[#94A3B8]">${fmtDec.format(r.share_pct)}%</td>
          <td class="text-right font-mono-num text-[#94A3B8]">${antig}</td>
          <td class="text-right">
            <span class="inline-block text-[11px] font-mono-num px-2 py-0.5 rounded ${yoy.cls}">${yoy.text}</span>
          </td>
        </tr>
      `;
    })
    .join('');

  tbody.querySelectorAll('[data-table-marca]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const m = btn.getAttribute('data-table-marca');
      if (!m) return;
      state.marca = m;
      document.getElementById('filterMarca').value = m;
      loadDashboard();
    });
  });
}

/* ---------- Events & Init ---------- */
async function switchView(viewName) {
  state.activeView = viewName;
  const viewMercado = document.getElementById('viewMercado');
  const viewPred = document.getElementById('viewPredicciones');
  const tabMercado = document.getElementById('navViewMercado');
  const tabPred = document.getElementById('navViewPredicciones');

  const isPred = viewName === 'predicciones';
  viewMercado.classList.toggle('hidden', isPred);
  viewPred.classList.toggle('hidden', !isPred);

  tabMercado.classList.toggle('active', !isPred);
  tabMercado.setAttribute('aria-pressed', String(!isPred));
  tabPred.classList.toggle('active', isPred);
  tabPred.setAttribute('aria-pressed', String(isPred));

  if (isPred && window.PredictionsView) {
    await window.PredictionsView.onActivate(state.evento);
    requestAnimationFrame(() => window.PredictionsView.resize());
  } else {
    requestAnimationFrame(() => {
      Object.values(charts).forEach((c) => c && c.resize());
    });
    if (!state.lastData || state.lastData.evento !== state.evento) {
      await loadEventFilters(state.evento);
      await loadDashboard();
    }
  }
}

async function switchEvent(evento) {
  state.evento = evento;
  state.subtipo = '';
  renderTicker();
  const activeItem = state.tickerItems.find((i) => i.evento === evento);
  if (activeItem) {
    document.documentElement.style.setProperty('--event-accent', activeItem.color);
  }
  if (state.activeView === 'predicciones' && window.PredictionsView) {
    await window.PredictionsView.onEventChange(evento);
  } else {
    await loadEventFilters(evento);
    await loadDashboard();
  }
}

function bindEvents() {
  // Primary view switcher
  document.getElementById('navViewMercado').addEventListener('click', () => switchView('mercado'));
  document.getElementById('navViewPredicciones').addEventListener('click', () => switchView('predicciones'));

  // Year presets
  document.querySelectorAll('[data-range]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-range]').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      const [d, h] = btn.getAttribute('data-range').split('-').map(Number);
      state.anioDesde = d;
      state.anioHasta = h;
      loadDashboard();
    });
  });

  // Selects
  document.getElementById('filterSubtipo').addEventListener('change', (e) => {
    state.subtipo = e.target.value;
    loadDashboard();
  });
  document.getElementById('filterProvincia').addEventListener('change', (e) => {
    state.provincia = e.target.value;
    loadDashboard();
  });
  document.getElementById('filterMarca').addEventListener('change', (e) => {
    state.marca = e.target.value;
    loadDashboard();
  });
  document.getElementById('filterPersona').addEventListener('change', (e) => {
    state.tipoPersona = e.target.value;
    loadDashboard();
  });

  // Metric toggle
  document.getElementById('metricTramites').addEventListener('click', async () => {
    if (state.metrica === 'tramites') return;
    state.metrica = 'tramites';
    document.getElementById('metricTramites').classList.add('active');
    document.getElementById('metricVehiculos').classList.remove('active');
    await Promise.all([loadTicker(), loadDashboard()]);
  });
  document.getElementById('metricVehiculos').addEventListener('click', async () => {
    if (state.metrica === 'vehiculos') return;
    state.metrica = 'vehiculos';
    document.getElementById('metricVehiculos').classList.add('active');
    document.getElementById('metricTramites').classList.remove('active');
    await Promise.all([loadTicker(), loadDashboard()]);
  });

  // Reset
  document.getElementById('btnReset').addEventListener('click', () => {
    state.anioDesde = 2018;
    state.anioHasta = 2026;
    state.subtipo = '';
    state.provincia = '';
    state.marca = '';
    state.tipoPersona = 'TODAS';
    state.searchQuery = '';
    document.getElementById('filterSubtipo').value = '';
    document.getElementById('filterProvincia').value = '';
    document.getElementById('filterMarca').value = '';
    document.getElementById('filterPersona').value = 'TODAS';
    document.getElementById('marketSearch').value = '';
    document.querySelectorAll('[data-range]').forEach((b) => {
      b.classList.toggle('active', b.getAttribute('data-range') === '2018-2026');
    });
    loadDashboard();
  });

  // Order book tabs
  document.getElementById('tabProvincias').addEventListener('click', () => {
    state.rankingTab = 'provincias';
    document.getElementById('tabProvincias').classList.add('active');
    document.getElementById('tabMarcas').classList.remove('active');
    if (state.lastData) renderOrderBook(state.lastData);
  });
  document.getElementById('tabMarcas').addEventListener('click', () => {
    state.rankingTab = 'marcas';
    document.getElementById('tabMarcas').classList.add('active');
    document.getElementById('tabProvincias').classList.remove('active');
    if (state.lastData) renderOrderBook(state.lastData);
  });

  // Search & table sort
  document.getElementById('marketSearch').addEventListener('input', (e) => {
    state.searchQuery = e.target.value;
    renderMarketTable();
  });

  document.querySelectorAll('.market-table th.sortable').forEach((th) => {
    th.addEventListener('click', () => {
      const key = th.getAttribute('data-sort');
      if (state.sortKey === key) {
        state.sortDir = state.sortDir === 'desc' ? 'asc' : 'desc';
      } else {
        state.sortKey = key;
        state.sortDir = key === 'marca' || key === 'modelo' ? 'asc' : 'desc';
      }
      renderMarketTable();
    });
  });

  window.addEventListener('resize', () => {
    Object.values(charts).forEach((c) => c && c.resize());
    if (window.PredictionsView) window.PredictionsView.resize();
  });
}

async function init() {
  if (window.lucide) window.lucide.createIcons();
  if (window.PredictionsView) {
    window.PredictionsView.init({
      onSelectEvent: (ev) => switchEvent(ev),
      setLoading: (flag) => setLoading(flag),
    });
  }
  bindEvents();
  await loadTicker();
  await loadEventFilters(state.evento);
  await loadDashboard();
}

document.addEventListener('DOMContentLoaded', init);
