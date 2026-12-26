/**
 * QORICASH — CENTRO DE CAMPAÑAS WA
 * Fase 3 · feature/wa-fase3-centro-campanas
 *
 * WA.Router      — navegación entre vistas
 * WA.API         — capa HTTP a /wa-prospectos/api/dashboard/* y /comercial/*
 * WA.Views.*     — renderizadores de cada pestaña (OBJ 1-7)
 * WA.Pause       — control de pausa comercial
 * WA.StatusChip  — estado multi-factor de campaña (OBJ 7)
 */
'use strict';

(function (window) {

/* ════════════════════════════════════════════════════════
   HELPERS GLOBALES
   ════════════════════════════════════════════════════════ */
const $ = (sel, ctx) => (ctx || document).querySelector(sel);
const $$ = (sel, ctx) => Array.from((ctx || document).querySelectorAll(sel));

function _fmt(n, dec) {
  if (n === null || n === undefined) return '—';
  return Number(n).toLocaleString('es-PE', {
    minimumFractionDigits: dec || 0,
    maximumFractionDigits: dec || 0,
  });
}
function _fmtS(n) { return 'S/ ' + _fmt(n, 2); }
function _fmtDate(s) {
  if (!s) return '—';
  try {
    return new Date(s).toLocaleDateString('es-PE', {
      day: '2-digit', month: 'short', year: 'numeric',
    });
  } catch { return s; }
}
function _chip(text, type) {
  return `<span class="wa-chip wa-chip-${type}">${text}</span>`;
}
function _headers() {
  const csrf = document.querySelector('meta[name="csrf-token"]');
  return {
    'X-Requested-With': 'XMLHttpRequest',
    'X-CSRFToken': csrf ? csrf.content : '',
  };
}
function _isMaster() {
  const el = document.getElementById('wa-app');
  return el && el.dataset.user === 'Master';
}

/* ════════════════════════════════════════════════════════
   API LAYER
   ════════════════════════════════════════════════════════ */
const WA_API_BASE = '/wa-prospectos/api/dashboard';
const WA_CFG_BASE = '/wa-prospectos/api/comercial';

const API = {
  async _get(url) {
    try {
      const r = await fetch(url, { headers: _headers(), credentials: 'same-origin' });
      if (!r.ok) return { ok: false, _status: r.status };
      return r.json();
    } catch (e) {
      return { ok: false, _error: e.message };
    }
  },
  async _put(url, body) {
    try {
      const r = await fetch(url, {
        method: 'PUT',
        headers: { ..._headers(), 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify(body),
      });
      return r.json();
    } catch (e) {
      return { ok: false, _error: e.message };
    }
  },
  /* Resumen */
  resumen()      { return this._get(`${WA_API_BASE}/resumen`); },
  estado()       { return this._get(`${WA_API_BASE}/estado`); },
  /* Jornadas */
  jornadas()     { return this._get(`${WA_API_BASE}/campanas`); },
  jornada_detalle(fecha) { return this._get(`${WA_API_BASE}/jornadas/${fecha}`); },
  /* Calendario */
  calendario()   { return this._get(`${WA_API_BASE}/calendario`); },
  calendario_mensual(anio, mes) {
    return this._get(`${WA_API_BASE}/calendario/mensual?anio=${anio}&mes=${mes}`);
  },
  /* Prospectos */
  prospectos()   { return this._get(`${WA_API_BASE}/prospectos`); },
  prospectos_lista(params) {
    const qs = new URLSearchParams(params).toString();
    return this._get(`${WA_API_BASE}/prospectos/lista?${qs}`);
  },
  prospecto_ficha(id) { return this._get(`${WA_API_BASE}/prospectos/${id}`); },
  /* Suscripciones */
  suscripciones()      { return this._get(`${WA_API_BASE}/suscripciones`); },
  suscripciones_lista(params) {
    const qs = new URLSearchParams(params).toString();
    return this._get(`${WA_API_BASE}/suscripciones/lista?${qs}`);
  },
  suscriptor_ficha(id) { return this._get(`${WA_API_BASE}/suscripciones/${id}`); },
  suscripcion_info()   { return this._get(`${WA_API_BASE}/suscripcion/info`); },
  /* Presupuesto, conversiones, config, salud */
  presupuesto()  { return this._get(`${WA_API_BASE}/presupuesto`); },
  conversiones() { return this._get(`${WA_API_BASE}/conversiones`); },
  configuracion(){ return this._get(`${WA_API_BASE}/configuracion`); },
  salud()        { return this._get(`${WA_API_BASE}/salud`); },
  /* Comercial */
  config_wa()       { return this._get(`${WA_CFG_BASE}/config`); },
  config_historial(){ return this._get(`${WA_CFG_BASE}/config/historial`); },
  set_config(key, value) {
    return this._put(`${WA_CFG_BASE}/config`, { clave: key, valor: String(value) });
  },
};

/* ════════════════════════════════════════════════════════
   ROUTER
   ════════════════════════════════════════════════════════ */
const Router = {
  _current: null,
  go(view) {
    if (this._current === view) return;
    this._current = view;
    $$('.wa-nav-btn').forEach(b => b.classList.toggle('active', b.dataset.wNav === view));
    $$('.wa-view').forEach(v => v.classList.toggle('active', v.id === `wav-${view}`));
    Views[view] && Views[view]();
  },
  init() {
    $$('.wa-nav-btn').forEach(b => {
      b.addEventListener('click', () => this.go(b.dataset.wNav));
    });
    this.go('resumen');
  },
};

/* ════════════════════════════════════════════════════════
   STATUS CHIP — estado multi-factor (OBJ 7)
   ════════════════════════════════════════════════════════ */
const StatusChip = {
  async refresh() {
    const chip = $('#wa-status-chip');
    if (!chip) return;
    const d = await API.estado().catch(() => null);
    if (!d || !d.ok) {
      chip.className = 'wa-status-chip unknown';
      chip.innerHTML = '<span class="wa-dot"></span>Estado no verificable';
      return;
    }
    const map = {
      marketing_deshabilitado: ['off', ''],
      'campaña_pausada':        ['paused', 'pulse'],
      sin_suscriptores:         ['warn', ''],
      presupuesto_agotado:      ['warn', ''],
      fuera_de_horario:         ['gray', ''],
      programada:               ['sched', ''],
      en_ejecucion:             ['active', 'pulse'],
      finalizada:               ['done', ''],
    };
    const [cls, dotCls] = map[d.estado] || ['unknown', ''];
    chip.className = `wa-status-chip ${cls}`;
    chip.innerHTML = `<span class="wa-dot ${dotCls}"></span>${d.label || d.estado}`;
  },
};

/* ════════════════════════════════════════════════════════
   PAUSE CONTROL
   ════════════════════════════════════════════════════════ */
const Pause = {
  _paused: false,
  _loading: false,

  init(paused) {
    this._paused = paused;
    this._syncBtn();
    const btn = $('#wa-btn-pause');
    if (btn) btn.addEventListener('click', () => this.toggle());
  },

  _syncBtn() {
    const btn = $('#wa-btn-pause');
    if (!btn) return;
    const marketingOn = (window._WA_MARKETING_ON !== false);
    if (!marketingOn) { btn.style.display = 'none'; return; }
    btn.disabled = this._loading;
    btn.innerHTML = this._paused
      ? '<i class="bi bi-play-fill"></i> Reanudar'
      : '<i class="bi bi-pause-fill"></i> Pausar';
    btn.className = this._paused ? 'btn-wa btn-wa-primary' : 'btn-wa btn-wa-secondary';
  },

  async toggle() {
    if (this._loading) return;
    const accion = this._paused ? 'reanudar' : 'pausar';
    if (!confirm(`¿Confirmar ${accion} la campaña WA?`)) return;
    this._loading = true;
    this._syncBtn();
    const newVal = !this._paused;
    const r = await API.set_config('pausa_activa', newVal ? 'true' : 'false');
    if (r && r.ok !== false) {
      this._paused = newVal;
    }
    this._loading = false;
    this._syncBtn();
    StatusChip.refresh();
  },
};

/* ════════════════════════════════════════════════════════
   SIDE PANEL (prospecto ficha)
   ════════════════════════════════════════════════════════ */
const SidePanel = {
  open(html) {
    let overlay = $('#wa-panel-overlay');
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.id = 'wa-panel-overlay';
      overlay.className = 'wa-panel-overlay';
      document.body.appendChild(overlay);
    }
    overlay.innerHTML = `
      <div class="wa-side-panel">
        <button class="wa-side-panel-close" onclick="WA.SidePanel.close()">
          <i class="bi bi-x-lg"></i>
        </button>
        <div class="wa-side-panel-body">${html}</div>
      </div>`;
    overlay.classList.add('active');
    overlay.addEventListener('click', e => {
      if (e.target === overlay) this.close();
    }, { once: true });
  },
  close() {
    const overlay = $('#wa-panel-overlay');
    if (overlay) overlay.classList.remove('active');
  },
};

/* ════════════════════════════════════════════════════════
   MODAL (confirmaciones, detalles)
   ════════════════════════════════════════════════════════ */
const Modal = {
  open(title, bodyHtml, onConfirm) {
    let el = $('#wa-modal-wrap');
    if (!el) {
      el = document.createElement('div');
      el.id = 'wa-modal-wrap';
      el.className = 'wa-modal-wrap';
      document.body.appendChild(el);
    }
    el.innerHTML = `
      <div class="wa-modal">
        <div class="wa-modal-header">
          <span class="wa-modal-title">${title}</span>
          <button onclick="WA.Modal.close()" style="background:none;border:none;cursor:pointer;font-size:18px;color:var(--wa-text-3)"><i class="bi bi-x"></i></button>
        </div>
        <div class="wa-modal-body">${bodyHtml}</div>
        ${onConfirm ? `<div class="wa-modal-footer">
          <button class="btn-wa btn-wa-secondary" onclick="WA.Modal.close()">Cancelar</button>
          <button class="btn-wa btn-wa-primary" id="wa-modal-confirm">Confirmar</button>
        </div>` : ''}
      </div>`;
    el.classList.add('active');
    el.addEventListener('click', e => { if (e.target === el) this.close(); }, { once: true });
    if (onConfirm) {
      $('#wa-modal-confirm', el).addEventListener('click', () => {
        this.close();
        onConfirm();
      });
    }
  },
  close() {
    const el = $('#wa-modal-wrap');
    if (el) el.classList.remove('active');
  },
};

/* ════════════════════════════════════════════════════════
   TOAST
   ════════════════════════════════════════════════════════ */
function _toast(msg, type) {
  let wrap = $('#wa-toast-wrap');
  if (!wrap) {
    wrap = document.createElement('div');
    wrap.id = 'wa-toast-wrap';
    wrap.className = 'wa-toast-wrap';
    document.body.appendChild(wrap);
  }
  const t = document.createElement('div');
  t.className = `wa-toast wa-toast-${type || 'info'}`;
  t.textContent = msg;
  wrap.appendChild(t);
  setTimeout(() => t.remove(), 3500);
}

/* ════════════════════════════════════════════════════════
   VIEWS
   ════════════════════════════════════════════════════════ */
const Views = {

  /* ── 1. RESUMEN (OBJ 7: multi-factor status) ── */
  async resumen() {
    const el = $('#wav-resumen');
    el.innerHTML = _loadingSkeleton();
    const [d, est] = await Promise.all([API.resumen(), API.estado()]);
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const p = d.prospectos || {};
    const lock = d.ejecucion_hoy || {};
    const pres = d.presupuesto_mes || {};

    // Sync pausa from config
    const cfg = await API.config_wa().catch(() => null);
    if (cfg && cfg.ok && cfg.config && cfg.config.pausa_activa) {
      Pause._paused = cfg.config.pausa_activa.valor === true;
      Pause._syncBtn();
    }

    el.innerHTML = `
      ${_estadoBanner(est)}
      <div class="wa-resumen-layout">
        <div class="wa-resumen-main">
          <div class="wa-today-bar">
            <div class="wa-today-title">Jornada de Hoy · ${d.fecha || '—'}</div>
            <div class="wa-today-grid">
              <div class="wa-today-cell">
                <div class="wa-today-val">${_fmt(lock.enviados)}</div>
                <div class="wa-today-lbl">Enviados</div>
              </div>
              <div class="wa-today-cell">
                <div class="wa-today-val">${d.grupo_hoy || (d.es_dia_laborable ? '—' : 'NO LAB')}</div>
                <div class="wa-today-lbl">Grupo</div>
              </div>
              <div class="wa-today-cell">
                <div class="wa-today-val">${_lockEstado(lock.estado)}</div>
                <div class="wa-today-lbl">Estado</div>
              </div>
              <div class="wa-today-cell">
                <div class="wa-today-val">${_fmt(lock.excluidos)}</div>
                <div class="wa-today-lbl">Excluidos</div>
              </div>
            </div>
          </div>
          <div class="wa-kpi-grid">
            ${_kpi('Total Prospectos', _fmt(p.total), '', '')}
            ${_kpi('Con Número WA', _fmt(p.con_numero_wa), '', 'green')}
            ${_kpi('Marketing Autorizado', _fmt(p.autorizados_marketing), 'consentimientos', 'green')}
            ${_kpi('Opt-out / Excluidos', _fmt((p.opt_out_wa||0)+(p.no_contactar||0)), '', 'amber')}
          </div>
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Presupuesto del Mes</span></div>
            <div class="wa-panel-body">${_budgetBar(pres)}</div>
          </div>
        </div>
        <div class="wa-resumen-side">
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Estado del Motor</span></div>
            <div class="wa-panel-body">${_motorFactoresHtml(est)}</div>
          </div>
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Universo WA</span></div>
            <div class="wa-panel-body">${_universoPieHtml(p)}</div>
          </div>
        </div>
      </div>`;
  },

  /* ── 2. JORNADAS (OBJ 6: clickable ficha) ── */
  async jornadas() {
    const el = $('#wav-jornadas');
    el.innerHTML = _loadingSkeleton();
    const d = await API.jornadas();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const t  = d.totales || {};
    const ts = d.tasas   || {};
    const jornadas = d.jornadas_motor_nuevo || [];

    // KPIs históricos del motor anterior
    const totalHist = t.total || 0;
    const intentos  = totalHist - (t.pendientes || 0);
    const fmtTasa = v => v != null ? _fmt(v, 1) + '%' : 'Sin datos';

    el.innerHTML = `
      <div class="wa-alert wa-alert-info" style="margin-bottom:12px">
        <i class="bi bi-info-circle-fill"></i>
        <span><strong>Historial:</strong> ${_fmt(totalHist)} registros del motor anterior.
        <strong>Jornadas recientes:</strong> motor nuevo (últimos 30 días).</span>
      </div>
      <div class="wa-panel" style="margin-bottom:16px">
        <div class="wa-panel-header">
          <span class="wa-panel-title">Estados — Motor Anterior</span>
          <span style="font-size:11px;color:var(--wa-text-4)">Total acumulado histórico</span>
        </div>
        <div class="wa-panel-body">
          <div class="wa-kpi-grid">
            ${_kpi('Total registros', _fmt(totalHist), 'acumulado', '')}
            ${_kpi('En tránsito', _fmt(t.enviados), 'pendiente de entrega', '')}
            ${_kpi('Entregados', _fmt(t.entregados), '', 'green')}
            ${_kpi('Leídos', _fmt(t.leidos), '', 'green')}
          </div>
          <div class="wa-kpi-grid" style="margin-top:0">
            ${_kpi('Respondidos', _fmt(t.respondidos), '', 'green')}
            ${_kpi('Fallidos', _fmt(t.fallidos), '', 'red')}
            ${_kpi('Pendientes', _fmt(t.pendientes), 'en cola', '')}
            ${_kpi('Intentos', _fmt(intentos), 'excl. pendientes', '')}
          </div>
          <div class="wa-kpi-grid" style="margin-top:0">
            ${_kpi('Tasa de entrega', fmtTasa(ts.tasa_entrega),
                   '(entregados+leídos+resp.) / salientes', ts.tasa_entrega >= 80 ? 'green' : 'amber')}
            ${_kpi('Tasa de lectura', fmtTasa(ts.tasa_lectura),
                   'leídos / con entrega confirmada', ts.tasa_lectura >= 50 ? 'green' : 'amber')}
            ${_kpi('Tasa de respuesta', fmtTasa(ts.tasa_respuesta),
                   'respondidos / con entrega confirmada', 'green')}
            ${_kpi('Tasa de fallos', fmtTasa(ts.tasa_fallo),
                   'fallidos / mensajes salientes', ts.tasa_fallo > 20 ? 'red' : 'amber')}
          </div>
        </div>
      </div>
      <div class="wa-panel" style="margin-bottom:16px">
        <div class="wa-panel-header">
          <span class="wa-panel-title">Jornadas Recientes — Motor Nuevo</span>
          <span style="font-size:11px;color:var(--wa-text-4)">Clic para ver detalle</span>
        </div>
        <div class="wa-panel-body">
          ${jornadas.length
            ? _jornadasMotorNuevoHtml(jornadas)
            : '<p style="color:var(--wa-text-3);font-size:12px">Sin jornadas registradas en los últimos 30 días (motor nuevo).</p>'
          }
        </div>
      </div>
      <div class="wa-panel">
        <div class="wa-panel-header"><span class="wa-panel-title">Top Errores Meta</span></div>
        <div class="wa-panel-body">${_topErroresHtml(d.top_errores_meta)}</div>
      </div>`;
  },

  /* ── 3. CALENDARIO (OBJ 6: monthly grid) ── */
  _calMes: null,
  _calAnio: null,

  async calendario() {
    const el = $('#wav-calendario');
    el.innerHTML = _loadingSkeleton();
    const hoy = new Date();
    if (!this._calAnio) this._calAnio = hoy.getFullYear();
    if (!this._calMes) this._calMes = hoy.getMonth() + 1;
    await this._renderCalendario(el, this._calAnio, this._calMes);
  },

  async _renderCalendario(el, anio, mes) {
    const d = await API.calendario_mensual(anio, mes);
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const mesNombre = new Date(anio, mes - 1, 1).toLocaleDateString('es-PE', {
      month: 'long', year: 'numeric',
    });
    const pres = d.presupuesto_mes || {};

    el.innerHTML = `
      <div class="wa-cal-mensual-header">
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-cal-prev">
          <i class="bi bi-chevron-left"></i>
        </button>
        <span class="wa-cal-mes-label">${mesNombre.charAt(0).toUpperCase() + mesNombre.slice(1)}</span>
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-cal-next">
          <i class="bi bi-chevron-right"></i>
        </button>
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-cal-hoy">Hoy</button>
      </div>
      <div class="wa-cal-mensual-grid">
        ${['Lun','Mar','Mié','Jue','Vie','Sáb','Dom'].map(d =>
          `<div class="wa-cal-dow">${d}</div>`).join('')}
        ${_calMensualDias(d.dias || [], anio, mes)}
      </div>
      <div class="wa-panel" style="margin-top:16px">
        <div class="wa-panel-header"><span class="wa-panel-title">Presupuesto del Mes</span></div>
        <div class="wa-panel-body">${_budgetBar(pres)}</div>
      </div>`;

    // Navigation
    $('#wa-cal-prev', el).addEventListener('click', () => {
      let m = this._calMes - 1, a = this._calAnio;
      if (m < 1) { m = 12; a--; }
      this._calAnio = a; this._calMes = m;
      this._renderCalendario(el, a, m);
    });
    $('#wa-cal-next', el).addEventListener('click', () => {
      let m = this._calMes + 1, a = this._calAnio;
      if (m > 12) { m = 1; a++; }
      this._calAnio = a; this._calMes = m;
      this._renderCalendario(el, a, m);
    });
    $('#wa-cal-hoy', el).addEventListener('click', () => {
      const h = new Date();
      this._calAnio = h.getFullYear(); this._calMes = h.getMonth() + 1;
      this._renderCalendario(el, this._calAnio, this._calMes);
    });

    // Click on executed days
    $$('.wa-cal-dia[data-fecha]', el).forEach(dayEl => {
      if (dayEl.classList.contains('ejecutado') || dayEl.dataset.ejecutado) {
        dayEl.style.cursor = 'pointer';
        dayEl.addEventListener('click', () => {
          this._showJornadaModal(dayEl.dataset.fecha);
        });
      }
    });
  },

  async _showJornadaModal(fecha) {
    Modal.open('Cargando…', _loadingSkeleton(), null);
    const d = await API.jornada_detalle(fecha);
    if (!d || !d.ok) {
      Modal.open('Error', _errHtml('No se pudo cargar el detalle de la jornada.'), null);
      return;
    }
    const lock = d.lock || {};
    const m = d.metricas || {};
    Modal.open(
      `Jornada ${d.fecha || fecha} · Grupo ${d.grupo || '—'}`,
      `<div class="wa-kpi-grid wa-kpi-grid-sm" style="margin-bottom:12px">
        ${_kpi('Enviados', _fmt(m.enviados), '', 'green')}
        ${_kpi('Fallidos', _fmt(m.fallidos), '', 'red')}
        ${_kpi('Respondidos', _fmt(m.respondidos), '', 'green')}
        ${_kpi('Excluidos', _fmt(lock.excluidos), '', 'amber')}
      </div>
      <div class="wa-modal-info-grid">
        ${_infoRow('Estado', lock.estado || '—')}
        ${_infoRow('Hora inicio', lock.iniciado_en ? new Date(lock.iniciado_en).toLocaleTimeString('es-PE') : '—')}
        ${_infoRow('Hora fin', lock.completado_en ? new Date(lock.completado_en).toLocaleTimeString('es-PE') : '—')}
        ${_infoRow('Presupuesto consumido', _fmtS(lock.presupuesto_consumido))}
        ${_infoRow('Worker', lock.worker_id || '—')}
        ${_infoRow('Nota', d.nota || '')}
      </div>`,
      null
    );
  },

  /* ── 4. PROSPECTOS (OBJ 3: tabla + ficha) ── */
  _prospPage: 1,
  _prospFilters: {},

  async prospectos() {
    const el = $('#wav-prospectos');
    el.innerHTML = _loadingSkeleton();
    this._prospPage = 1;
    this._prospFilters = {};
    await this._renderProspectos(el);
  },

  async _renderProspectos(el) {
    const params = { page: this._prospPage, per_page: 25, ...this._prospFilters };
    const d = await API.prospectos_lista(params);
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    el.innerHTML = `
      <div class="wa-table-toolbar">
        <input class="wa-input" id="wa-p-search" type="text" placeholder="Buscar empresa, RUC…"
               value="${this._prospFilters.q || ''}" style="max-width:220px">
        <select class="wa-select" id="wa-p-grupo">
          <option value="">Todos los grupos</option>
          ${['A','B','C','D','E'].map(g =>
            `<option value="${g}" ${this._prospFilters.grupo===g?'selected':''}>${g}</option>`
          ).join('')}
        </select>
        <select class="wa-select" id="wa-p-consent">
          <option value="">Todos</option>
          ${[['autorizado','Autorizado'],['pendiente','Pendiente'],['sin_autorizacion','Sin autorización'],['revocado','Revocado']].map(([v,l]) =>
            `<option value="${v}" ${this._prospFilters.consentimiento===v?'selected':''}>${l}</option>`
          ).join('')}
        </select>
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-p-search-btn">
          <i class="bi bi-search"></i> Filtrar
        </button>
      </div>
      <div class="wa-panel">
        <div class="wa-panel-header">
          <span class="wa-panel-title">Prospectos (${_fmt(d.total)} total)</span>
          <span style="font-size:11px;color:var(--wa-text-4)">Teléfonos enmascarados</span>
        </div>
        <div class="wa-panel-body" style="padding:0;overflow:auto">
          ${_prospectoTabla(d.items || [])}
        </div>
      </div>
      <div class="wa-pagination">
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-p-prev" ${d.page<=1?'disabled':''}>
          <i class="bi bi-chevron-left"></i>
        </button>
        <span style="font-size:12px;color:var(--wa-text-3)">
          Pág. ${d.page || 1} / ${d.pages || 1}
        </span>
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-p-next"
                ${d.page >= d.pages ? 'disabled':''}>
          <i class="bi bi-chevron-right"></i>
        </button>
      </div>`;

    // Filtros
    $('#wa-p-search-btn', el).addEventListener('click', () => {
      this._prospFilters.q     = $('#wa-p-search', el).value.trim();
      this._prospFilters.grupo = $('#wa-p-grupo', el).value;
      this._prospFilters.consentimiento = $('#wa-p-consent', el).value;
      this._prospPage = 1;
      this._renderProspectos(el);
    });
    $('#wa-p-search', el).addEventListener('keydown', e => {
      if (e.key === 'Enter') $('#wa-p-search-btn', el).click();
    });
    // Paginación
    const prevBtn = $('#wa-p-prev', el);
    const nextBtn = $('#wa-p-next', el);
    if (prevBtn) prevBtn.addEventListener('click', () => {
      if (this._prospPage > 1) { this._prospPage--; this._renderProspectos(el); }
    });
    if (nextBtn) nextBtn.addEventListener('click', () => {
      if (d.page < d.pages) { this._prospPage++; this._renderProspectos(el); }
    });
    // Click ficha
    $$('[data-prospecto-id]', el).forEach(row => {
      row.addEventListener('click', () => this._openFicha(row.dataset.prospectoId));
    });
  },

  async _openFicha(id) {
    SidePanel.open(_loadingSkeleton());
    const d = await API.prospecto_ficha(id);
    if (!d || !d.ok) {
      SidePanel.open(_errHtml('No se pudo cargar la ficha.'));
      return;
    }
    const f = d.ficha || {};
    const g = d.grupo;
    const c = d.consentimiento_actual || {};
    const hWA = d.historial_wa || [];
    const hC  = d.historial_consentimientos || [];

    SidePanel.open(`
      <h3 style="margin:0 0 4px;font-size:16px;color:var(--wa-text)">${f.empresa || '—'}</h3>
      <p style="margin:0 0 16px;font-size:12px;color:var(--wa-text-3)">RUC: ${f.ruc || '—'} · ${f.rubro || '—'}</p>
      <div class="wa-ficha-grid">
        ${_fichaRow('Contacto', f.contacto)}
        ${_fichaRow('Cargo', f.cargo)}
        ${_fichaRow('Número', f.numero)}
        ${_fichaRow('Email', f.email)}
        ${_fichaRow('Resultado', f.resultado)}
        ${_fichaRow('Grupo WA', g ? g.grupo : '—')}
        ${_fichaRow('Consentimiento', `${_chip(_consentLabel(c.estado), _consentColor(c.estado))}`)}
        ${_fichaRow('Último WA', _fmtDate(f.fecha_wa))}
        ${_fichaRow('Último email', _fmtDate(f.fecha_email))}
        ${_fichaRow('N° comunicaciones', _fmt(f.n_comunicaciones))}
        ${g && g.proximo_no_antes ? _fichaRow('Próxima elegibilidad', _fmtDate(g.proximo_no_antes)) : ''}
        ${g && g.en_descanso_hasta ? _fichaRow('En descanso hasta', _fmtDate(g.en_descanso_hasta)) : ''}
        ${f.opt_out_wa ? _fichaRow('Opt-out WA', '✓') : ''}
        ${f.no_contactar ? _fichaRow('No contactar', '✓') : ''}
      </div>
      ${hWA.length ? `
        <h4 style="margin:16px 0 8px;font-size:13px;color:var(--wa-text)">
          Historial WA <span style="font-size:11px;color:var(--wa-text-4)">(últimas ${hWA.length})</span>
        </h4>
        <div class="wa-ficha-hist">
          ${hWA.map(h => `
            <div class="wa-ficha-hist-item">
              <div style="display:flex;justify-content:space-between;font-size:11px;margin-bottom:2px">
                <span style="color:var(--wa-text-3)">${h.campana || '—'}</span>
                <span style="color:var(--wa-text-4)">${h.fecha_envio ? new Date(h.fecha_envio).toLocaleDateString('es-PE') : ''}</span>
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                ${_chip(h.estado || '—', h.estado === 'enviado' ? 'green' : 'red')}
                ${h.respondio_en ? _chip('Respondió', 'green') : ''}
                ${h.error_code ? `<code style="font-size:10px;color:var(--wa-red)">${h.error_code}</code>` : ''}
              </div>
            </div>`).join('')}
        </div>` : ''}
      ${hC.length > 0 ? `
        <h4 style="margin:16px 0 8px;font-size:13px;color:var(--wa-text)">Historial de Consentimientos</h4>
        <div class="wa-ficha-hist">
          ${hC.map(c => `
            <div class="wa-ficha-hist-item">
              ${_chip(_consentLabel(c.estado), _consentColor(c.estado))}
              <span style="font-size:11px;color:var(--wa-text-3);margin-left:6px">${c.fuente || ''} · ${c.fecha ? new Date(c.fecha).toLocaleDateString('es-PE') : ''}</span>
            </div>`).join('')}
        </div>` : ''}`);
  },

  /* ── 5. SUSCRIPCIONES (OBJ 4: tabla + QR) ── */
  _suscPage: 1,
  _suscFilters: {},

  async suscripciones() {
    const el = $('#wav-suscripciones');
    el.innerHTML = _loadingSkeleton();
    this._suscPage = 1;
    this._suscFilters = {};

    const [kpiData, info] = await Promise.all([
      API.suscripciones(),
      API.suscripcion_info(),
    ]);
    if (!kpiData || !kpiData.ok) { el.innerHTML = _errHtml(); return; }

    const kpis  = kpiData.kpis  || {};
    const cfg   = kpiData.config_ciclo || {};
    const mecan = info && info.mecanismos ? info.mecanismos : {};
    const suscUrl = info && info.suscripcion_url ? info.suscripcion_url : '';

    // OBJ 1: PROSPECTO ACTIVO vs CLIENTE ACTIVO
    const freqDist = kpiData.distribucion_frecuencia || {};
    const freqLabels = {diario:'Diario',tres_veces_semana:'3×/sem',semanal:'Semanal',quincenal:'Quincenal',mensual:'Mensual'};
    const freqHtml = Object.entries(freqDist).filter(([,n])=>n>0).map(([k,n])=>
      `<span class="wa-chip" style="background:var(--wa-green-bg,#f0fdf4);color:var(--wa-green,#16a34a);font-size:10px;margin:2px">${freqLabels[k]||k}: ${n}</span>`
    ).join('');

    el.innerHTML = `
      <div class="wa-kpi-grid" style="grid-template-columns:repeat(auto-fill,minmax(140px,1fr))">
        ${_kpi('Total suscriptores', _fmt(kpis.total_suscriptores), '', '')}
        ${_kpi('🟢 PROSPECTO activo', _fmt(kpis.prospectos_activos), 'ciclo inicial (30d)', 'blue')}
        ${_kpi('⭐ CLIENTE activo', _fmt(kpis.clientes_activos), 'ciclo cliente (60d)', 'green')}
        ${_kpi('En descanso', _fmt(kpis.en_descanso), '', 'amber')}
        ${_kpi('Pend. reactivación', _fmt(kpis.pendiente_reactivacion), _fmt(kpis.reactivacion_pendiente_notif)+' sin notificar', 'amber')}
        ${_kpi('Bajas voluntarias', _fmt(kpis.bajas_voluntarias), '', 'red')}
        ${_kpi('Pend. verificación', _fmt(kpis.pendiente_verificacion), '', '')}
        ${_kpi('Conversiones', _fmt(kpis.con_operacion_vinculada), 'con op. vinculada', kpis.con_operacion_vinculada > 0 ? 'green' : '')}
        ${_kpi('Tasa conversión', (kpis.tasa_activacion_pct || 0).toFixed(1) + '%', '', kpis.tasa_activacion_pct >= 30 ? 'green' : 'amber')}
        ${_kpi('Vencen en 7d', _fmt(kpis.proximos_vencimientos_7d), '', kpis.proximos_vencimientos_7d > 0 ? 'amber' : '')}
        ${_kpi('Costo proyectado/mes', 'S/ '+(kpis.costo_proyectado_mes_soles||0).toFixed(2), 'basado en activos', '')}
      </div>
      <div style="margin:8px 0 16px;display:flex;flex-wrap:wrap;align-items:center;gap:4px">
        <span style="font-size:11px;color:var(--wa-text-3);margin-right:4px">Distribución por frecuencia:</span>
        ${freqHtml || '<span style="font-size:11px;color:var(--wa-text-4)">Sin activos</span>'}
      </div>
      <div class="wa-resumen-layout">
        <div class="wa-resumen-main">
          <div class="wa-panel" style="margin-bottom:16px">
            <div class="wa-panel-header">
              <span class="wa-panel-title">Enlace de Suscripción</span>
            </div>
            <div class="wa-panel-body">
              <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px">
                <input class="wa-input" id="wa-susc-url" readonly value="${suscUrl}"
                       style="flex:1;font-size:11px">
                <button class="btn-wa btn-wa-secondary btn-sm" onclick="WA.Views._copyLink()">
                  <i class="bi bi-clipboard"></i> Copiar
                </button>
              </div>
              <div style="display:flex;gap:8px">
                <button class="btn-wa btn-wa-secondary btn-sm" onclick="WA.Views._showQR('${suscUrl}')">
                  <i class="bi bi-qr-code"></i> Ver QR
                </button>
                <button class="btn-wa btn-wa-secondary btn-sm" onclick="WA.Views._downloadQR()">
                  <i class="bi bi-download"></i> Descargar QR
                </button>
                <a class="btn-wa btn-wa-secondary btn-sm" href="${suscUrl || '#'}"
                   target="_blank" rel="noopener">
                  <i class="bi bi-box-arrow-up-right"></i> Vista previa
                </a>
              </div>
            </div>
          </div>
          <div class="wa-panel">
            <div class="wa-panel-header">
              <span class="wa-panel-title">Tabla de Suscriptores</span>
              <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
                <select class="wa-input" id="wa-susc-f-estado" style="font-size:11px;padding:4px 8px;width:auto">
                  <option value="">Todos los estados</option>
                  <option value="activo">Activo</option>
                  <option value="en_evaluacion">En evaluación</option>
                  <option value="pendiente_verificacion">Pend. verificación</option>
                  <option value="en_descanso">En descanso</option>
                  <option value="pendiente_reactivacion">Pend. reactivación</option>
                  <option value="inactivo">Inactivo</option>
                  <option value="baja_voluntaria">Baja voluntaria</option>
                </select>
                <select class="wa-input" id="wa-susc-f-freq" style="font-size:11px;padding:4px 8px;width:auto">
                  <option value="">Todas las frecuencias</option>
                  <option value="diario">Diario</option>
                  <option value="tres_veces_semana">3×/semana</option>
                  <option value="semanal">Semanal</option>
                  <option value="quincenal">Quincenal</option>
                  <option value="mensual">Mensual</option>
                </select>
                <input class="wa-input" id="wa-susc-f-q" type="text"
                       placeholder="Buscar nombre/RUC..." style="font-size:11px;padding:4px 8px;width:160px">
                <button class="btn-wa btn-wa-secondary btn-sm" onclick="WA.Views._applyFiltrosSusc()">
                  <i class="bi bi-search"></i>
                </button>
              </div>
            </div>
            <div class="wa-panel-body" id="wa-susc-tabla-wrap">
              ${_loadingSkeleton()}
            </div>
            <div class="wa-pagination" id="wa-susc-pag"></div>
          </div>
        </div>
        <div class="wa-resumen-side">
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Ciclo de Vida</span></div>
            <div class="wa-panel-body">
              ${_statRow('Ciclo inicial — PROSPECTO (días)', cfg.periodo_inicial_dias)}
              ${_statRow('Ciclo cliente — CLIENTE (días)', cfg.periodo_evaluacion_dias)}
              ${_statRow('Descanso post-ciclo (días)', cfg.periodo_descanso_suscriptor_dias)}
              ${_statRow('Ventana renovación (días)', cfg.renovacion_operacion_dias)}
              ${_statRow('Máx. reactivaciones', cfg.max_reactivaciones)}
              ${_statRow('Frecuencias disponibles', (cfg.frecuencias_disponibles || '').split(',').length)}
            </div>
          </div>
          <div class="wa-panel" style="margin-top:12px">
            <div class="wa-panel-header"><span class="wa-panel-title">Mecanismos</span></div>
            <div class="wa-panel-body">
              ${_mecanismosHtml(mecan)}
            </div>
          </div>
        </div>
      </div>`;

    const fEstado = $('#wa-susc-f-estado');
    const fFreq   = $('#wa-susc-f-freq');
    if (fEstado) fEstado.addEventListener('change', () => WA.Views._applyFiltrosSusc());
    if (fFreq)   fFreq.addEventListener('change', () => WA.Views._applyFiltrosSusc());

    await this._renderSuscripciones();
  },

  _applyFiltrosSusc() {
    this._suscPage = 1;
    this._suscFilters = {};
    const fE = $('#wa-susc-f-estado'); if (fE && fE.value) this._suscFilters.estado = fE.value;
    const fF = $('#wa-susc-f-freq');  if (fF && fF.value) this._suscFilters.frecuencia = fF.value;
    const fQ = $('#wa-susc-f-q');     if (fQ && fQ.value) this._suscFilters.q = fQ.value;
    this._renderSuscripciones();
  },

  async _renderSuscripciones() {
    const wrap = $('#wa-susc-tabla-wrap');
    const pagWrap = $('#wa-susc-pag');
    if (!wrap) return;
    wrap.innerHTML = _loadingSkeleton();
    const params = { page: this._suscPage, per_page: 25, ...this._suscFilters };
    const d = await API.suscripciones_lista(params);
    if (!d || !d.ok) { wrap.innerHTML = _errHtml(); return; }

    wrap.innerHTML = `<div style="overflow:auto">${_suscriptorTabla(d.items || [])}</div>`;
    if (pagWrap) {
      pagWrap.innerHTML = `
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-sp" ${d.page<=1?'disabled':''}>
          <i class="bi bi-chevron-left"></i>
        </button>
        <span style="font-size:12px;color:var(--wa-text-3)">Pág. ${d.page || 1}/${d.pages || 1}</span>
        <button class="btn-wa btn-wa-secondary btn-sm" id="wa-sn"
                ${d.page>=d.pages?'disabled':''}>
          <i class="bi bi-chevron-right"></i>
        </button>`;
      const sp = $('#wa-sp', pagWrap);
      const sn = $('#wa-sn', pagWrap);
      if (sp) sp.addEventListener('click', () => {
        if (this._suscPage > 1) { this._suscPage--; this._renderSuscripciones(); }
      });
      if (sn) sn.addEventListener('click', () => {
        if (d.page < d.pages) { this._suscPage++; this._renderSuscripciones(); }
      });
    }
  },

  async _verFichaSuscriptor(id) {
    const d = await API.suscriptor_ficha(id);
    if (!d || !d.ok) { _toast('Error al cargar ficha', 'err'); return; }
    const s = d.suscriptor || {};
    const hist = d.historial || [];
    const estadoColor = { activo:'green', baja_voluntaria:'red', en_descanso:'amber',
                          inactivo:'red', en_evaluacion:'blue',
                          pendiente_verificacion:'', pendiente_reactivacion:'amber' };
    Modal.open('Ficha de Suscriptor', `
      <div style="font-size:13px;line-height:1.8">
        <div class="wa-kpi-grid" style="grid-template-columns:1fr 1fr;gap:8px;margin-bottom:16px">
          ${_kpi('Estado', s.estado ? s.estado.replace(/_/g,' ') : '—', '', estadoColor[s.estado] || '')}
          ${_kpi('Ciclo', s.ciclo_actual || 0, '', '')}
          ${_kpi('Frecuencia', s.frecuencia_label || '—', '', '')}
          ${_kpi('Enviados', s.total_enviados || 0, '', '')}
        </div>
        <table style="width:100%;font-size:12px;border-collapse:collapse">
          ${[
            ['Nombre', s.nombre],
            ['Número', s.numero],
            ['Email', s.email],
            ['RUC', s.ruc], ['DNI', s.dni],
            ['OTP verificado', s.otp_verificado ? 'Sí' : 'No'],
            ['Operación vinculada', s.operation_id || 'Sin vincular'],
            ['Ciclo inicia', s.ciclo_inicio_en ? _fmtDate(s.ciclo_inicio_en) : '—'],
            ['Ciclo vence', s.ciclo_vence_en ? _fmtDate(s.ciclo_vence_en) : '—'],
            ['Descanso hasta', s.descanso_hasta ? _fmtDate(s.descanso_hasta) : '—'],
            ['Reactivaciones', s.reactivaciones],
            ['Último envío', s.ultimo_envio ? _fmtDate(s.ultimo_envio) : '—'],
            ['Canal origen', s.canal_origen],
            ['Suscrito el', s.creado_en ? _fmtDate(s.creado_en) : '—'],
          ].filter(r => r[1] != null && r[1] !== '').map(([k,v]) =>
            `<tr><td style="color:var(--wa-text-3);padding:3px 8px 3px 0;width:140px">${k}</td>
                 <td style="padding:3px 0">${v}</td></tr>`
          ).join('')}
        </table>
        ${hist.length ? `
          <div style="margin-top:16px">
            <div style="font-weight:600;font-size:12px;margin-bottom:8px;color:var(--wa-text-2)">Historial</div>
            ${hist.map(h => `
              <div style="display:flex;gap:8px;padding:5px 0;border-bottom:1px solid var(--wa-border-2);font-size:11px">
                <span style="color:var(--wa-text-4);min-width:95px">${h.creado_en ? _fmtDate(h.creado_en) : ''}</span>
                <span>${h.estado_anterior || '—'} → <strong>${h.estado_nuevo}</strong></span>
                <span style="color:var(--wa-text-3)">${h.motivo || ''}</span>
              </div>`).join('')}
          </div>` : ''}
      </div>`);
  },

  _copyLink() {
    const inp = $('#wa-susc-url');
    if (inp) { inp.select(); document.execCommand('copy'); _toast('Enlace copiado', 'ok'); }
  },

  _showQR(url) {
    if (!url) return;
    const canvasId = 'wa-qr-canvas';
    Modal.open('Código QR de Suscripción', `
      <div style="text-align:center;padding:16px">
        <canvas id="${canvasId}"></canvas>
        <p style="font-size:11px;color:var(--wa-text-3);margin-top:8px;word-break:break-all">${url}</p>
      </div>`, null);
    // Generate QR after modal renders
    setTimeout(() => {
      const canvas = document.getElementById(canvasId);
      if (canvas && window.QRCode) {
        window.QRCode.toCanvas(canvas, url, { width: 220, margin: 2 }, err => {
          if (err) canvas.parentElement.innerHTML = `<p style="color:red">Error generando QR: ${err.message}</p>`;
        });
      } else if (!window.QRCode) {
        const c = document.getElementById(canvasId);
        if (c) c.parentElement.innerHTML = `<p style="font-size:12px;color:var(--wa-text-3)">Librería QR no disponible.<br>URL: <code>${url}</code></p>`;
      }
    }, 50);
  },

  _downloadQR() {
    const canvas = document.getElementById('wa-qr-canvas');
    if (!canvas) { _toast('Abre el QR primero', 'warn'); return; }
    const link = document.createElement('a');
    link.download = 'qr-suscripcion-qoricash.png';
    link.href = canvas.toDataURL('image/png');
    link.click();
    _toast('QR descargado', 'ok');
  },

  /* ── 6. PRESUPUESTO (OBJ 5: métricas + simulador) ── */
  async presupuesto() {
    const el = $('#wav-presupuesto');
    el.innerHTML = _loadingSkeleton();
    const d = await API.presupuesto();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const pMes = d.periodos && d.periodos[0] ? d.periodos[0] : {};
    const costo = d.costo_por_mensaje_soles || 0;
    const capMax = d.capacidad_diaria_max || 300;
    const presupMensual = pMes.presupuesto_soles || 0;
    const consumido = pMes.consumido_soles || 0;
    const saldo = pMes.saldo_soles !== undefined ? pMes.saldo_soles : presupMensual - consumido;
    const diasConEnvio = pMes.dias_con_envio || 0;
    const msgEnviados = pMes.mensajes_enviados || 0;

    // Calcular días comerciales restantes del mes actual
    const hoy = new Date();
    const diasMes = new Date(hoy.getFullYear(), hoy.getMonth() + 1, 0).getDate();
    let diasRestantes = 0;
    for (let i = hoy.getDate(); i <= diasMes; i++) {
      const wd = new Date(hoy.getFullYear(), hoy.getMonth(), i).getDay();
      if (wd !== 0 && wd !== 6) diasRestantes++;
    }
    const promDiario = diasConEnvio > 0 ? msgEnviados / diasConEnvio : 0;
    const proyeccion = diasRestantes > 0 ? consumido + promDiario * diasRestantes * costo : consumido;
    const msgAdicDisp = costo > 0 ? Math.floor(saldo / costo) : 0;

    el.innerHTML = `
      <div class="wa-kpi-grid">
        ${_kpi('Presupuesto Mensual', _fmtS(presupMensual), '', '')}
        ${_kpi('Consumido', _fmtS(consumido), `${msgEnviados} msgs`, 'amber')}
        ${_kpi('Saldo Disponible', _fmtS(saldo), `${msgAdicDisp} msgs adicionales`, saldo > 0 ? 'green' : 'red')}
        ${_kpi('Costo por Mensaje', _fmtS(costo), 'tarifa referencial', '')}
      </div>
      <div class="wa-kpi-grid" style="margin-top:0">
        ${_kpi('Días Comerciales Restantes', _fmt(diasRestantes), 'este mes', '')}
        ${_kpi('Promedio Diario', _fmt(promDiario, 1), 'msgs/día histórico', '')}
        ${_kpi('Proyección Cierre Mes', _fmtS(proyeccion), 'estimado', proyeccion > presupMensual ? 'red' : 'green')}
        ${_kpi('Prom. Sostenible/Día', costo > 0 && diasRestantes > 0 ? _fmt(saldo / costo / diasRestantes, 1) : '—', 'msgs/día', '')}
      </div>
      <div class="wa-panel" style="margin-top:16px">
        <div class="wa-panel-header"><span class="wa-panel-title">Historial 3 Meses</span></div>
        <div class="wa-panel-body">${(d.periodos || []).map(_periodoHtml).join('')}</div>
      </div>
      <div class="wa-panel" style="margin-top:16px">
        <div class="wa-panel-header">
          <span class="wa-panel-title">Simulador Interactivo</span>
          <span style="font-size:11px;color:var(--wa-text-4)">Simulación — no modifica datos reales</span>
        </div>
        <div class="wa-panel-body" id="wa-sim-body">
          <div class="wa-sim-scenarios">
            ${[25,50,75,100,150,200,300].map(n =>
              `<button class="btn-wa btn-wa-secondary btn-sm wa-sim-btn" data-msgs="${n}">${n} msgs/día</button>`
            ).join('')}
          </div>
          <div class="wa-sim-inputs">
            <div class="wa-sim-field">
              <label>Mensajes / día</label>
              <input class="wa-input" type="number" id="wa-sim-msgs" value="50" min="1" max="1000">
            </div>
            <div class="wa-sim-field">
              <label>Días comerciales</label>
              <input class="wa-input" type="number" id="wa-sim-dias" value="${diasRestantes || 20}" min="1" max="31">
            </div>
            <div class="wa-sim-field">
              <label>Tarifa USD/msg</label>
              <input class="wa-input" type="number" id="wa-sim-tarifa"
                     value="${(d.tarifa_referencia_usd || 0.0703).toFixed(4)}" step="0.0001">
            </div>
            <div class="wa-sim-field">
              <label>Tipo de cambio</label>
              <input class="wa-input" type="number" id="wa-sim-tc"
                     value="${(d.tipo_cambio_presupuesto || 3.75).toFixed(2)}" step="0.01">
            </div>
            <div class="wa-sim-field">
              <label>Presupuesto (S/)</label>
              <input class="wa-input" type="number" id="wa-sim-pres" value="${presupMensual.toFixed(2)}" step="0.01">
            </div>
          </div>
          <div id="wa-sim-resultado" class="wa-sim-resultado"></div>
        </div>
      </div>`;

    // Scenario buttons
    $$('.wa-sim-btn', el).forEach(btn => {
      btn.addEventListener('click', () => {
        const inp = $('#wa-sim-msgs', el);
        if (inp) { inp.value = btn.dataset.msgs; _runSimulator(el); }
      });
    });
    // Input change
    ['wa-sim-msgs','wa-sim-dias','wa-sim-tarifa','wa-sim-tc','wa-sim-pres'].forEach(id => {
      const inp = $(`#${id}`, el);
      if (inp) inp.addEventListener('input', () => _runSimulator(el));
    });
    _runSimulator(el);
  },

  /* ── 7. CONVERSIONES ── */
  async conversiones() {
    const el = $('#wav-conversiones');
    el.innerHTML = _loadingSkeleton();
    const d = await API.conversiones();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const disp = d.disponible || {};
    const noDisp = d.no_disponible || [];
    el.innerHTML = `
      <div class="wa-alert wa-alert-info">
        <i class="bi bi-info-circle-fill"></i>
        <span>${d.nota || 'Las conversiones requieren atribución explícita.'}</span>
      </div>
      <div class="wa-kpi-grid">
        ${_kpi('Con Resultado', _fmt(disp.prospectos_con_resultado), 'prospectos', '')}
        ${_kpi('Clientes WA', _fmt(disp.resultado_cliente), 'atribuidos', 'green')}
        ${_kpi('Métricas Pendientes', String(noDisp.length), 'sin implementar', 'amber')}
        ${_kpi('Tracking', 'Manual', 'atribución', '')}
      </div>
      <div class="wa-panel">
        <div class="wa-panel-header"><span class="wa-panel-title">Métricas No Disponibles</span></div>
        <div class="wa-panel-body">
          <ul style="margin:0;padding:0 0 0 18px;color:var(--wa-text-3);font-size:12px;line-height:1.9">
            ${noDisp.map(m => `<li>${m}</li>`).join('')}
          </ul>
        </div>
      </div>`;
  },

  /* ── 8. CONFIGURACIÓN (OBJ 1: editable para Master) ── */
  async configuracion() {
    const el = $('#wav-configuracion');
    el.innerHTML = _loadingSkeleton();
    const [d, hist] = await Promise.all([API.config_wa(), API.config_historial()]);
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const cfg = d.config || {};
    const histItems = (hist && hist.ok && hist.historial) ? hist.historial : [];
    const isMaster = _isMaster();

    el.innerHTML = `
      ${!isMaster ? `<div class="wa-alert wa-alert-info">
        <i class="bi bi-info-circle-fill"></i>
        <span>Configuración de solo lectura. Solo el rol Master puede modificar parámetros.</span>
      </div>` : `<div class="wa-alert wa-alert-info">
        <i class="bi bi-info-circle-fill"></i>
        <span><strong>Cambiar parámetros no activa el motor de marketing.</strong>
        El kill switch (WA_MARKETING_ENABLED) se gestiona en las variables de entorno de Render.</span>
      </div>`}
      <div class="wa-resumen-layout">
        <div class="wa-resumen-main">
          <div class="wa-panel">
            <div class="wa-panel-header">
              <span class="wa-panel-title">Parámetros Comerciales</span>
              ${isMaster ? `<button class="btn-wa btn-wa-primary btn-sm" id="wa-cfg-save" disabled>
                <i class="bi bi-floppy"></i> Guardar cambios
              </button>` : ''}
            </div>
            <div class="wa-panel-body-sm" id="wa-cfg-fields">
              ${_cfgFieldsHtml(cfg, histItems, isMaster)}
            </div>
          </div>
        </div>
        <div class="wa-resumen-side">
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Capacidades</span></div>
            <div class="wa-panel-body">
              ${_capacidadHtml(cfg)}
            </div>
          </div>
          <div class="wa-panel" style="margin-top:12px">
            <div class="wa-panel-header"><span class="wa-panel-title">Historial de Cambios</span></div>
            <div class="wa-panel-body">
              ${_historialHtml(histItems)}
            </div>
          </div>
        </div>
      </div>`;

    if (isMaster) {
      // Track dirty fields
      $$('[data-cfg-key]', el).forEach(inp => {
        inp.addEventListener('input', () => {
          const saveBtn = $('#wa-cfg-save', el);
          if (saveBtn) saveBtn.disabled = false;
        });
      });
      // Save
      const saveBtn = $('#wa-cfg-save', el);
      if (saveBtn) {
        saveBtn.addEventListener('click', () => this._saveConfig(el, cfg));
      }
    }
  },

  async _saveConfig(el, originalCfg) {
    const inputs = $$('[data-cfg-key]', el);
    const changes = [];
    inputs.forEach(inp => {
      const key = inp.dataset.cfgKey;
      const originalVal = originalCfg[key] && originalCfg[key].valor !== undefined
        ? String(originalCfg[key].valor)
        : String(inp.dataset.cfgOriginal || '');
      const newVal = inp.value.trim();
      if (newVal !== originalVal && newVal !== '') {
        changes.push({ key, originalVal, newVal, label: inp.dataset.cfgLabel || key });
      }
    });
    if (changes.length === 0) { _toast('Sin cambios para guardar', 'info'); return; }

    Modal.open(
      'Confirmar cambios de configuración',
      `<p style="font-size:12px;color:var(--wa-text-3);margin-bottom:12px">
        Los siguientes cambios se aplicarán al motor comercial:
      </p>
      <table class="wa-table">
        <thead><tr><th>Parámetro</th><th>Valor actual</th><th>Nuevo valor</th></tr></thead>
        <tbody>${changes.map(c =>
          `<tr>
            <td style="font-size:11px"><strong>${c.label}</strong><br><code style="color:var(--wa-text-4);font-size:10px">${c.key}</code></td>
            <td style="color:var(--wa-red);font-size:12px">${c.originalVal}</td>
            <td style="color:var(--wa-green);font-size:12px"><strong>${c.newVal}</strong></td>
          </tr>`).join('')}
        </tbody>
      </table>
      <p style="font-size:11px;color:var(--wa-text-4);margin-top:12px">
        Estos cambios NO activan el motor de marketing.
      </p>`,
      async () => {
        let errors = 0;
        for (const ch of changes) {
          const r = await API.set_config(ch.key, ch.newVal);
          if (!r || r.ok === false) {
            errors++;
            _toast(`Error guardando ${ch.key}: ${r && r.error ? r.error : 'error desconocido'}`, 'err');
          }
        }
        if (errors === 0) {
          _toast(`${changes.length} parámetro(s) guardado(s) correctamente`, 'ok');
          Views.configuracion(); // reload
        }
      }
    );
  },

  /* ── 9. SALUD ── */
  async salud() {
    const el = $('#wav-salud');
    el.innerHTML = _loadingSkeleton();
    const d = await API.salud();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const tc = d.tipo_cambio || {};
    // Etiqueta motor WA — no mostrar "DESACTIVADO" como error técnico
    const motorLabel = d.marketing_activo ? 'Activo' : 'Marketing desactivado (kill switch)';
    const motorState = d.marketing_activo ? 'ok' : 'warn';

    // Etiqueta TC enriquecida
    let tcLabel = tc.info || '—';
    let tcState = tc.disponible ? 'ok' : (tc.estado === 'desactualizado' ? 'warn' : 'gray');

    el.innerHTML = `
      <div class="wa-health-grid">
        ${_healthItem('bi-toggle-on', 'Motor WA', motorLabel, motorState)}
        ${_healthItem('bi-currency-exchange', 'Tipo de Cambio', tcLabel, tcState)}
        ${_healthItem('bi-key-fill', 'SYNC_API_KEY',
           d.sync_key_configurada ? 'Configurada' : 'No configurada',
           d.sync_key_configurada ? 'ok' : 'warn')}
        ${_healthItem('bi-bookmark-x', 'Reservas huérfanas', _fmt(d.reservas_huerfanas),
           d.reservas_huerfanas > 0 ? 'warn' : 'ok')}
      </div>
      ${tc.compra || tc.venta ? `
      <div class="wa-panel" style="margin-top:16px">
        <div class="wa-panel-header"><span class="wa-panel-title">Tipo de Cambio Datatec</span></div>
        <div class="wa-panel-body">
          <div style="display:flex;flex-direction:column;gap:6px;font-size:12px">
            ${_infoRow('Compra', tc.compra != null ? _fmt(tc.compra, 4) : '—')}
            ${_infoRow('Venta', tc.venta != null ? _fmt(tc.venta, 4) : '—')}
            ${_infoRow('Fuente', tc.fuente || '—')}
            ${_infoRow('Actualizado', tc.actualizado_en ? new Date(tc.actualizado_en).toLocaleString('es-PE') : '—')}
            ${_infoRow('Antigüedad', tc.antiguedad_min != null ? tc.antiguedad_min + ' min' : '—')}
            ${_infoRow('Estado TC', tc.estado ? tc.estado.replace(/_/g,' ') : '—')}
          </div>
        </div>
      </div>` : ''}
      <div class="wa-panel" style="margin-top:16px">
        <div class="wa-panel-header"><span class="wa-panel-title">Información del Despliegue</span></div>
        <div class="wa-panel-body">
          <div style="display:flex;flex-direction:column;gap:6px;font-size:12px">
            ${_infoRow('Flask SHA', d.flask_sha || 'local')}
            ${_infoRow('Timestamp', d.timestamp ? new Date(d.timestamp).toLocaleString('es-PE') : '—')}
            ${_infoRow('WA_MARKETING_ENABLED', d.marketing_activo ? 'true' : 'false')}
          </div>
        </div>
      </div>`;
  },
};

/* ════════════════════════════════════════════════════════
   SIMULADOR HELPERS (OBJ 5)
   ════════════════════════════════════════════════════════ */
function _runSimulator(el) {
  const v = id => { const inp = $(`#${id}`, el); return inp ? parseFloat(inp.value) || 0 : 0; };
  const msgs    = v('wa-sim-msgs');
  const dias    = v('wa-sim-dias');
  const tarifa  = v('wa-sim-tarifa');
  const tc      = v('wa-sim-tc');
  const presMes = v('wa-sim-pres');

  const msgsTotal   = msgs * dias;
  const costoDiario = msgs * tarifa * tc;
  const costoTotal  = costoDiario * dias;
  const diferencia  = costoTotal - presMes;
  const volSosten   = presMes > 0 && tarifa > 0 && tc > 0 && dias > 0
    ? Math.floor(presMes / (tarifa * tc * dias)) : 0;

  const wrap = $('#wa-sim-resultado', el);
  if (!wrap) return;
  const cls = diferencia > 0 ? 'red' : 'green';
  wrap.innerHTML = `
    <div class="wa-sim-out-grid">
      <div class="wa-sim-out-item">
        <span class="wa-sim-out-label">Mensajes mensuales</span>
        <span class="wa-sim-out-val">${_fmt(msgsTotal)}</span>
      </div>
      <div class="wa-sim-out-item">
        <span class="wa-sim-out-label">Costo diario</span>
        <span class="wa-sim-out-val">${_fmtS(costoDiario)}</span>
      </div>
      <div class="wa-sim-out-item">
        <span class="wa-sim-out-val" style="color:var(--wa-${cls})">${_fmtS(costoTotal)}</span>
        <span class="wa-sim-out-label">Costo total estimado</span>
      </div>
      <div class="wa-sim-out-item">
        <span class="wa-sim-out-val" style="color:var(--wa-${cls})">${diferencia > 0 ? '+' : ''}${_fmtS(diferencia)}</span>
        <span class="wa-sim-out-label">${diferencia > 0 ? 'Presupuesto adicional requerido' : 'Diferencia presupuestaria'}</span>
      </div>
      <div class="wa-sim-out-item">
        <span class="wa-sim-out-label">Volumen sostenible</span>
        <span class="wa-sim-out-val">${_fmt(volSosten)} msgs/día</span>
      </div>
    </div>
    <p style="font-size:10px;color:var(--wa-text-4);margin-top:8px">
      * Simulación — no modifica presupuesto real. Los costos son estimados; la facturación real la realiza Meta.
    </p>`;
}

/* ════════════════════════════════════════════════════════
   SUB-RENDERERS
   ════════════════════════════════════════════════════════ */
function _loadingSkeleton() {
  return `<div style="padding:8px 0">
    <div class="wa-skeleton wa-skeleton-line" style="width:30%;margin-bottom:16px"></div>
    <div class="wa-skeleton wa-skeleton-block" style="margin-bottom:12px"></div>
    <div class="wa-skeleton wa-skeleton-line"></div>
    <div class="wa-skeleton wa-skeleton-line" style="width:60%"></div>
  </div>`;
}
function _errHtml(msg) {
  return `<div class="wa-alert wa-alert-err">
    <i class="bi bi-exclamation-triangle-fill"></i>
    <span>${msg || 'Error al cargar datos. Refresca la página o revisa la conexión.'}</span>
  </div>`;
}
function _kpi(label, value, sub, color) {
  return `<div class="wa-kpi-card wa-kpi-${color}">
    <div class="wa-kpi-label">${label}</div>
    <div class="wa-kpi-value">${value}</div>
    ${sub ? `<div class="wa-kpi-sub">${sub}</div>` : ''}
  </div>`;
}
function _lockEstado(estado) {
  const map = {
    completado:   '✓',
    en_progreso:  '▶',
    en_curso:     '▶',
    sin_ejecucion:'Sin jornada',
    null:         '—',
  };
  return map[estado] || (estado || '—');
}

function _estadoBanner(est) {
  if (!est || !est.ok) return '';
  const colors = {
    marketing_deshabilitado: '#DC2626',
    'campaña_pausada': '#D97706',
    sin_suscriptores: '#D97706',
    presupuesto_agotado: '#DC2626',
    fuera_de_horario: '#6B7280',
    programada: '#2563EB',
    en_ejecucion: '#16A34A',
    finalizada: '#6B7280',
  };
  const color = colors[est.estado] || '#6B7280';
  return `<div style="display:flex;align-items:center;gap:8px;padding:10px 14px;background:${color}10;border-left:4px solid ${color};border-radius:0 6px 6px 0;margin-bottom:16px;font-size:12px">
    <strong style="color:${color}">${est.label || est.estado}</strong>
    <span style="color:var(--wa-text-3)">—</span>
    <span style="color:var(--wa-text-3)">${est.descripcion || ''}</span>
  </div>`;
}

function _motorFactoresHtml(est) {
  if (!est || !est.ok) return '<p style="color:var(--wa-text-3);font-size:12px">Estado no verificable.</p>';
  const f = est.factores || {};

  // Cuando marketing está desactivado por variable de entorno, solo mostrar ese factor
  if (est.estado === 'marketing_deshabilitado') {
    return `<div style="padding:8px 0">
      <div style="display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--wa-border-2)">
        <span style="font-size:12px;color:var(--wa-text-3)">Marketing WA</span>
        <span class="wa-chip wa-chip-red" style="font-size:10px">Desactivado</span>
      </div>
      <p style="font-size:11px;color:var(--wa-text-4);margin-top:8px;line-height:1.5">
        WA_MARKETING_ENABLED=false — el motor no envía mensajes.<br>
        Los demás factores no se evalúan mientras el kill switch esté activo.
      </p>
    </div>`;
  }

  const items = [
    ['Marketing WA',    f.marketing_habilitado,
      f.marketing_habilitado ? 'Activo' : 'Desactivado'],
    ['Pausa comercial', !f.pausa_activa,
      f.pausa_activa ? 'Pausada' : 'Sin pausa'],
    ['Suscriptores',    f.suscriptores_autorizados > 0,
      f.suscriptores_autorizados != null ? `${_fmt(f.suscriptores_autorizados)} autorizados` : '—'],
    ['Presupuesto',     (f.saldo_disponible_soles || 0) > 0,
      f.saldo_disponible_soles != null ? _fmtS(f.saldo_disponible_soles) : '—'],
    ['Día laborable',   f.es_dia_laborable,
      f.es_dia_laborable != null ? (f.es_dia_laborable ? 'Sí' : 'No') : '—'],
    ['Ventana horaria', f.en_ventana_horaria,
      f.ventana || '—'],
    ['Grupo programado', null,
      f.grupo_hoy || '—'],
  ];
  return items.map(([label, bool, disp]) => `
    <div style="display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--wa-border-2)">
      <span style="font-size:12px;color:var(--wa-text-3)">${label}</span>
      <span class="wa-chip wa-chip-${bool === true ? 'green' : bool === false ? 'red' : 'gray'}" style="font-size:10px">
        ${disp}
      </span>
    </div>`).join('');
}

function _budgetBar(pres) {
  if (!pres || !pres.presupuesto_soles) {
    return '<p style="color:var(--wa-text-3);font-size:12px">Sin datos de presupuesto.</p>';
  }
  const pct = pres.presupuesto_soles > 0
    ? Math.min(100, (pres.consumido_soles || 0) / pres.presupuesto_soles * 100) : 0;
  const cls = pct >= 90 ? 'over' : pct >= 70 ? 'warn' : '';
  return `
    <div class="wa-budget-bar-wrap">
      <div class="wa-budget-bar-label">
        <span>${_fmtS(pres.consumido_soles || 0)} / ${_fmtS(pres.presupuesto_soles)}</span>
        <span style="font-weight:700;color:var(--wa-text)">${pct.toFixed(1)}%</span>
      </div>
      <div class="wa-budget-bar"><div class="wa-budget-bar-fill ${cls}" style="width:${pct}%"></div></div>
      <div style="font-size:11px;color:var(--wa-text-4);margin-top:6px">
        ${_fmt(pres.mensajes_enviados)} mensajes · ${_fmt(pres.dias_con_envio)} jornadas
      </div>
    </div>`;
}

function _universoPieHtml(p) {
  return [
    ['Con WA', p.con_numero_wa, 'green'],
    ['Opt-out WA', p.opt_out_wa, 'red'],
    ['No Contactar', p.no_contactar, 'amber'],
  ].map(([label, n, color]) => _statRow(label, n, color)).join('');
}

function _statRow(label, value, color) {
  return `<div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--wa-border-2);font-size:12px">
    <span style="color:var(--wa-text-3)">${label}</span>
    <strong style="color:var(${color ? `--wa-${color}` : '--wa-text'})">${_fmt(value)}</strong>
  </div>`;
}

function _infoRow(label, value) {
  return `<div style="display:flex;gap:12px;padding:4px 0;font-size:12px">
    <span style="color:var(--wa-text-3);min-width:160px;flex-shrink:0">${label}</span>
    <span style="color:var(--wa-text)">${value !== null && value !== undefined ? value : '—'}</span>
  </div>`;
}

function _topErroresHtml(errores) {
  if (!errores || !errores.length) {
    return '<p style="color:var(--wa-text-3);font-size:12px">Sin errores registrados.</p>';
  }
  return `<table class="wa-table">
    <thead><tr><th>Código Meta</th><th>Ocurrencias</th></tr></thead>
    <tbody>${errores.map(e =>
      `<tr><td><code>${e.code}</code></td><td>${_fmt(e.n)}</td></tr>`
    ).join('')}</tbody>
  </table>`;
}

function _jornadasMotorNuevoHtml(jornadas) {
  return jornadas.map(j => `
    <div class="wa-jornada-row" onclick="WA.Views._showJornadaModal('${j.fecha}')"
         style="cursor:pointer;padding:10px 0;border-bottom:1px solid var(--wa-border-2);display:flex;justify-content:space-between;align-items:center">
      <div>
        <div style="font-size:12px;font-weight:600;color:var(--wa-text)">${_fmtDate(j.fecha + 'T00:00:00')}</div>
        <div style="font-size:11px;color:var(--wa-text-3)">Worker: ${j.worker_id || '—'}</div>
      </div>
      <div style="text-align:right">
        ${_chip(_lockEstadoLabel(j.estado), j.estado === 'completado' ? 'green' : 'amber')}
        ${j.enviados != null ? `<div style="font-size:11px;color:var(--wa-text-3);margin-top:4px">${_fmt(j.enviados)} enviados</div>` : ''}
      </div>
    </div>`).join('');
}

function _jornadasListHtml(dias) {
  return dias.map(d => `
    <div class="wa-jornada-row" onclick="WA.Views._showJornadaModal('${d.fecha}')"
         style="cursor:pointer;padding:10px 0;border-bottom:1px solid var(--wa-border-2);display:flex;justify-content:space-between;align-items:center">
      <div>
        <div style="font-size:12px;font-weight:600;color:var(--wa-text)">${_fmtDate(d.fecha + 'T00:00:00')}</div>
        <div style="font-size:11px;color:var(--wa-text-3)">Grupo ${d.grupo || '—'}</div>
      </div>
      <div style="text-align:right">
        ${_chip(_lockEstadoLabel(d.estado_ejecucion), d.estado_ejecucion === 'completado' ? 'green' : 'amber')}
        ${d.enviados != null ? `<div style="font-size:11px;color:var(--wa-text-3);margin-top:4px">${_fmt(d.enviados)} enviados</div>` : ''}
      </div>
    </div>`).join('');
}

function _lockEstadoLabel(estado) {
  return { completado: 'Completado', en_progreso: 'En progreso', en_curso: 'En progreso' }[estado] || (estado || '—');
}

function _calMensualDias(dias, anio, mes) {
  if (!dias.length) return '';
  // Pad initial empty cells (dia_semana 1=Mon…7=Sun)
  const firstDow = dias[0].dia_semana; // 1-7
  const pads = Array(firstDow - 1).fill('<div></div>').join('');
  return pads + dias.map(d => {
    const cls = [
      'wa-cal-dia',
      !d.laborable ? 'no-lab' : 'laborable',
      d.es_hoy ? 'hoy' : '',
      d.estado_ejecucion ? 'ejecutado' : '',
      d.feriado ? 'feriado' : '',
    ].filter(Boolean).join(' ');
    return `<div class="${cls}" data-fecha="${d.fecha}" ${d.estado_ejecucion ? 'data-ejecutado="1"' : ''}>
      <div class="wa-cal-dia-num">${new Date(d.fecha + 'T00:00:00').getDate()}</div>
      ${d.grupo ? `<div class="wa-cal-dia-grupo">${d.grupo}</div>` : ''}
      ${d.enviados != null ? `<div class="wa-cal-dia-enviados">${d.enviados}</div>` : ''}
      ${d.feriado ? `<div style="font-size:8px;color:var(--wa-text-4)">feriado</div>` : ''}
    </div>`;
  }).join('');
}

function _prospectoTabla(items) {
  if (!items.length) return '<p style="padding:16px;color:var(--wa-text-3);font-size:12px">Sin resultados.</p>';
  return `<table class="wa-table">
    <thead><tr>
      <th>Empresa</th><th>RUC</th><th>Contacto</th><th>Email</th>
      <th>Rubro</th><th>Grupo</th><th>Consent.</th>
      <th>Último WA</th><th>Estado</th>
    </tr></thead>
    <tbody>
      ${items.map(p => `
        <tr data-prospecto-id="${p.id}" style="cursor:pointer">
          <td><strong>${p.empresa || '—'}</strong></td>
          <td style="font-size:11px">${p.ruc || '—'}</td>
          <td style="font-size:11px">${p.contacto || '—'}</td>
          <td style="font-size:11px;max-width:120px;overflow:hidden;text-overflow:ellipsis">${p.email || '—'}</td>
          <td style="font-size:11px">${p.rubro || '—'}</td>
          <td>${p.grupo ? _chip(p.grupo, 'gray') : '—'}</td>
          <td>${_chip(_consentLabel(p.consentimiento), _consentColor(p.consentimiento))}</td>
          <td style="font-size:11px">${p.ultimo_wa ? _fmtDate(p.ultimo_wa) : '—'}</td>
          <td style="font-size:11px">${p.estado_comercial || '—'}</td>
        </tr>`).join('')}
    </tbody>
  </table>`;
}

function _suscriptorTabla(items) {
  if (!items.length) return '<p style="padding:16px;color:var(--wa-text-3);font-size:12px">Sin registros.</p>';
  const _estadoColor = {
    activo: 'green', en_evaluacion: 'blue', pendiente_verificacion: '',
    en_descanso: 'amber', pendiente_reactivacion: 'amber',
    inactivo: 'red', baja_voluntaria: 'red',
  };
  // OBJ 1: diferenciar PROSPECTO (sin op) vs CLIENTE (con op) para activos
  function _tipoBadge(s) {
    if (s.estado !== 'activo') return '';
    return s.operation_id
      ? '<span style="font-size:9px;background:#dcfce7;color:#15803d;padding:1px 4px;border-radius:3px;margin-left:4px">CLIENTE</span>'
      : '<span style="font-size:9px;background:#dbeafe;color:#1d4ed8;padding:1px 4px;border-radius:3px;margin-left:4px">PROSPECTO</span>';
  }
  return `<table class="wa-table">
    <thead><tr>
      <th>Nombre</th><th>Número</th><th>Estado</th>
      <th>Frecuencia</th><th>Verificado</th><th>Ciclo</th>
      <th>Vence</th><th>Enviados</th><th></th>
    </tr></thead>
    <tbody>
      ${items.map(s => `
        <tr>
          <td><strong>${s.nombre || '—'}</strong>${_tipoBadge(s)}
            <div style="font-size:10px;color:var(--wa-text-3)">${s.ruc || ''}</div></td>
          <td style="font-size:11px;font-family:monospace">${s.numero || '—'}</td>
          <td>${_chip((s.estado || '').replace(/_/g,' '), _estadoColor[s.estado] || '')}</td>
          <td style="font-size:11px">${s.frecuencia_label || '—'}</td>
          <td style="text-align:center">${s.otp_verificado ? '✅' : '⬜'}</td>
          <td style="text-align:center;font-size:11px">${s.ciclo_actual || 0}</td>
          <td style="font-size:11px">${s.ciclo_vence_en ? _fmtDate(s.ciclo_vence_en) : '—'}</td>
          <td style="text-align:center;font-size:11px">${s.total_enviados || 0}</td>
          <td><button class="btn-wa btn-wa-secondary btn-sm" onclick="WA.Views._verFichaSuscriptor(${s.id})">
            <i class="bi bi-eye"></i>
          </button></td>
        </tr>`).join('')}
    </tbody>
  </table>`;
}

// Legacy consent table (kept for backward compatibility)
function _suscripcionTabla(items) {
  if (!items.length) return '<p style="padding:16px;color:var(--wa-text-3);font-size:12px">Sin registros.</p>';
  return `<table class="wa-table">
    <thead><tr>
      <th>Empresa</th><th>Contacto</th><th>Número</th>
      <th>Estado</th><th>Fuente</th><th>Fecha</th><th>Canal</th>
    </tr></thead>
    <tbody>
      ${items.map(c => `
        <tr>
          <td><strong>${c.empresa || '—'}</strong></td>
          <td style="font-size:11px">${c.contacto || '—'}</td>
          <td style="font-size:11px;font-family:monospace">${c.numero || '—'}</td>
          <td>${_chip(_consentLabel(c.estado), _consentColor(c.estado))}</td>
          <td style="font-size:11px">${c.fuente || '—'}</td>
          <td style="font-size:11px">${c.fecha_aceptacion ? _fmtDate(c.fecha_aceptacion) : '—'}</td>
          <td style="font-size:11px">${c.canal || '—'}</td>
        </tr>`).join('')}
    </tbody>
  </table>`;
}

function _mecanismosHtml(mecan) {
  return Object.entries(mecan).map(([key, m]) => {
    const isActive = m.estado === 'activo' || m.estado === 'disponible';
    return `<div style="display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px solid var(--wa-border-2)">
      <div>
        <div style="font-size:12px;color:var(--wa-text)">${key.replace(/_/g,' ')}</div>
        <div style="font-size:10px;color:var(--wa-text-4)">${m.descripcion || ''}</div>
      </div>
      ${_chip(m.estado.replace(/_/g,' '), isActive ? 'green' : 'amber')}
    </div>`;
  }).join('');
}

/* Config form helpers */
function _cfgFieldsHtml(cfg, histItems, editable) {
  const defs = {
    // ── Motor comercial ────────────────────────────────────
    volumen_inicial:             ['Volumen inicial diario', 'number', 'Mensajes a enviar por jornada'],
    capacidad_diaria_max:        ['Capacidad diaria máxima', 'number', 'Tope absoluto por jornada'],
    frecuencia_min_dias:         ['Frecuencia mínima (días)', 'number', 'Mínimo días entre contactos al mismo número'],
    max_contactos_sin_respuesta: ['Máx. intentos sin respuesta', 'number', 'Intentos antes de activar período de descanso'],
    descanso_dias:               ['Días de descanso', 'number', 'Pausa automática tras superar máx. intentos'],
    dias_operativos:             ['Días operativos', 'text', 'Días activos: 1=Lun … 5=Vie (ej: 1,2,3,4,5)'],
    ventana_inicio:              ['Ventana de envío — inicio', 'text', 'Hora de inicio HH:MM (ej: 09:30)'],
    ventana_fin:                 ['Ventana de envío — fin', 'text', 'Hora de cierre HH:MM (ej: 17:30)'],
    presupuesto_mensual_soles:   ['Presupuesto mensual (S/)', 'number', 'Total asignado al período en soles'],
    tarifa_referencia_usd:       ['Tarifa Meta API (USD/msg)', 'number', 'Tarifa de referencia Meta para Perú'],
    tipo_cambio_presupuesto:     ['Tipo de cambio presupuestal', 'number', 'T/C USD→PEN usado para calcular costo'],
    // ── Suscriptores Fase 3B ───────────────────────────────
    periodo_inicial_dias:            ['Ciclo inicial — PROSPECTO (días)', 'number', 'Duración del ciclo para suscriptor sin operación (OBJ1)'],
    periodo_evaluacion_dias:         ['Ciclo cliente — CLIENTE (días)', 'number', 'Duración del ciclo para suscriptor con operación vinculada'],
    periodo_descanso_suscriptor_dias:['Descanso post-ciclo (días)', 'number', 'Días de descanso obligatorio tras concluir ciclo sin renovación'],
    renovacion_operacion_dias:       ['Ventana de renovación (días)', 'number', 'Días antes del vencimiento para buscar nueva operación (R4)'],
    max_reactivaciones:              ['Máx. reactivaciones', 'number', 'Ciclos de reactivación permitidos por suscriptor'],
    frecuencias_disponibles:         ['Frecuencias disponibles', 'text', 'CSV: diario,tres_veces_semana,semanal,quincenal,mensual'],
  };
  const rows = Object.entries(defs).map(([key, [label, type, hint]]) => {
    const item = cfg[key];
    const val = item && item.valor !== undefined ? item.valor : '';
    const hist = histItems.find(h => h.clave === key);
    const modBy = hist && hist.modificado_por ? hist.modificado_por : '—';
    const modAt = hist && hist.actualizado_en ? _fmtDate(hist.actualizado_en) : '—';
    return `<div class="wa-config-row wa-config-row-edit">
      <div class="wa-config-info">
        <div class="wa-config-key">${key}</div>
        <div class="wa-config-desc">${label} <span style="color:var(--wa-text-4)">${hint}</span></div>
        <div style="font-size:10px;color:var(--wa-text-4)">Modificado: ${modAt} · por ${modBy}</div>
      </div>
      ${editable
        ? `<input class="wa-input wa-config-input" type="${type}"
                  data-cfg-key="${key}"
                  data-cfg-label="${label}"
                  data-cfg-original="${val}"
                  value="${val}"
                  style="width:120px;text-align:right">`
        : `<span class="wa-chip wa-chip-gray" style="font-size:11px">${val !== '' ? val : '—'}</span>`
      }
    </div>`;
  });
  // Costo por mensaje — siempre de solo lectura (derivado: tarifa × T/C)
  const tarifa = (cfg.tarifa_referencia_usd && cfg.tarifa_referencia_usd.valor) || 0.0703;
  const tc     = (cfg.tipo_cambio_presupuesto && cfg.tipo_cambio_presupuesto.valor) || 3.75;
  const costoD = (tarifa * tc).toFixed(4);
  rows.push(`<div class="wa-config-row wa-config-row-edit">
    <div class="wa-config-info">
      <div class="wa-config-key">costo_por_mensaje</div>
      <div class="wa-config-desc">Costo por mensaje (S/) <span style="color:var(--wa-text-4)">Derivado: tarifa × T/C — solo lectura</span></div>
      <div style="font-size:10px;color:var(--wa-text-4)">${tarifa} USD × ${tc} = S/ ${costoD}</div>
    </div>
    <span class="wa-chip wa-chip-blue" style="font-size:11px">S/ ${costoD}</span>
  </div>`);
  return rows.join('');
}

function _capacidadHtml(cfg) {
  const vol    = (cfg.volumen_inicial && cfg.volumen_inicial.valor) || 0;
  const capMax = (cfg.capacidad_diaria_max && cfg.capacidad_diaria_max.valor) || 300;
  const pres   = (cfg.presupuesto_mensual_soles && cfg.presupuesto_mensual_soles.valor) || 0;
  const costo  = (cfg.costo_por_mensaje && cfg.costo_por_mensaje.valor) || 0;
  const capPres= costo > 0 && pres > 0 ? Math.floor(pres / costo / 20) : 0;
  return [
    ['Volumen deseado', vol + ' msgs/día'],
    ['Cap. máxima configurada', capMax + ' msgs/día'],
    ['Cap. presupuestaria', capPres + ' msgs/día (20 días)'],
    ['Ventana inicio', cfg.ventana_inicio ? cfg.ventana_inicio.valor : '—'],
    ['Ventana fin', cfg.ventana_fin ? cfg.ventana_fin.valor : '—'],
  ].map(([k, v]) => _infoRow(k, v)).join('');
}

function _historialHtml(items) {
  const changed = items.filter(h => h.modificado_por && h.modificado_por !== 'sistema');
  if (!changed.length) {
    return '<p style="font-size:11px;color:var(--wa-text-3)">Sin cambios registrados.</p>';
  }
  return changed.slice(0, 8).map(h => `
    <div style="padding:6px 0;border-bottom:1px solid var(--wa-border-2)">
      <div style="display:flex;justify-content:space-between;font-size:11px">
        <strong style="color:var(--wa-text)">${h.clave}</strong>
        <span style="color:var(--wa-text-4)">${_fmtDate(h.actualizado_en)}</span>
      </div>
      <div style="font-size:10px;color:var(--wa-text-3)">
        ${h.valor_anterior !== null ? h.valor_anterior : '—'} → <strong>${h.valor_actual}</strong>
        · ${h.modificado_por || '—'}
      </div>
    </div>`).join('');
}

function _fichaRow(label, value) {
  if (value === undefined || value === null || value === '') return '';
  return `<div class="wa-ficha-row">
    <span class="wa-ficha-label">${label}</span>
    <span class="wa-ficha-value">${value}</span>
  </div>`;
}

function _consentLabel(estado) {
  const map = {
    autorizado: 'Autorizado', pendiente: 'Pendiente',
    revocado: 'Revocado', sin_autorizacion: 'Sin autorización',
  };
  return map[estado] || (estado || 'Sin autorización');
}
function _consentColor(estado) {
  const map = { autorizado: 'green', pendiente: 'amber', revocado: 'red', sin_autorizacion: 'gray' };
  return map[estado] || 'gray';
}

function _periodoHtml(p) {
  if (!p) return '';
  return `<div style="margin-bottom:14px">
    <div style="font-size:12px;font-weight:700;color:var(--wa-text);margin-bottom:6px">${p.periodo || '—'}</div>
    ${_budgetBar(p)}
  </div>`;
}

function _healthItem(icon, label, value, state) {
  return `<div class="wa-health-item wa-health-${state}">
    <div class="wa-health-icon"><i class="bi ${icon}"></i></div>
    <div>
      <div class="wa-health-label">${label}</div>
      <div class="wa-health-value">${value}</div>
    </div>
  </div>`;
}

/* ════════════════════════════════════════════════════════
   BOOTSTRAP
   ════════════════════════════════════════════════════════ */
document.addEventListener('DOMContentLoaded', async function () {
  const appEl = document.getElementById('wa-app');
  if (!appEl) return;

  window._WA_MARKETING_ON = appEl.dataset.marketingOn !== 'false';

  // Inicializar chip de estado multi-factor
  StatusChip.refresh();

  // Inicializar pausa desde config
  const cfgInit = await API.config_wa().catch(() => null);
  const pausaInit = cfgInit && cfgInit.ok && cfgInit.config
    && cfgInit.config.pausa_activa && cfgInit.config.pausa_activa.valor === true;
  Pause.init(!!pausaInit);

  Router.init();

  // Polling cada 60s
  setInterval(() => {
    StatusChip.refresh();
    if (Router._current === 'resumen') Views.resumen();
  }, 60000);
});

/* Exponer globalmente */
window.WA = { Router, API, Views, Pause, StatusChip, SidePanel, Modal };

}(window));
