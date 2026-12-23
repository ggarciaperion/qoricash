/**
 * QORICASH — CENTRO DE CAMPAÑAS WA
 * Fase 3 · feature/wa-fase3-centro-campanas
 *
 * Módulo global: WA
 *   WA.Router   — navegación entre vistas
 *   WA.API      — capa HTTP a /wa-prospectos/api/dashboard/*
 *   WA.Views.*  — renderizadores de cada pestaña
 *   WA.Pause    — control de pausa comercial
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

/* ════════════════════════════════════════════════════════
   API LAYER
   ════════════════════════════════════════════════════════ */
const WA_API_BASE = '/wa-prospectos/api/dashboard';
const WA_CFG_BASE = '/wa-prospectos/api/comercial';

const API = {
  async _get(url) {
    try {
      const r = await fetch(url, {
        headers: _headers(), credentials: 'same-origin',
      });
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
  resumen()      { return this._get(`${WA_API_BASE}/resumen`); },
  jornadas()     { return this._get(`${WA_API_BASE}/campanas`); },
  calendario()   { return this._get(`${WA_API_BASE}/calendario`); },
  prospectos()   { return this._get(`${WA_API_BASE}/prospectos`); },
  suscripciones(){ return this._get(`${WA_API_BASE}/suscripciones`); },
  presupuesto()  { return this._get(`${WA_API_BASE}/presupuesto`); },
  conversiones() { return this._get(`${WA_API_BASE}/conversiones`); },
  configuracion(){ return this._get(`${WA_API_BASE}/configuracion`); },
  salud()        { return this._get(`${WA_API_BASE}/salud`); },
  config_wa()    { return this._get(`${WA_CFG_BASE}/config`); },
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
   PAUSE CONTROL
   ════════════════════════════════════════════════════════ */
const Pause = {
  _paused: false,
  _loading: false,

  init(paused) {
    this._paused = paused;
    this._render();
    const btn = $('#wa-btn-pause');
    if (btn) btn.addEventListener('click', () => this.toggle());
  },

  _render() {
    const chip = $('#wa-status-chip');
    const btn  = $('#wa-btn-pause');
    const marketingOn = (window._WA_MARKETING_ON !== false);

    if (chip) {
      if (!marketingOn) {
        chip.className = 'wa-status-chip off';
        chip.innerHTML = '<span class="wa-dot"></span>WA_MARKETING_ENABLED=false';
      } else if (this._paused) {
        chip.className = 'wa-status-chip paused';
        chip.innerHTML = '<span class="wa-dot pulse"></span>Pausado';
      } else {
        chip.className = 'wa-status-chip';
        chip.innerHTML = '<span class="wa-dot pulse"></span>Activo';
      }
    }
    if (btn) {
      if (!marketingOn) { btn.style.display = 'none'; return; }
      btn.disabled = this._loading;
      btn.innerHTML = this._paused
        ? '<i class="bi bi-play-fill"></i> Reanudar'
        : '<i class="bi bi-pause-fill"></i> Pausar';
      btn.className = this._paused
        ? 'btn-wa btn-wa-primary'
        : 'btn-wa btn-wa-secondary';
    }
  },

  async toggle() {
    if (this._loading) return;
    this._loading = true;
    this._render();
    const newVal = !this._paused;
    const r = await API.set_config('pausa_activa', newVal ? 'true' : 'false');
    if (r && r.ok !== false) {
      this._paused = newVal;
    }
    this._loading = false;
    this._render();
  },
};

/* ════════════════════════════════════════════════════════
   VIEWS
   ════════════════════════════════════════════════════════ */
const Views = {

  /* ── 1. RESUMEN ── */
  async resumen() {
    const el = $('#wav-resumen');
    el.innerHTML = _loadingSkeleton();
    const d = await API.resumen();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const p = d.prospectos || {};
    const lock = d.ejecucion_hoy || {};
    const pres = d.presupuesto_mes || {};

    // Update pause state from live data
    const cfg = await API.config_wa().catch(() => null);
    if (cfg && cfg.ok && cfg.config && cfg.config.pausa_activa) {
      Pause._paused = cfg.config.pausa_activa.valor === true;
      Pause._render();
    }

    el.innerHTML = `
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
            <div class="wa-panel-header">
              <span class="wa-panel-title">Presupuesto del Mes</span>
            </div>
            <div class="wa-panel-body">
              ${_budgetBar(pres)}
            </div>
          </div>
        </div>

        <div class="wa-resumen-side">
          <div class="wa-panel">
            <div class="wa-panel-header">
              <span class="wa-panel-title">Estado del Motor</span>
            </div>
            <div class="wa-panel-body">
              ${_motorEstadoHtml(d)}
            </div>
          </div>

          <div class="wa-panel">
            <div class="wa-panel-header">
              <span class="wa-panel-title">Universo WA</span>
            </div>
            <div class="wa-panel-body">
              ${_universoPieHtml(p)}
            </div>
          </div>
        </div>
      </div>`;
  },

  /* ── 2. JORNADAS ── */
  async jornadas() {
    const el = $('#wav-jornadas');
    el.innerHTML = _loadingSkeleton();
    const d = await API.jornadas();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const t = d.totales || {};
    el.innerHTML = `
      <div class="wa-kpi-grid" style="margin-bottom:16px">
        ${_kpi('Total Registros', _fmt(t.total), '', '')}
        ${_kpi('Enviados', _fmt(t.enviados), '', 'green')}
        ${_kpi('Fallidos', _fmt(t.fallidos), '', 'red')}
        ${_kpi('Tasa Éxito', _fmt(d.tasa_exito, 1) + '%', '', d.tasa_exito >= 90 ? 'green' : 'amber')}
      </div>
      <div class="wa-panel">
        <div class="wa-panel-header">
          <span class="wa-panel-title">Métricas de Campañas WA</span>
          <span style="font-size:11px;color:var(--wa-text-4)">${d.nota || ''}</span>
        </div>
        <div class="wa-panel-body">
          ${_topErroresHtml(d.top_errores_meta)}
        </div>
      </div>`;
  },

  /* ── 3. CALENDARIO ── */
  async calendario() {
    const el = $('#wav-calendario');
    el.innerHTML = _loadingSkeleton();
    const d = await API.calendario();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    el.innerHTML = `
      <div class="wa-panel">
        <div class="wa-panel-header">
          <span class="wa-panel-title">Próximos 14 Días</span>
          <span style="font-size:11px;color:var(--wa-text-4)">Grupos A-E · Mon-Fri</span>
        </div>
        <div class="wa-panel-body">
          <div class="wa-cal-grid">${(d.dias || []).map(_calDay).join('')}</div>
        </div>
      </div>`;
  },

  /* ── 4. PROSPECTOS ── */
  async prospectos() {
    const el = $('#wav-prospectos');
    el.innerHTML = _loadingSkeleton();
    const d = await API.prospectos();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const v = d.validacion_wa || {};
    const g = d.grupos_asignados || {};
    const e = d.exclusiones || {};
    el.innerHTML = `
      <div class="wa-kpi-grid">
        ${_kpi('Total', _fmt(d.total), 'prospectos WA', '')}
        ${_kpi('Con WhatsApp', _fmt(v.con_wa), 'validado', 'green')}
        ${_kpi('Sin WhatsApp', _fmt(v.sin_wa), 'descartados', 'red')}
        ${_kpi('Sin Historial', _fmt(v.sin_historial), 'pendientes', 'amber')}
      </div>
      <div class="wa-resumen-layout">
        <div class="wa-resumen-main">
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Distribución por Grupo</span></div>
            <div class="wa-panel-body">
              ${_gruposHtml(g)}
            </div>
          </div>
        </div>
        <div class="wa-resumen-side">
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Exclusiones</span></div>
            <div class="wa-panel-body">
              <div style="display:flex;flex-direction:column;gap:8px">
                ${_statRow('Opt-out WA', e.opt_out_wa)}
                ${_statRow('No Contactar', e.no_contactar)}
              </div>
              ${d.nota_fase2 ? `<p style="font-size:11px;color:var(--wa-text-4);margin-top:12px">${d.nota_fase2}</p>` : ''}
            </div>
          </div>
        </div>
      </div>`;
  },

  /* ── 5. SUSCRIPCIONES ── */
  async suscripciones() {
    const el = $('#wav-suscripciones');
    el.innerHTML = _loadingSkeleton();
    const d = await API.suscripciones();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const dist = d.distribucion || {};
    const componentes = d.estado_componentes || {};
    el.innerHTML = `
      <div class="wa-kpi-grid">
        ${_kpi('Total Registros', _fmt(d.total), 'consentimientos', '')}
        ${_kpi('Autorizados', _fmt(dist.autorizado), '', 'green')}
        ${_kpi('Revocados', _fmt(dist.revocado), '', 'red')}
        ${_kpi('Pendientes', _fmt(dist.pendiente), '', 'amber')}
      </div>
      <div class="wa-resumen-layout">
        <div class="wa-resumen-main">
          <div class="wa-panel">
            <div class="wa-panel-header">
              <span class="wa-panel-title">Canales de Suscripción</span>
            </div>
            <div class="wa-panel-body">
              ${_canalesHtml(d.canales_activos || [], componentes)}
            </div>
          </div>
        </div>
        <div class="wa-resumen-side">
          <div class="wa-panel">
            <div class="wa-panel-header"><span class="wa-panel-title">Distribución</span></div>
            <div class="wa-panel-body">
              ${Object.entries(dist).map(([k, v]) =>
                _statRow(k.charAt(0).toUpperCase() + k.slice(1), v)
              ).join('')}
            </div>
          </div>
        </div>
      </div>`;
  },

  /* ── 6. PRESUPUESTO ── */
  async presupuesto() {
    const el = $('#wav-presupuesto');
    el.innerHTML = _loadingSkeleton();
    const d = await API.presupuesto();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    el.innerHTML = `
      <div class="wa-kpi-grid">
        ${_kpi('Costo por Mensaje', _fmtS(d.costo_por_mensaje_soles), 'estimado', '')}
        ${_kpi('Cap. Diaria Máx', _fmt(d.capacidad_diaria_max), 'mensajes/día', '')}
        ${_kpi('Costo Mes Teórico', _fmtS(d.costo_mes_teorico_soles), '20 días hábiles', 'amber')}
        ${_kpi('Mensajes/Mes Teórico', _fmt(d.mensajes_mes_teorico), '', '')}
      </div>
      <div class="wa-panel">
        <div class="wa-panel-header"><span class="wa-panel-title">Historial 3 Meses</span></div>
        <div class="wa-panel-body">
          ${(d.periodos || []).map(_periodoHtml).join('')}
        </div>
      </div>`;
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

  /* ── 8. CONFIGURACIÓN ── */
  async configuracion() {
    const el = $('#wav-configuracion');
    el.innerHTML = _loadingSkeleton();
    const d = await API.configuracion();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const cfg = d.configuracion || {};
    const rows = _cfgRows(cfg);
    el.innerHTML = `
      <div class="wa-alert wa-alert-info">
        <i class="bi bi-info-circle-fill"></i>
        <span>Configuración de solo lectura. Editar desde <strong>Configuración Comercial WA</strong> en el CRM (rol Master).</span>
      </div>
      <div class="wa-panel">
        <div class="wa-panel-header"><span class="wa-panel-title">Parámetros Vigentes</span></div>
        <div class="wa-panel-body-sm">${rows}</div>
      </div>`;
  },

  /* ── 9. SALUD ── */
  async salud() {
    const el = $('#wav-salud');
    el.innerHTML = _loadingSkeleton();
    const d = await API.salud();
    if (!d || !d.ok) { el.innerHTML = _errHtml(); return; }

    const tc = d.tipo_cambio || {};
    el.innerHTML = `
      <div class="wa-health-grid">
        ${_healthItem('bi-toggle-on', 'Motor WA', d.marketing_activo ? 'Activo' : 'DESACTIVADO', d.marketing_activo ? 'ok' : 'err')}
        ${_healthItem('bi-currency-exchange', 'Tipo de Cambio', tc.info || '—', tc.disponible ? 'ok' : 'err')}
        ${_healthItem('bi-key-fill', 'SYNC_API_KEY', d.sync_key_configurada ? 'Configurada' : 'NO CONFIGURADA', d.sync_key_configurada ? 'ok' : 'warn')}
        ${_healthItem('bi-bookmark-x', 'Reservas Huérfanas', _fmt(d.reservas_huerfanas), d.reservas_huerfanas > 0 ? 'warn' : 'ok')}
      </div>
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
   SUB-RENDERERS (helpers de las vistas)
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
  const map = { completado:'✓', en_curso:'▶', sin_ejecucion:'·' };
  return map[estado] || (estado || '·');
}

function _budgetBar(pres) {
  if (!pres || !pres.presupuesto_soles) {
    return '<p style="color:var(--wa-text-3);font-size:12px">Sin datos de presupuesto.</p>';
  }
  const pct = pres.presupuesto_soles > 0
    ? Math.min(100, (pres.consumido_soles || 0) / pres.presupuesto_soles * 100)
    : 0;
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

function _motorEstadoHtml(d) {
  const items = [
    ['Marketing WA', d.marketing_activo, d.marketing_activo ? 'ok' : 'err'],
    ['Día laborable', d.es_dia_laborable, d.es_dia_laborable ? 'ok' : 'gray'],
    ['Grupo hoy', d.grupo_hoy || '—', d.grupo_hoy ? 'ok' : 'gray'],
  ];
  return items.map(([label, val, type]) => `
    <div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--wa-border-2)">
      <span style="font-size:12px;color:var(--wa-text-3)">${label}</span>
      <span class="wa-chip wa-chip-${type}">${typeof val === 'boolean' ? (val ? 'Sí' : 'No') : val}</span>
    </div>`).join('');
}

function _universoPieHtml(p) {
  const items = [
    ['Con WA', p.con_numero_wa, 'green'],
    ['Sin WA', p.opt_out_wa, 'red'],
    ['No Contactar', p.no_contactar, 'amber'],
  ];
  return items.map(([label, n, color]) => _statRow(label, n, color)).join('');
}

function _statRow(label, value, color) {
  return `<div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--wa-border-2);font-size:12px">
    <span style="color:var(--wa-text-3)">${label}</span>
    <strong style="color:var(${color ? `--wa-${color}` : '--wa-text'})">${_fmt(value)}</strong>
  </div>`;
}

function _infoRow(label, value) {
  return `<div style="display:flex;gap:12px">
    <span style="color:var(--wa-text-3);min-width:160px;flex-shrink:0">${label}</span>
    <code style="color:var(--wa-text)">${value}</code>
  </div>`;
}

function _gruposHtml(g) {
  const total = Object.values(g).reduce((a, b) => a + (b || 0), 0);
  return ['A','B','C','D','E'].map(grp => {
    const n = g[grp] || 0;
    const pct = total > 0 ? (n / total * 100) : 0;
    return `<div style="margin-bottom:10px">
      <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--wa-text-3);margin-bottom:3px">
        <span>Grupo <strong style="color:var(--wa-q)">${grp}</strong></span>
        <span>${_fmt(n)} (${pct.toFixed(0)}%)</span>
      </div>
      <div class="wa-budget-bar"><div class="wa-budget-bar-fill" style="width:${pct}%"></div></div>
    </div>`;
  }).join('');
}

function _canalesHtml(canales, componentes) {
  const nombres = {
    chatbot_wa: 'Chatbot WhatsApp',
    web_form: 'Formulario Web',
    email_confirmacion: 'Email (double opt-in)',
    registro_cliente: 'Registro de Cliente',
  };
  return canales.map(c => {
    const estado = componentes[c] || 'desconocido';
    const isActive = estado === 'activo';
    const chip = isActive ? 'green' : (estado.includes('preparado') ? 'amber' : 'gray');
    return `<div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--wa-border-2);font-size:12px">
      <span style="color:var(--wa-text)">${nombres[c] || c}</span>
      <span class="wa-chip wa-chip-${chip}">${estado.replace(/_/g,' ')}</span>
    </div>`;
  }).join('');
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

function _calDay(dia) {
  const isHoy = dia.fecha === new Date().toISOString().split('T')[0];
  let cls = 'wa-cal-day';
  if (dia.feriado || !dia.laborable) cls += ' no-lab';
  else { cls += ' laborable'; if (dia.estado_ejecucion) cls += ' ejecutado'; }
  if (isHoy) cls += ' hoy';
  const fecha = new Date(dia.fecha + 'T00:00:00').getDate();
  const diaSem = new Date(dia.fecha + 'T00:00:00').toLocaleDateString('es-PE', { weekday: 'short' });
  return `<div class="${cls}">
    <div style="font-size:9px;color:var(--wa-text-4);margin-bottom:2px">${diaSem}</div>
    <div class="wa-cal-day-fecha">${fecha}</div>
    ${dia.grupo ? `<div class="wa-cal-day-grupo">${dia.grupo}</div>` : ''}
    ${dia.enviados ? `<div class="wa-cal-day-enviados">${_fmt(dia.enviados)}</div>` : ''}
    ${dia.feriado ? `<div style="font-size:9px;color:var(--wa-text-4)">feriado</div>` : ''}
  </div>`;
}

function _periodoHtml(p) {
  if (!p) return '';
  return `<div style="margin-bottom:14px">
    <div style="font-size:12px;font-weight:700;color:var(--wa-text);margin-bottom:6px">${p.periodo || '—'}</div>
    ${_budgetBar(p)}
  </div>`;
}

function _cfgRows(cfg) {
  const labels = {
    capacidad_diaria_max:        'Capacidad diaria máx.',
    volumen_inicial:             'Volumen inicial',
    frecuencia_min_dias:         'Frecuencia mínima (días)',
    max_contactos_sin_respuesta: 'Máx. contactos sin respuesta',
    descanso_dias:               'Días de descanso',
    dias_operativos:             'Días operativos',
    ventana_inicio:              'Ventana inicio',
    ventana_fin:                 'Ventana fin',
    presupuesto_mensual_soles:   'Presupuesto mensual (S/)',
    tarifa_referencia_usd:       'Tarifa referencia (USD)',
    costo_por_mensaje:           'Costo por mensaje (S/)',
    pausa_activa:                'Pausa activa',
    wa_marketing_enabled:        'WA_MARKETING_ENABLED',
  };
  return Object.entries(cfg).map(([k, v]) => {
    if (v === null || v === undefined) return '';
    const label = labels[k] || k;
    const valStr = typeof v === 'boolean' ? (v ? '✓ true' : '✗ false') : String(v);
    const isBool = typeof v === 'boolean';
    const chipType = isBool ? (v ? 'green' : 'red') : 'gray';
    return `<div class="wa-config-row">
      <div>
        <div class="wa-config-key">${k}</div>
        <div class="wa-config-desc">${label}</div>
      </div>
      <div></div>
      <span class="wa-chip wa-chip-${chipType}" style="font-size:11px">${valStr}</span>
    </div>`;
  }).join('');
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

  // Leer marketing_on del dataset
  window._WA_MARKETING_ON = appEl.dataset.marketingOn !== 'false';

  // Inicializar pausa desde config
  const cfgInit = await API.config_wa().catch(() => null);
  const pausaInit = cfgInit && cfgInit.ok && cfgInit.config
    && cfgInit.config.pausa_activa && cfgInit.config.pausa_activa.valor === true;
  Pause.init(!!pausaInit);

  Router.init();

  // Polling de resumen cada 60s cuando en vista resumen
  setInterval(() => {
    if (Router._current === 'resumen') Views.resumen();
  }, 60000);
});

/* Exponer globalmente para acceso desde href="#" */
window.WA = { Router, API, Views, Pause };

}(window));
