/**
 * QORICASH — CENTRO DE CAMPAÑAS EMAIL
 * Lógica de UI — Fase 14C
 *
 * Dependencia: campanas-api.js (window.CCAPI)
 * Namespace:   window.CC
 *
 * Notas semánticas (Obj 3):
 *  - "Gmail aceptó el mensaje" ≠ "entrega en bandeja" (corrección del prototipo)
 *  - Se evita: relay, payload, heartbeat, SMTP en texto ejecutivo visible
 *  - Detalles técnicos disponibles via tooltip [data-cc-tip]
 */

'use strict';

(function (window) {

/* ══════════════════════════════════════════════════════════
   UTILS
   ══════════════════════════════════════════════════════════ */
const CCUtils = {
  /** Formato numérico peruano */
  num: n => (Number.isFinite(n) ? n.toLocaleString('es-PE') : '—'),
  /** Porcentaje con 1 decimal */
  pct: (n, total) => (total > 0 ? `${((n / total) * 100).toFixed(1)}%` : '—'),
  /** Número a porcentaje entero */
  pctInt: (n, total) => (total > 0 ? Math.round((n / total) * 100) : 0),
  /** Escapa HTML */
  esc: s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
  /** Obtiene elemento por id */
  el: id => document.getElementById(id),
  /** Setea textContent */
  set: (id, v) => { const e = document.getElementById(id); if (e) e.textContent = v; },
  /** Setea innerHTML */
  html: (id, v) => { const e = document.getElementById(id); if (e) e.innerHTML = v; },
  /** Barra de progreso HTML */
  pbar: (pct, cls) => `<div class="cc-pbar"><div class="cc-pbar-fill ${cls||''}" style="width:${Math.min(pct,100)}%"></div></div>`,
  /** Punto de estado */
  dot: st => {
    const cls = {saludable:'dot-green',ok:'dot-green',activo:'dot-green',alerta:'dot-amber',warn:'dot-amber',error:'dot-red',riesgo_elevado:'dot-red',suspendida:'dot-red'}[st] || 'dot-gray';
    return `<span class="cc-dot ${cls}"></span>`;
  },
  /** Badge de nivel */
  levelBadge: nivel => {
    const map = {saludable:['badge-green','Saludable'],observacion:['badge-amber','Observación'],riesgo_elevado:['badge-red','Riesgo elevado'],suspendida:['badge-red','Suspendida'],sin_datos:['badge-gray','Sin datos']};
    const [cls,lbl] = map[nivel] || ['badge-gray', nivel];
    return `<span class="cc-badge ${cls}">${lbl}</span>`;
  },
};

/* ══════════════════════════════════════════════════════════
   ESTADOS DE CARGA
   ══════════════════════════════════════════════════════════ */
const CCState = {
  loading: (el, msg) => {
    if (!el) return;
    el.innerHTML = `<div class="cc-state"><div class="cc-spinner"></div><div class="cc-state-title">${msg||'Cargando...'}</div></div>`;
  },
  error: (el, path, retryFn) => {
    if (!el) return;
    const btnId = `cc-retry-${Date.now()}`;
    el.innerHTML = `<div class="cc-state">
      <div class="cc-state-icon"><i class="bi bi-exclamation-circle" style="color:var(--cc-amber)"></i></div>
      <div class="cc-state-title">Error de conexión</div>
      <div class="cc-state-sub">No se pudo obtener los datos del servidor (${CCUtils.esc(path)}).</div>
      ${retryFn ? `<button class="cc-state-btn" id="${btnId}"><i class="bi bi-arrow-clockwise"></i> Reintentar</button>` : ''}
    </div>`;
    if (retryFn) { const b = document.getElementById(btnId); if (b) b.onclick = retryFn; }
  },
  empty: (el, msg) => {
    if (!el) return;
    el.innerHTML = `<div class="cc-state">
      <div class="cc-state-icon"><i class="bi bi-inbox" style="color:var(--cc-text-4)"></i></div>
      <div class="cc-state-title">Sin datos</div>
      <div class="cc-state-sub">${msg||'No hay información disponible para este período.'}</div>
    </div>`;
  },
  noperm: (el) => {
    if (!el) return;
    el.innerHTML = `<div class="cc-state">
      <div class="cc-state-icon"><i class="bi bi-lock" style="color:var(--cc-text-3)"></i></div>
      <div class="cc-state-title">Permiso insuficiente</div>
      <div class="cc-state-sub">Tu rol no tiene acceso a esta sección.</div>
    </div>`;
  },
  stale: (el, updatedAt) => {
    const banner = `<div class="cc-stale-banner"><i class="bi bi-clock-history"></i>Datos posiblemente desactualizados${updatedAt ? ` — última actualización ${updatedAt}` : ''}.</div>`;
    if (el) el.insertAdjacentHTML('afterbegin', banner);
  },
  partial: (el) => {
    const banner = `<div class="cc-partial-banner"><i class="bi bi-info-circle"></i>Datos parciales — puede faltar información de algunos servicios.</div>`;
    if (el) el.insertAdjacentHTML('afterbegin', banner);
  },

  /** Aplica banners de estado sobre contenido ya renderizado */
  applyBanners(result, el) {
    if (result.state === 'stale')   this.stale(el, result.data && result.data.updated_at);
    if (result.state === 'partial') this.partial(el);
  },
};

/* ══════════════════════════════════════════════════════════
   ROUTER (tab switching)
   ══════════════════════════════════════════════════════════ */
const CCRouter = {
  current: 'resumen',
  _loaded: {},

  init() {
    document.querySelectorAll('[data-cc-nav]').forEach(btn => {
      btn.addEventListener('click', () => CCRouter.go(btn.dataset.ccNav));
    });
    CCRouter.go(CCRouter.current);
  },

  go(view) {
    CCRouter.current = view;
    document.querySelectorAll('[data-cc-nav]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.ccNav === view);
      if (btn.dataset.ccNav === view) btn.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' });
    });
    document.querySelectorAll('.cc-view').forEach(el => {
      el.classList.toggle('active', el.id === `ccv-${view}`);
    });
    if (!CCRouter._loaded[view]) {
      CCRouter._loaded[view] = true;
      const fn = CCViews[view];
      if (fn) fn();
    }
  },

  /** Fuerza re-carga de una vista (útil tras mutación de datos) */
  reload(view) {
    delete CCRouter._loaded[view];
    if (CCRouter.current === view) CCRouter.go(view);
  },
};

/* ══════════════════════════════════════════════════════════
   TOAST
   ══════════════════════════════════════════════════════════ */
const CCToast = {
  show(msg, type, ms) {
    const wrap = CCUtils.el('cc-toast');
    if (!wrap) return;
    const item = document.createElement('div');
    item.className = `cc-toast-item${type === 'err' ? ' toast-err' : type === 'ok' ? ' toast-ok' : ''}`;
    item.innerHTML = `<i class="bi bi-${type==='err'?'exclamation-circle':type==='ok'?'check-circle':'info-circle'}"></i>${CCUtils.esc(msg)}`;
    wrap.appendChild(item);
    setTimeout(() => item.remove(), ms || 3500);
  },
};

/* ══════════════════════════════════════════════════════════
   CONFIRM MODAL
   ══════════════════════════════════════════════════════════ */
const CCConfirm = {
  show(title, body, onConfirm) {
    const overlay = CCUtils.el('cc-modal-confirm');
    if (!overlay) return;
    CCUtils.html('cc-confirm-title', title);
    CCUtils.html('cc-confirm-body', body);
    overlay.classList.add('open');
    const btnOk  = CCUtils.el('cc-confirm-ok');
    const btnCan = CCUtils.el('cc-confirm-cancel');
    const close  = () => overlay.classList.remove('open');
    if (btnOk)  btnOk.onclick  = () => { close(); onConfirm(); };
    if (btnCan) btnCan.onclick = close;
    overlay.onclick = e => { if (e.target === overlay) close(); };
  },
};

/* ══════════════════════════════════════════════════════════
   CONTROLES DE CAMPAÑA (Obj 5 — pausa / reanudación)
   ══════════════════════════════════════════════════════════ */
const CCControls = {
  _paused: false,
  _pendingAction: null,  /* 'pause' | 'resume' | null */

  init(campaignPaused, writeEnabled) {
    this._paused = !!campaignPaused;
    this._writeEnabled = !!writeEnabled;
    const btn = CCUtils.el('cc-btn-pause');
    if (btn) btn.style.display = this._writeEnabled ? '' : 'none';
    this._renderBtn();
    this._renderStatusChip();
    if (!btn) return;
    btn.addEventListener('click', () => {
      if (this._pendingAction) return; /* Acción en curso */
      if (this._paused) {
        CCConfirm.show(
          'Reanudar campaña',
          'El sistema ejecutará el próximo bloque programado según el horario configurado.',
          () => this._sendAction('resume'),
        );
      } else {
        CCConfirm.show(
          'Pausar campaña',
          'No se enviarán nuevas comunicaciones hasta que se reanude manualmente. Los bloques pendientes quedarán en espera.',
          () => this._sendAction('pause'),
        );
      }
    });
  },

  async _sendAction(action) {
    this._pendingAction = action;
    this._renderBtn();

    const result = await CCAPI.post(action === 'pause' ? 'pausa' : 'reanudar');

    if (result.state === 'ok') {
      this._paused = (action === 'pause');
      this._pendingAction = null;
      this._renderBtn();
      this._renderStatusChip();
      CCToast.show(
        action === 'pause' ? 'Campaña pausada.' : 'Campaña reanudada.',
        'ok',
      );
      /* Recarga resumen para reflejar nuevo estado */
      CCRouter.reload('resumen');
    } else {
      this._pendingAction = null;
      this._renderBtn();
      CCToast.show('No se pudo completar la acción. Intenta nuevamente.', 'err');
    }
  },

  _renderBtn() {
    const btn = CCUtils.el('cc-btn-pause');
    if (!btn) return;
    if (this._pendingAction) {
      btn.disabled = true;
      btn.innerHTML = `<span class="cc-pause-pending"><i class="bi bi-hourglass-split"></i>Enviando...</span>`;
    } else if (this._paused) {
      btn.disabled = false;
      btn.className = 'btn-cc btn-cc-primary';
      btn.innerHTML = '<i class="bi bi-play-fill"></i> Reanudar';
    } else {
      btn.disabled = false;
      btn.className = 'btn-cc btn-cc-secondary';
      btn.innerHTML = '<i class="bi bi-pause-fill"></i> Pausar';
    }
  },

  _renderStatusChip() {
    const chip = CCUtils.el('cc-status-chip');
    if (!chip) return;
    if (this._paused) {
      chip.className = 'cc-status-chip chip-paused';
      chip.innerHTML = '<span class="cc-dot dot-amber"></span>Pausada';
    } else {
      chip.className = 'cc-status-chip';
      chip.innerHTML = '<span class="cc-dot dot-green"></span>Activa';
    }
  },
};

/* ══════════════════════════════════════════════════════════
   VIEWS — una función por cada una de las 7 vistas
   ══════════════════════════════════════════════════════════ */
const CCViews = {

  /* ── RESUMEN ─────────────────────────────────────────────── */
  resumen() {
    const elToday   = CCUtils.el('cc-today-body');
    const elMetrics = CCUtils.el('cc-metrics-body');
    const elBandejas= CCUtils.el('cc-bandejas-mini-body');

    CCState.loading(elToday,    'Cargando jornada...');
    CCState.loading(elMetrics,  'Cargando métricas...');
    CCState.loading(elBandejas, 'Cargando bandejas...');

    Promise.all([
      CCAPI.get('status'),
      CCAPI.get('metricas'),
    ]).then(([resStatus, resMetricas]) => {
      CCViews._renderToday(elToday, resStatus);
      CCViews._renderMetrics(elMetrics, resMetricas);
      CCViews._renderBandejasMini(elBandejas, resStatus);

      /* Inicializar controles de pausa con estado real */
      if (resStatus.state === 'ok') {
        CCControls.init(resStatus.data.campaign_paused, resStatus.data.write_enabled);
      }

      /* Alerta ejecutiva de entregabilidad en Resumen */
      CCAPI.get('entregabilidad').then(r => {
        if (r.state === 'ok') CCViews._renderExecAlert(r.data);
      });
    });
  },

  _renderToday(el, result) {
    if (!el) return;
    if (result.state === 'noperm') return CCState.noperm(el);
    if (result.state === 'error')  return CCState.error(el, result.path, () => CCRouter.reload('resumen'));
    if (result.state === 'empty')  return CCState.empty(el, 'Sin jornada activa hoy.');

    const d = result.data;
    const h = d.hoy || {};
    // Progreso temporal (bloques horarios) — separado del progreso de ejecución
    const bloque_pct  = CCUtils.pctInt(h.bloques_completados || 0, h.bloques_totales || 4);
    // Progreso de ejecución (realizados / programados) — fuente operativa
    const ejec_pct    = (typeof h.ejecucion_pct === 'number') ? h.ejecucion_pct
                        : CCUtils.pctInt(h.realizados_hoy || 0, h.programados_jornada || 1);
    const _la = d.config && d.config.lote_activo;
    const _la_conf = d.config && d.config.lote_activo_confirmado;
    const lote_label = _la
      ? `Lote ${_la} ${_la_conf ? '<span title="Lote confirmado en DB" style="color:var(--cc-green)">✓</span>' : '<span title="Lote previsto (sin confirmación DB)" style="color:var(--cc-text-3);font-size:10px">previsto</span>'} activo`
      : '';
    const jornada_est = h.jornada_estado || 'pendiente';
    const jornada_lbl = {
      pendiente:                   '',
      en_progreso:                 '',
      completada:                  '<span style="color:var(--cc-green);font-size:11px;font-weight:600;margin-left:6px">✓ Jornada completa</span>',
      incompleta_horario_cerrado:  '<span style="color:var(--cc-amber);font-size:11px;font-weight:600;margin-left:6px">⚠ Jornada cerrada con pendientes</span>',
    }[jornada_est] || '';
    const proximo_txt = jornada_est === 'incompleta_horario_cerrado' || jornada_est === 'completada'
      ? 'Horario cerrado' : `Próx: ${CCUtils.esc(h.proximo_bloque || '—')}`;

    el.innerHTML = `
      <div class="cc-today-bar-top">
        <span>${lote_label} · ${CCUtils.esc(h.fecha || '—')}</span>
        <span style="font-weight:600;color:var(--cc-text-2)">
          Bloque ${h.bloques_completados||0} de ${h.bloques_totales||4}
        </span>
        <span>${proximo_txt}</span>
      </div>
      <div class="cc-today-progress-wrap">
        <div class="cc-progress-track" title="Progreso de ejecución: ${ejec_pct}% de comunicaciones realizadas">
          <div class="cc-progress-fill" style="width:${ejec_pct}%"></div>
        </div>
        <div class="cc-bloque-markers">
          ${(h.bloques_horarios || ['09:30','10:30','11:30','12:30']).map((t, i) => `
            <div class="cc-bloque-marker ${i < (h.bloques_completados||0) ? 'done' : i === (h.bloques_completados||0) ? 'active' : ''}">
              <div class="mk-dot"></div><span>${CCUtils.esc(t)}</span>
            </div>`).join('')}
        </div>
        <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--cc-text-3);margin-top:4px">
          <span>Ejecución: ${ejec_pct}%</span>
          <span>Tiempo: ${bloque_pct}%${jornada_lbl}</span>
        </div>
      </div>
      <div class="cc-today-stats">
        <div class="cc-today-stat">
          <div class="cc-today-stat-label">Programados jornada</div>
          <div class="cc-today-stat-val">${CCUtils.num(h.programados_jornada||h.programados_hoy||0)}</div>
          <div class="cc-today-stat-sub">total planificado · ${h.bloques_totales||4} bloques</div>
        </div>
        <div class="cc-today-stat">
          <div class="cc-today-stat-label">Enviados</div>
          <div class="cc-today-stat-val" style="color:var(--cc-q)">${CCUtils.num(h.realizados_hoy||0)}</div>
          <div class="cc-today-stat-sub">${(h.aceptados_hoy||0) > 0 ? `con ID Gmail: ${h.aceptados_hoy}` : 'sin confirmación Gmail'} <span title="realizados_hoy = comunicaciones registradas. aceptados_hoy = con gmail_message_id (confirmación de procesamiento, no de entrega)." style="cursor:help;color:var(--cc-text-4)">ⓘ</span></div>
        </div>
        <div class="cc-today-stat">
          <div class="cc-today-stat-label">Pendientes</div>
          <div class="cc-today-stat-val">${CCUtils.num(h.pendientes_hoy||0)}</div>
          <div class="cc-today-stat-sub">${(h.bloques_totales||4) - (h.bloques_completados||0)} bloques restantes</div>
        </div>
        <div class="cc-today-stat">
          <div class="cc-today-stat-label">Notificaciones de rebote</div>
          <div class="cc-today-stat-val" style="color:${(h.rebotados_hoy||0) > 0 ? 'var(--cc-amber)' : 'var(--cc-text)'}">${CCUtils.num(h.rebotados_hoy||0)}</div>
          <div class="cc-today-stat-sub">recibidas hoy</div>
        </div>
      </div>
    `;
    CCState.applyBanners(result, el.parentElement);
  },

  _renderMetrics(el, result) {
    if (!el) return;
    if (result.state === 'error')  return CCState.error(el, result.path);
    if (result.state === 'empty')  return CCState.empty(el);
    if (result.state === 'noperm') return CCState.noperm(el);

    const m = result.data;
    if (m.mes_label) CCUtils.set('cc-metrics-titulo', 'Rendimiento Comercial · ' + m.mes_label);
    if (m.jornadas_ejecutadas !== undefined || m.jornadas_completadas !== undefined) {
      const ejecutadas = m.jornadas_ejecutadas ?? m.jornadas_completadas ?? 0;
      const habiles    = m.jornadas_habiles_mes ?? m.jornadas_totales ?? '—';
      const transcurr  = m.jornadas_habiles_transcurridas;
      const sub = (typeof transcurr === 'number' && transcurr > ejecutadas)
        ? ` (${transcurr} hábiles transcurridas)`
        : '';
      CCUtils.set('cc-metrics-periodo', ejecutadas + ' ejecutadas de ' + habiles + ' hábiles' + sub);
    }
    const top3_pct = m.concentracion_top3_pct || 0;
    const top3_color = top3_pct >= 30 ? 'var(--cc-red)' : top3_pct >= 15 ? 'var(--cc-amber)' : 'var(--cc-green)';
    // Desglose de identidad empresarial
    const ruc_n = m.empresas_identificadas_por_ruc || 0;
    const dom_n = m.empresas_estimadas_por_dominio || 0;
    const pub_n = m.destinatarios_dominio_publico  || 0;
    const cob_pct = m.cobertura_ruc_pct || 0;
    const identidad_sub = ruc_n > 0
      ? `${ruc_n} por RUC · ${dom_n} por dominio`
      : (cob_pct === 0 ? `${dom_n} por dominio (sin RUC aún)` : `${dom_n} por dominio`);
    // Cobertura documental Gmail
    const cob_doc = m.cobertura_documental_pct || 0;
    const sin_ev  = m.sin_evidencia_historica  || 0;
    let acept_val, acept_sub;
    if (!m.aceptacion_disponible) {
      acept_val = '—';
      acept_sub = 'Sin confirmación disponible';
    } else if (cob_doc < 99.9 && sin_ev > 0) {
      // Cobertura parcial: mostrar conteos, no tasa (induciría a error)
      acept_val = CCUtils.num(m.emails_aceptados||0);
      acept_sub = `${CCUtils.num(sin_ev)} sin evidencia histórica`;
    } else {
      const acept_pct = CCUtils.pctInt(m.emails_aceptados||0, m.emails_enviados||1);
      acept_val = CCUtils.num(m.emails_aceptados||0);
      acept_sub = `${acept_pct}% de enviadas`;
    }

    el.innerHTML = `
      <div class="cc-mm-section-label">Alcance</div>
      <div class="cc-mm-row">
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Empresas estimadas <span title="RUC únicos + dominios corporativos únicos (sin RUC). Dominios públicos (gmail/hotmail) excluidos." style="cursor:help;color:var(--cc-text-4);font-size:11px">ⓘ</span></div>
          <div class="cc-mm-val">${CCUtils.num(m.empresas_unicas||0)}</div>
          <div class="cc-mm-sub">${identidad_sub}</div>
        </div>
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Dominios únicos</div>
          <div class="cc-mm-val">${CCUtils.num(m.dominios_unicos||0)}</div>
          <div class="cc-mm-sub" style="color:${top3_color}">Top 3 dominios: ${top3_pct.toFixed(1)}%${pub_n > 0 ? ` · ${pub_n} dom. público` : ''}</div>
        </div>
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Contactos / empresa</div>
          <div class="cc-mm-val">${(m.frecuencia_promedio||0).toFixed(1)}</div>
          <div class="cc-mm-sub">cobertura RUC: ${cob_pct.toFixed(0)}%</div>
        </div>
      </div>
      <div class="cc-mm-section-label">Actividad de envío</div>
      <div class="cc-mm-note">Las comunicaciones incluyen recontactos a la misma empresa.</div>
      <div class="cc-mm-row">
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Comunicaciones</div>
          <div class="cc-mm-val">${CCUtils.num(m.emails_enviados||0)}</div>
          <div class="cc-mm-sub">${m.emails_programados!=null ? 'de '+CCUtils.num(m.emails_programados)+' programadas' : m.emails_capacidad_mes ? 'capacidad: '+CCUtils.num(m.emails_capacidad_mes) : 'sin planificación mensual'}</div>
        </div>
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Confirmación Gmail <span title="gmail_message_id presente. Ausencia no implica rechazo — puede ser que el worker no haya almacenado el ID." style="cursor:help;color:var(--cc-text-4);font-size:11px">ⓘ</span></div>
          <div class="cc-mm-val">${acept_val}</div>
          <div class="cc-mm-sub">${acept_sub}</div>
        </div>
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Rebotes registrados</div>
          <div class="cc-mm-val">${CCUtils.num(m.emails_rebotados||0)}</div>
          <div class="cc-mm-sub">clasificados y sin clasificar</div>
        </div>
      </div>
      <div class="cc-mm-section-label">Resultado comercial</div>
      <div class="cc-mm-row">
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Respondieron</div>
          <div class="cc-mm-val">${m.respondidos_disponible ? CCUtils.num(m.emails_respondidos||0) : '—'}</div>
          <div class="cc-mm-sub">${m.respondidos_disponible ? `${CCUtils.pctInt(m.emails_respondidos||0, m.empresas_unicas||1)}% de empresas` : 'No disponible'}</div>
        </div>
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Interesados</div>
          <div class="cc-mm-val">${m.interesados_disponible ? CCUtils.num(m.interesados||0) : '—'}</div>
          <div class="cc-mm-sub">${m.interesados_disponible ? 'respuestas positivas' : 'No disponible'}</div>
        </div>
        <div class="cc-mm-cell">
          <div class="cc-mm-label">Conversiones</div>
          <div class="cc-mm-val">${m.conversiones_disponible ? CCUtils.num(m.conversiones||0) : '—'}</div>
          <div class="cc-mm-sub">${m.conversiones_disponible ? 'operaciones cerradas' : 'Requiere integración CRM'}</div>
        </div>
      </div>
    `;
    CCState.applyBanners(result, el.parentElement);
  },

  _renderBandejasMini(el, result) {
    if (!el) return;
    if (result.state !== 'ok' || !result.data.bandejas) {
      el.innerHTML = '';
      return;
    }
    const rows = result.data.bandejas.map(b => {
      const pct = b.cuota_pct || 0;
      const cls = pct >= 90 ? 'pb-amber' : pct >= 100 ? 'pb-red' : '';
      return `<tr>
        <td class="td-email">${CCUtils.esc(b.email)}</td>
        <td class="td-num">${b.cuota_enviada||0}/${b.cuota_max||500}</td>
        <td style="width:120px">${CCUtils.pbar(pct, cls)}<span style="font-size:10px;color:var(--cc-text-4)">${pct}%</span></td>
        <td>${CCUtils.dot(b.estado)}</td>
        ${b.alerta ? `<td style="font-size:10.5px;color:var(--cc-amber)">${CCUtils.esc(b.alerta)}</td>` : '<td></td>'}
      </tr>`;
    }).join('');
    el.innerHTML = `
      <table class="cc-table">
        <thead><tr><th>Bandeja</th><th class="td-num">Cuota</th><th>Progreso</th><th>Estado</th><th>Alerta</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>`;
  },

  _renderExecAlert(e) {
    const el = CCUtils.el('cc-exec-alert-wrap');
    if (!el) return;
    const nivel = e.estado_global;
    if (nivel !== 'riesgo_elevado' && nivel !== 'suspendida') { el.innerHTML = ''; return; }
    const cls = nivel === 'suspendida' ? 'badge-red' : 'badge-amber';
    const icon = nivel === 'suspendida' ? 'bi-pause-circle-fill' : 'bi-exclamation-triangle-fill';
    el.innerHTML = `
      <div class="cc-partial-banner" style="margin-bottom:12px;${nivel==='suspendida'?'background:var(--cc-red-bg);border-color:var(--cc-red-brd)':''}">
        <i class="bi ${icon}"></i>
        <div>
          <strong>Entregabilidad: ${CCUtils.esc(e.estado_label)}</strong>
          — ${CCUtils.esc(e.estado_detalle)}
          <a href="#" onclick="CC.Router.go('salud');return false" style="margin-left:6px;font-size:11px">Ver Salud →</a>
        </div>
      </div>`;
  },

  /* ── LOTES ───────────────────────────────────────────────── */
  lotes() {
    const el = CCUtils.el('cc-lotes-body');
    CCState.loading(el, 'Cargando lotes...');
    CCAPI.get('lotes').then(result => {
      if (result.state !== 'ok') return CCViews._stateDispatch(el, result, 'lotes');
      const data = result.data;

      // Tarjeta para lotes mensuales (formato cm_YYYYMM_a/b)
      const loteCard = (l, name) => {
        if (!l) return `<div class="cc-lote-card"><div class="cc-lote-body"><div class="cc-state"><div class="cc-state-title">Sin lote mensual ${name}</div></div></div></div>`;
        const pct = CCUtils.pctInt(l.dias_ejecutados||0, l.dias_totales||21);
        return `
          <div class="cc-lote-card">
            <div class="cc-lote-header">
              <div>
                <div class="cc-lote-name">Lote ${name}</div>
                <div style="font-size:11px;color:var(--cc-text-3);margin-top:2px">${CCUtils.num(l.prospectos_activos||0)} prospectos activos</div>
              </div>
              ${CCUtils.levelBadge(l.estado||'saludable')}
            </div>
            <div class="cc-lote-body">
              <div class="cc-lote-stat-grid">
                <div class="cc-lote-stat"><div class="cc-lote-stat-val">${CCUtils.num(l.emails_enviados||0)}</div><div class="cc-lote-stat-lbl">Enviados</div></div>
                <div class="cc-lote-stat"><div class="cc-lote-stat-val">${CCUtils.num(l.interesados||0)}</div><div class="cc-lote-stat-lbl">Interesados</div></div>
                <div class="cc-lote-stat"><div class="cc-lote-stat-val">${CCUtils.num(l.conversiones||0)}</div><div class="cc-lote-stat-lbl">Conversiones</div></div>
                <div class="cc-lote-stat"><div class="cc-lote-stat-val">${CCUtils.num(l.bajas||0)}</div><div class="cc-lote-stat-lbl">Bajas</div></div>
                <div class="cc-lote-stat"><div class="cc-lote-stat-val">${CCUtils.num(l.rebotes_permanentes||0)}</div><div class="cc-lote-stat-lbl">Rebotes perm.</div></div>
                <div class="cc-lote-stat"><div class="cc-lote-stat-val">${l.dias_ejecutados||0}/${l.dias_totales||21}</div><div class="cc-lote-stat-lbl">Jornadas</div></div>
              </div>
              <div class="cc-lote-prog-row">
                ${CCUtils.pbar(pct, pct < 50 ? '' : 'pb-green')}
                <span class="cc-lote-prog-txt">${pct}% completado</span>
              </div>
              <div class="cc-lote-next"><b>Próximo envío:</b> ${CCUtils.esc(l.proximo_envio||'—')}</div>
            </div>
            <div class="cc-lote-footer">
              <button class="cc-state-btn" onclick="(function(){var f=CCViews._prospFilters;f.lote='${name}';f.estado='';f.q='';CCViews._prospPage=1;window.CC.Router.go('prospectos');})()">
                <i class="bi bi-people"></i> Ver prospectos del lote
              </button>
            </div>
          </div>`;
      };

      // Tabla para jornadas diarias (formato YYYY-MM-DD-X)
      const _estadoBadge = st => {
        const m = {completado:'badge-green',en_progreso:'badge-amber',pendiente:'badge-gray',pausado:'badge-amber',error:'badge-red',cancelado:'badge-gray'};
        const lbl = {completado:'Completado',en_progreso:'En progreso',pendiente:'Pendiente',pausado:'Pausado',error:'Error',cancelado:'Cancelado'};
        return `<span class="cc-badge ${m[st]||'badge-gray'}">${lbl[st]||st}</span>`;
      };
      const diarioRows = (data.lotes_diarios||[]).map(d => `
        <tr>
          <td style="font-weight:600">${CCUtils.esc(d.fecha||d.lote_id)}</td>
          <td style="font-size:11px;color:var(--cc-text-3)">${CCUtils.esc(d.lote_id)}</td>
          <td>${_estadoBadge(d.estado)}</td>
          <td class="td-num">${CCUtils.num(d.emails_enviados||0)}</td>
          <td class="td-num" style="color:var(--cc-text-3)">${d.worker_total_elegibles != null ? CCUtils.num(d.worker_total_elegibles) : '—'}</td>
          <td class="td-num">${CCUtils.num(d.rebotes_hard||0)}</td>
          <td class="td-num">${CCUtils.num(d.respuestas_positivas||0)}</td>
          <td style="font-size:11px;color:var(--cc-text-3)">${d.tasa_rebote_pct != null ? d.tasa_rebote_pct.toFixed(1)+'%' : '—'}</td>
        </tr>`).join('');

      let html = '';
      if (data.hay_mensuales) {
        // Motor mensual activo: mostrar tarjetas A/B
        html += `<div class="cc-lotes-grid">${loteCard(data.lote_a,'A')}${loteCard(data.lote_b,'B')}</div>`;
      }
      if ((data.lotes_diarios||[]).length > 0) {
        html += `
          <div class="cc-panel" style="margin-top:${data.hay_mensuales?'16px':'0'}">
            <div class="cc-panel-header">
              <span class="cc-panel-title">Jornadas diarias</span>
              <span style="font-size:11px;color:var(--cc-text-3)">${(data.lotes_diarios||[]).length} jornada(s) registrada(s)</span>
            </div>
            <div class="cc-panel-body" style="padding:0">
              <table class="cc-table">
                <thead><tr>
                  <th>Fecha</th><th>Lote ID</th><th>Estado</th>
                  <th class="td-num">Enviados</th><th class="td-num">Elegibles</th>
                  <th class="td-num">Rebotes</th><th class="td-num">Respuestas</th>
                  <th>T. rebote</th>
                </tr></thead>
                <tbody>${diarioRows}</tbody>
              </table>
            </div>
          </div>`;
      } else if (!data.hay_mensuales) {
        html = `<div class="cc-state">
          <div class="cc-state-icon"><i class="bi bi-inbox" style="color:var(--cc-text-4)"></i></div>
          <div class="cc-state-title">Sin lotes registrados</div>
          <div class="cc-state-sub">El worker aún no ha sincronizado ningún lote con este panel.</div>
        </div>`;
      }
      el.innerHTML = html;
      CCState.applyBanners(result, el);
    });
  },

  /* ── CALENDARIO ──────────────────────────────────────────── */
  calendario() {
    const el = CCUtils.el('cc-cal-body');
    CCState.loading(el, 'Cargando calendario...');
    CCAPI.get('calendario').then(result => {
      if (result.state !== 'ok') return CCViews._stateDispatch(el, result, 'calendario');
      const c = result.data;
      const dowHTML = ['L','M','X','J','V','S','D'].map(d => `<div class="cc-cal-dow">${d}</div>`).join('');
      const empties = Array(c.start_offset || 0).fill(`<div class="cc-cal-day empty"></div>`).join('');
      // Mapa de enviados por fecha para celdas
      const enviadoMap = {};
      (c.dias||[]).forEach(d => { if (d.enviados) enviadoMap[d.d] = d.enviados; });
      // Max enviados del mes para barra proporcional
      const maxEnviados = Math.max(...(c.dias||[]).map(d=>d.enviados||0), 1);

      const daysHTML = (c.dias || []).map(day => {
        if (day.weekend) return `<div class="cc-cal-day weekend"><div class="cc-cal-day-num">${day.d}</div></div>`;
        if (day.holiday) return `<div class="cc-cal-day holiday"><div class="cc-cal-day-num">${day.d}</div><div class="cc-cal-day-lote" style="font-size:9px;color:var(--cc-text-3)">${CCUtils.esc(day.holiday)}</div></div>`;
        const isToday = day.hoy;
        // lote_en_db=true → lote confirmado (existe en DB), false → solo previsto en calendario
        const lote = day.lote
          ? (day.lote_en_db ? `Lote ${day.lote} ✓` : `Lote ${day.lote}`)
          : '';
        const loteCls = day.lote
          ? (day.lote_en_db ? '' : ' cc-cal-day-lote-planned')
          : '';
        let estadoCls = '', estadoTxt = '';
        switch (day.estado) {
          case 'completada':       estadoCls = 'cc-cal-pill-ok';    estadoTxt = 'Completo'; break;
          case 'incompleta':       estadoCls = 'cc-cal-pill-warn';  estadoTxt = 'Incompleto'; break;
          case 'en_curso':         estadoCls = 'cc-cal-pill-warn';  estadoTxt = 'En curso'; break;
          case 'actual':           estadoCls = 'cc-cal-pill-warn';  estadoTxt = 'Hoy'; break;
          case 'cerrada_sin_info': estadoCls = 'cc-cal-pill-plan';  estadoTxt = 'Sin datos'; break;
          case 'programada':       estadoCls = 'cc-cal-pill-plan';  estadoTxt = 'Programado'; break;
          case 'sin_datos':        estadoCls = '';                  estadoTxt = ''; break;
          case 'suspendida':       estadoCls = 'cc-cal-pill-pause'; estadoTxt = 'Suspendido'; break;
          default:                 estadoCls = 'cc-cal-pill-plan';  estadoTxt = '';
        }
        const enviados = day.enviados || 0;
        const prog = day.bloques_totales ? Math.round(enviados / (day.bloques_totales * 75) * 100) : 0;
        const progStr = enviados > 0 ? `${CCUtils.num(enviados)}` : '';
        return `<div class="cc-cal-day${isToday?' today':''}" onclick="CC.Views._showDayDetail(${JSON.stringify(day).replace(/"/g,'&quot;')})">
          <div class="cc-cal-day-num">${day.d}</div>
          ${lote ? `<div class="cc-cal-day-lote${loteCls}" title="${day.lote_en_db ? 'Lote confirmado en DB' : 'Lote previsto en calendario (sin confirmación DB)'}">${CCUtils.esc(lote)}</div>` : ''}
          ${progStr ? `<div class="cc-cal-day-count">${progStr}</div>` : ''}
          ${estadoTxt ? `<span class="cc-cal-pill ${estadoCls}">${estadoTxt}</span>` : ''}
        </div>`;
      }).join('');
      el.innerHTML = `
        <div class="cc-cal-header">
          <span class="cc-cal-title">${CCUtils.esc(c.mes||'')} ${c.anio||''}</span>
          <span style="font-size:12px;color:var(--cc-text-3)">${c.jornadas_completadas||0} de ${c.jornadas_totales||21} jornadas</span>
        </div>
        <div class="cc-cal-grid">${dowHTML}${empties}${daysHTML}</div>
        <div class="cc-cal-legend">
          <div class="cc-cal-legend-item"><span class="cc-cal-pill cc-cal-pill-ok" style="display:inline">Completo</span></div>
          <div class="cc-cal-legend-item"><span class="cc-cal-pill cc-cal-pill-warn" style="display:inline">En curso</span></div>
          <div class="cc-cal-legend-item"><span class="cc-cal-pill cc-cal-pill-plan" style="display:inline">Programado</span></div>
          <div class="cc-cal-legend-item"><span class="cc-cal-pill cc-cal-pill-holiday" style="display:inline">Feriado</span></div>
        </div>`;
      CCState.applyBanners(result, el);
    });
  },

  _showDayDetail(day) {
    const modal = CCUtils.el('cc-modal-day');
    if (!modal) return;
    CCUtils.set('cc-modal-day-title', `${day.d} ${day.mes||''} ${day.anio||''}`);
    const body = CCUtils.el('cc-modal-day-body');
    if (!body) return;
    const bloques = (day.bloques||[]).map(b => `
      <div style="display:flex;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--cc-border-2)">
        ${CCUtils.dot(b.estado)}
        <span style="font-size:12px;font-weight:600;color:var(--cc-text);flex:1">${CCUtils.esc(b.horario||'')} · ${CCUtils.esc(b.label||'')}</span>
        <span style="font-size:12px;color:var(--cc-text-3)">${b.enviados != null ? CCUtils.num(b.enviados) + ' enviados' : 'Sin desglose disponible'}</span>
      </div>`).join('');
    body.innerHTML = bloques || '<div style="color:var(--cc-text-3);font-size:12px">Sin datos de bloques.</div>';
    if (day.tc) {
      body.innerHTML += `<div style="margin-top:10px;font-size:12px;color:var(--cc-text-3)">TC QoriCash: S/ ${parseFloat(day.tc).toFixed(4)}</div>`;
    }
    modal.classList.add('open');
  },

  /* ── BANDEJAS ────────────────────────────────────────────── */
  bandejas() {
    const el = CCUtils.el('cc-bandejas-body');
    CCState.loading(el, 'Cargando bandejas...');
    CCAPI.get('bandejas').then(result => {
      if (result.state !== 'ok') return CCViews._stateDispatch(el, result, 'bandejas');
      const bs = result.data.bandejas || [];
      const cards = bs.map(b => {
        const pct = b.cuota_pct||0;
        const cls = pct >= 90 ? 'pb-amber' : pct >= 100 ? 'pb-red' : '';
        const hasAlert = !!b.alerta;
        return `
          <div class="cc-bandeja-card${hasAlert?' has-alert':''}">
            <div class="cc-bandeja-top">
              <div>
                <div class="cc-bandeja-email">${CCUtils.esc(b.email)}</div>
                <div class="cc-bandeja-rol">${CCUtils.esc(b.rol||'Bandeja de campaña')}</div>
              </div>
              ${CCUtils.dot(b.estado)}
            </div>
            <div class="cc-bandeja-stats">
              <div class="cc-bs-item"><div class="cc-bs-val">${CCUtils.num(b.enviados_mes||0)}</div><div class="cc-bs-lbl">Enviados mes</div></div>
              <div class="cc-bs-item"><div class="cc-bs-val">${CCUtils.num(b.enviados_hoy||0)}</div><div class="cc-bs-lbl">Enviados hoy</div></div>
              <div class="cc-bs-item"><div class="cc-bs-val">${CCUtils.num(b.saldo_diario!=null?b.saldo_diario:(b.cuota_max||100)-(b.enviados_hoy||0))}</div><div class="cc-bs-lbl">Saldo hoy</div></div>
              <div class="cc-bs-item"><div class="cc-bs-val cc-${b.rebotes_perm > 5 ? 'tw' : ''}">${CCUtils.num(b.rebotes_perm||0)}</div><div class="cc-bs-lbl">Rebotes perm.</div></div>
            </div>
            <div class="cc-bandeja-quota">
              ${CCUtils.pbar(pct, cls)}
              <span class="cc-bandeja-quota-lbl">${b.cuota_enviada||0} / ${b.cuota_max||500} · ${pct}%</span>
            </div>
            <div class="cc-bandeja-footer">
              <span class="cc-bandeja-last">Act. ${CCUtils.esc(b.ultima_actualizacion||'—')}</span>
              ${hasAlert ? `<span class="cc-bandeja-alert-msg"><i class="bi bi-exclamation-triangle"></i>${CCUtils.esc(b.alerta)}</span>` : ''}
            </div>
          </div>`;
      }).join('');
      el.innerHTML = `<div class="cc-bandejas-grid">${cards}</div>`;
      CCState.applyBanners(result, el);
    });
  },

  /* ── PROSPECTOS ──────────────────────────────────────────── */
  _prospPage: 1,
  _prospFilters: { estado: '', lote: '', q: '' },

  prospectos() {
    CCViews._fetchProspectos();
    /* Eventos de filtro */
    const fEstado = CCUtils.el('cc-f-estado');
    const fLote   = CCUtils.el('cc-f-lote');
    const fQ      = CCUtils.el('cc-f-q');
    if (fEstado) fEstado.onchange = () => { CCViews._prospFilters.estado = fEstado.value; CCViews._prospPage = 1; CCViews._fetchProspectos(); };
    if (fLote)   fLote.onchange   = () => { CCViews._prospFilters.lote   = fLote.value;   CCViews._prospPage = 1; CCViews._fetchProspectos(); };
    if (fQ)      fQ.oninput       = CCUtils._debounce(() => { CCViews._prospFilters.q = fQ.value; CCViews._prospPage = 1; CCViews._fetchProspectos(); }, 300);
  },

  _fetchProspectos() {
    const el = CCUtils.el('cc-prospectos-table-body');
    const pagination = CCUtils.el('cc-prospectos-pagination');
    CCState.loading(el, 'Cargando prospectos...');

    const f = CCViews._prospFilters;
    const params = new URLSearchParams({ page: CCViews._prospPage, per_page: 20 });
    if (f.estado) params.set('estado', f.estado);
    if (f.lote)   params.set('lote',   f.lote);
    if (f.q)      params.set('q',      f.q);

    CCAPI.get(`prospectos?${params}`).then(result => {
      if (result.state !== 'ok') return CCViews._stateDispatch(el, result, 'prospectos');
      const d = result.data;
      const rows = (d.items||[]).map(p => {
        const empLabel = p.empresa_fuente === 'dominio'
          ? `<span style="color:var(--cc-text-3);font-size:10px">@</span>${CCUtils.esc(p.empresa)}`
          : CCUtils.esc(p.empresa);
        return `
        <tr onclick="CC.Views._showProspecto(${p.id})" style="cursor:pointer">
          <td>${empLabel}</td>
          <td style="font-size:11px;color:var(--cc-text-3)">${CCUtils.esc(p.contacto)}</td>
          <td style="font-size:11px">${CCUtils.esc(p.rubro||'—')}</td>
          <td>${CCUtils.esc(p.bandeja)}</td>
          <td>${p.lote}</td>
          <td class="td-num">${p.n_envios||0}</td>
          <td>${CCUtils.esc(p.ultimo_contacto||'—')}</td>
          <td>${CCUtils.levelBadge(p.estado)}</td>
        </tr>`;
      }).join('');
      if (el) el.innerHTML = rows || `<tr><td colspan="8" style="text-align:center;padding:20px;color:var(--cc-text-3)">Sin resultados</td></tr>`;
      CCViews._renderPagination(pagination, d.page||1, d.total_pages||1);
      CCUtils.set('cc-prospectos-count', `${d.total||0} prospectos`);
    });
  },

  _renderPagination(el, page, total) {
    if (!el) return;
    if (total <= 1) { el.innerHTML = ''; return; }
    const pages = Array.from({length: Math.min(total, 7)}, (_, i) => i + 1);
    el.innerHTML = `
      <span class="cc-pagination-info">Página ${page} de ${total}</span>
      <div class="cc-pagination-btns">
        <button class="cc-pag-btn" ${page<=1?'disabled':''} onclick="CC.Views._goPage(${page-1})"><i class="bi bi-chevron-left"></i></button>
        ${pages.map(p => `<button class="cc-pag-btn${p===page?' active':''}" onclick="CC.Views._goPage(${p})">${p}</button>`).join('')}
        <button class="cc-pag-btn" ${page>=total?'disabled':''} onclick="CC.Views._goPage(${page+1})"><i class="bi bi-chevron-right"></i></button>
      </div>`;
  },

  _goPage(p) { CCViews._prospPage = p; CCViews._fetchProspectos(); },

  _openPanel() {
    const panel   = CCUtils.el('cc-side-panel');
    const overlay = CCUtils.el('cc-side-panel-overlay');
    if (!panel) return;
    panel.classList.add('open');
    if (overlay) overlay.classList.add('open');
    document.body.style.overflow = 'hidden';
  },

  _closePanel() {
    const panel   = CCUtils.el('cc-side-panel');
    const overlay = CCUtils.el('cc-side-panel-overlay');
    if (!panel) return;
    panel.classList.remove('open');
    if (overlay) overlay.classList.remove('open');
    document.body.style.overflow = '';
  },

  _showProspecto(id) {
    this._openPanel();
    CCState.loading(CCUtils.el('cc-side-panel-body'), 'Cargando...');
    // Reset header while loading
    const elEmpresa = CCUtils.el('cc-sp-empresa');
    const elRuc     = CCUtils.el('cc-sp-ruc');
    const elBadge   = CCUtils.el('cc-sp-badge');
    if (elEmpresa) elEmpresa.textContent = 'Cargando...';
    if (elRuc)     elRuc.textContent = '';
    if (elBadge)   { elBadge.style.display = 'none'; elBadge.textContent = ''; }

    CCAPI.get(`prospectos/${id}`).then(result => {
      const body = CCUtils.el('cc-side-panel-body');
      if (result.state !== 'ok') return CCState.error(body, `prospectos/${id}`);
      const p = result.data;

      // Update header
      if (elEmpresa) elEmpresa.textContent = p.empresa || '—';
      if (elRuc && p.ruc)  elRuc.textContent = `RUC ${p.ruc}`;
      if (elBadge) {
        const estadoMap = {
          'activo':   ['badge-green',  'Activo'],
          'rebotado': ['badge-red',    'Rebotado'],
          'interesado':['badge-green', 'Interesado'],
          'baja':     ['badge-red',    'Baja'],
        };
        const [cls, lbl] = estadoMap[p.estado] || ['badge-gray', p.estado || 'Sin estado'];
        elBadge.className = `cc-side-panel-badge ${cls}`;
        elBadge.textContent = lbl;
        elBadge.style.display = '';
      }

      // Helper de fila genérica
      const fila = (lbl, val) => `
        <div class="cc-sp-row">
          <span class="cc-sp-label">${lbl}</span>
          <span class="cc-sp-value">${CCUtils.esc(val || '—')}</span>
        </div>`;

      // Historial timeline
      const historial = (p.historial || []);
      const timelineHTML = historial.length
        ? historial.map(h => `
          <div class="cc-sp-event">
            <span class="cc-sp-event-date">${CCUtils.esc(h.fecha)}</span>
            <div class="cc-sp-event-body">
              <div class="cc-sp-event-name">${CCUtils.esc(h.evento)}</div>
              ${h.detalle ? `<div class="cc-sp-event-detail">${CCUtils.esc(h.detalle)}</div>` : ''}
            </div>
          </div>`).join('')
        : '<div class="cc-sp-empty">Sin eventos registrados</div>';

      // Acciones rápidas (email_dest solo visible para Master/Operador — backend lo omite si no aplica)
      const telDigits = p.telefono && p.telefono !== '—' ? p.telefono.replace(/\D/g, '') : '';
      const accionesHTML = (p.email_dest || telDigits) ? `
        <div class="cc-sp-section">
          <div class="cc-sp-section-title">Acciones rápidas</div>
          <div class="cc-sp-actions">
            ${p.email_dest ? `<button class="cc-sp-action-btn"
              data-email="${CCUtils.esc(p.email_dest)}"
              onclick="navigator.clipboard.writeText(this.dataset.email).then(()=>{this.textContent='Copiado';setTimeout(()=>this.textContent='Copiar email',1500)})">Copiar email</button>` : ''}
            ${telDigits ? `<a class="cc-sp-action-btn cc-sp-action-wa"
              href="https://wa.me/51${telDigits}" target="_blank" rel="noopener">WhatsApp</a>` : ''}
          </div>
        </div>` : '';

      body.innerHTML = `
        <div class="cc-sp-section">
          <div class="cc-sp-section-title">Contacto</div>
          ${fila('Nombre', p.contacto)}
          ${fila('Cargo', p.cargo)}
          ${fila('Email', p.email_dest || p.email_dominio)}
          ${p.telefono && p.telefono !== '—' ? fila('Teléfono', p.telefono) : ''}
          ${p.telefono_alt && p.telefono_alt !== '—' ? fila('Tel. Alt', p.telefono_alt) : ''}
          ${p.provincia && p.provincia !== '—' ? fila('Provincia', p.provincia) : ''}
          ${fila('Rubro', p.rubro)}
        </div>
        ${accionesHTML}
        <div class="cc-sp-section">
          <div class="cc-sp-section-title">Campaña</div>
          ${fila('Bandeja', p.bandeja)}
          ${fila('Lote', p.lote)}
          ${fila('Envíos', p.n_envios != null ? String(p.n_envios) : '—')}
          ${fila('Estado com.', p.estado_comercial)}
          ${p.respuesta ? fila('Respuesta', p.respuesta) : ''}
        </div>
        <div class="cc-sp-section">
          <div class="cc-sp-section-title">Historial</div>
          <div class="cc-sp-timeline">${timelineHTML}</div>
        </div>`;
    });
  },

  /* ── CONFIGURACIÓN ───────────────────────────────────────── */
  config() {
    const el = CCUtils.el('cc-config-body');
    CCState.loading(el, 'Cargando configuración...');
    CCAPI.get('config').then(result => {
      if (result.state !== 'ok') return CCViews._stateDispatch(el, result, 'config');
      const cfg = result.data;
      const bloqueEstadoLbl = {completado:'Completado', en_progreso:'En progreso', programado:'Programado', saludable:'OK', observacion:'Observación'};
      const bloqueEstadoCls = {completado:'badge-green', en_progreso:'badge-amber', programado:'badge-gray', saludable:'badge-green', observacion:'badge-amber'};
      const bloques = (cfg.bloques||[]).map((b, i) => {
        const blEst = b.estado||'programado';
        const blCls = bloqueEstadoCls[blEst]||'badge-gray';
        const blLbl = bloqueEstadoLbl[blEst]||blEst;
        // Enviados reales si disponible (bloque ya completado con enviado_en)
        const envTxt = (b.enviados_reales != null)
          ? `${b.enviados_reales} env. reales`
          : `~${b.emails_por_bloque||18} env. nominal`;
        return `
        <div class="cc-config-slot-row">
          <span class="cc-slot-time">${CCUtils.esc(b.inicio)} – ${CCUtils.esc(b.fin)}</span>
          <span class="cc-slot-bandeja">Bloque ${i+1} · ${(b.bandejas||[]).map(x=>CCUtils.esc(x)).join(', ')}</span>
          <span class="cc-slot-n">${envTxt}</span>
          <span class="cc-badge ${blCls}">${CCUtils.esc(blLbl)}</span>
        </div>`;
      }).join('');

      // Parámetros efectivos
      // motor_diario_activo / motor_mensual_activo pueden ser null (sin confirmación del worker)
      const motorLbl = (cfg.motor_diario_activo === null || cfg.motor_diario_activo === undefined)
        ? 'Sin confirmación del worker'
        : cfg.motor_mensual_activo
          ? 'Mensual A/B activo'
          : cfg.motor_diario_activo
            ? 'Actividad diaria detectada (últimos 30d)'
            : 'Sin actividad reciente (últimos 30d)';
      const params = [
        ['Motor activo',          motorLbl],
        ['Emails / jornada',      CCUtils.num(cfg.emails_por_jornada_total||cfg.emails_por_jornada||75) + ' (total autoritativo)'],
        ['Bloques horarios',      (cfg.total_bloques||4) + ' bloques · ~' + (cfg.emails_por_bloque||18) + ' nominal/bloque'],
        ['Registros por campaña', CCUtils.num(cfg.empresas_por_campana||600)],
        ['Lotes por mes',         cfg.motor_mensual_activo ? (cfg.lotes_por_mes||2) : 'N/A (motor mensual inactivo)'],
        ['Alternancia',           cfg.motor_mensual_activo ? (cfg.alternancia||'A/B') : 'N/A'],
        ['Cuota diaria global',   CCUtils.num(cfg.cuota_diaria_global||75) + ' envíos'],
        ['Cuota por bandeja',     CCUtils.num(cfg.cuota_por_bandeja||25) + ' / día'],
        ['Zona horaria',          cfg.timezone||'America/Lima (UTC-5)'],
        ['Feriados excluidos',    cfg.feriados_excluidos ? 'Sí — calendario Perú' : 'No'],
        ['Modo de operación',     cfg.modo_operacion||'solo_lectura'],
      ];

      el.innerHTML = `
        <div class="cc-config-layout">
          <div>
            <div class="cc-panel">
              <div class="cc-panel-header"><span class="cc-panel-title">Bloques de envío · Hoy</span></div>
              <div class="cc-panel-body">${bloques||'<div class="cc-state"><div class="cc-state-title">Sin bloques configurados</div></div>'}</div>
            </div>
            <div class="cc-panel">
              <div class="cc-panel-header"><span class="cc-panel-title">Parámetros efectivos</span></div>
              <div class="cc-panel-body">
                <table style="width:100%;border-collapse:collapse;font-size:12.5px">
                  ${params.map(([k,v])=>`<tr><td style="padding:5px 0;color:var(--cc-text-3);width:55%">${CCUtils.esc(k)}</td><td style="color:var(--cc-text-2);font-weight:600">${CCUtils.esc(String(v))}</td></tr>`).join('')}
                </table>
              </div>
            </div>
            <div class="cc-panel">
              <div class="cc-panel-header"><span class="cc-panel-title">Tipo de cambio</span></div>
              <div class="cc-panel-body" style="font-size:12.5px;color:var(--cc-text-2)">
                <div style="margin-bottom:4px"><strong>Fuente:</strong> ${CCUtils.esc(cfg.tc_fuente||'QoriCash')}</div>
                <div style="margin-bottom:4px"><strong>Vigencia comercial:</strong> ${cfg.tc_vigencia_min||120} min</div>
                <div style="margin-bottom:4px"><strong>Umbral de advertencia:</strong> ${cfg.tc_umbral_advertencia_min||90} min sin actualización</div>
                <div><strong>Umbral de bloqueo:</strong> ${cfg.tc_umbral_bloqueo_min||120} min — envíos suspendidos</div>
                ${cfg.tc_nota ? `<div style="margin-top:8px;padding:8px;background:var(--cc-bg-2);border-radius:6px;font-size:11px;color:var(--cc-text-3)">${CCUtils.esc(cfg.tc_nota)}</div>` : ''}
              </div>
            </div>
          </div>
          <div class="cc-impact-panel cc-panel">
            <div class="cc-panel-header"><span class="cc-panel-title">Capacidad de campaña</span></div>
            <div class="cc-panel-body">
              <div style="font-size:11px;color:var(--cc-text-3);margin-bottom:8px">${CCUtils.num(cfg.total_bloques||4)} bloques · cuota ${CCUtils.num(cfg.cuota_por_bandeja||25)}/bandeja × 3</div>
              <div style="font-size:22px;font-weight:800;color:var(--cc-text)">${CCUtils.num(cfg.emails_por_jornada_total||cfg.emails_por_jornada||75)}</div>
              <div style="font-size:11px;color:var(--cc-text-3)">envíos por jornada (total)</div>
              <div style="margin-top:12px;font-size:22px;font-weight:800;color:var(--cc-text)">${CCUtils.num((cfg.emails_por_jornada_total||cfg.emails_por_jornada||75) * (cfg.jornadas_mes||21))}</div>
              <div style="font-size:11px;color:var(--cc-text-3)">estimado mensual (${cfg.jornadas_mes||21} jornadas)</div>
              <div style="margin-top:12px;font-size:22px;font-weight:800;color:var(--cc-text)">${CCUtils.num(cfg.empresas_por_campana||600)}</div>
              <div style="font-size:11px;color:var(--cc-text-3)">registros por campaña</div>
              ${cfg.cuota_nota ? `<div style="margin-top:10px;padding:8px;background:var(--cc-bg-2);border-radius:6px;font-size:10.5px;color:var(--cc-text-3)">${CCUtils.esc(cfg.cuota_nota)}</div>` : ''}
            </div>
          </div>
        </div>`;
      CCState.applyBanners(result, el);
    });
  },

  /* ── SALUD ───────────────────────────────────────────────── */
  _salud_concPeriod: 'mes',

  salud() {
    const elCards    = CCUtils.el('cc-health-cards');
    const elConc     = CCUtils.el('cc-conc-body');
    const elEntrega  = CCUtils.el('cc-entrega-body');
    const elAlertas  = CCUtils.el('cc-alertas-body');
    const elLog      = CCUtils.el('cc-log-body');

    CCState.loading(elCards,   'Cargando servicios...');
    CCState.loading(elConc,    'Cargando diversificación...');
    CCState.loading(elEntrega, 'Cargando entregabilidad...');
    CCState.loading(elAlertas, 'Cargando alertas...');
    CCState.loading(elLog,     'Cargando eventos...');

    Promise.all([
      CCAPI.get('salud'),
      CCAPI.get('entregabilidad'),
      CCAPI.get('alertas'),
      CCAPI.get('concentracion'),
    ]).then(([resS, resE, resA, resC]) => {
      CCViews._renderSaludCards(elCards, resS);
      CCViews._renderEntregabilidad(elEntrega, resE);
      CCViews._renderAlertas(elAlertas, resA);
      CCViews._renderLog(elLog, resS);
      CCViews._renderConcentracion(elConc, resC);

      /* Wiring toggle periodo */
      document.querySelectorAll('[data-cc-conc-period]').forEach(btn => {
        btn.addEventListener('click', () => {
          CCViews._salud_concPeriod = btn.dataset.ccConcPeriod;
          document.querySelectorAll('[data-cc-conc-period]').forEach(b => b.classList.toggle('active', b === btn));
          CCViews._renderConcentracion(elConc, resC);
        });
      });
    });
  },

  _renderSaludCards(el, result) {
    if (!el) return;
    if (result.state !== 'ok') return CCViews._stateDispatch(el, result, 'salud');
    const svcs = result.data.servicios || [];
    const rebPerm = result.data.rebotes_permanentes || 0;
    const supres  = result.data.supresiones || 0;
    const activasCnt = result.data.alertas_activas || 0;
    const estadoLblMap = {activo:'OK', observacion:'Observación', alerta:'Alerta', error:'Error'};
    el.innerHTML = svcs.map(s => {
      const cls = s.estado === 'activo' ? 'cc-svc-ok' : s.estado === 'observacion' ? 'cc-svc-obs' : s.estado === 'alerta' ? 'cc-svc-warn' : 'cc-svc-err';
      const lbl = estadoLblMap[s.estado] || s.estado;
      return `
        <div class="cc-svc-card${s.alerta?' has-alert':''}">
          <div class="cc-svc-icon"><i class="bi ${s.icono||'bi-gear'}"></i></div>
          <div style="flex:1;min-width:0">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
              <div class="cc-svc-name">${CCUtils.esc(s.nombre)}</div>
              <div class="cc-svc-status ${cls}">${CCUtils.dot(s.estado)} ${CCUtils.esc(lbl)}</div>
            </div>
            <div class="cc-svc-detail">${CCUtils.esc(s.metrica||'')}</div>
            ${s.alerta ? `<div class="cc-svc-alert-note"><i class="bi bi-exclamation-triangle" style="font-size:10px"></i> ${CCUtils.esc(s.alerta)}</div>` : ''}
            <div class="cc-svc-time">Act. ${CCUtils.esc(s.ultima||'—')}</div>
          </div>
        </div>`;
    }).join('') + `
      <div class="cc-svc-card">
        <div class="cc-svc-icon"><i class="bi bi-funnel"></i></div>
        <div style="flex:1;min-width:0">
          <div class="cc-svc-name">Supresiones activas</div>
          <div class="cc-svc-detail">${CCUtils.num(rebPerm)} rebotes permanentes · ${CCUtils.num(supres)} bajas</div>
          <div class="cc-svc-time">Excluidos de próximas jornadas</div>
        </div>
      </div>`;
  },

  _renderAlertas(el, result) {
    if (!el) return;
    if (result.state === 'error') return CCState.error(el, result.path);
    const alertas = (result.state === 'ok' ? result.data.alertas : []) || [];
    if (alertas.length === 0) {
      el.innerHTML = `<div style="padding:16px;text-align:center;font-size:12px;color:var(--cc-text-4)"><i class="bi bi-check2-circle" style="margin-right:5px"></i>Sin alertas activas</div>`;
      return;
    }
    el.innerHTML = alertas.map(a => `
      <div class="cc-alert-item">
        <i class="bi ${CCUtils.esc(a.icono||'bi-info-circle')}" style="color:${a.nivel==='warn'?'var(--cc-amber)':a.nivel==='error'?'var(--cc-red)':'var(--cc-q)'};flex-shrink:0;margin-top:2px"></i>
        <div style="flex:1;min-width:0">
          <div style="font-size:13px;font-weight:600;color:var(--cc-text);margin-bottom:4px">
            ${CCUtils.esc(a.titulo)}
            <span style="font-size:11px;color:var(--cc-text-4);font-weight:400;margin-left:5px">${CCUtils.esc(a.hora||'')}</span>
          </div>
          <div class="cc-alert-mica"><span class="cc-alert-mica-label">Motivo</span><span class="cc-alert-mica-val">${CCUtils.esc(a.motivo||a.detalle||'')}</span></div>
          <div class="cc-alert-mica"><span class="cc-alert-mica-label">Impacto</span><span class="cc-alert-mica-val">${CCUtils.esc(a.impacto||'')}</span></div>
          <div class="cc-alert-mica cc-alert-accion"><span class="cc-alert-mica-label">Acción</span><span class="cc-alert-mica-val">${CCUtils.esc(a.accion||'')}</span></div>
        </div>
        <button class="cc-alert-dismiss" onclick="this.closest('.cc-alert-item').remove()"><i class="bi bi-x"></i></button>
      </div>`).join('');
  },

  _renderLog(el, result) {
    if (!el) return;
    if (result.state !== 'ok' || !result.data.log) return;
    el.innerHTML = (result.data.log||[]).map(ev => `
      <div class="cc-log-row">
        <span class="cc-log-hora">${CCUtils.esc(ev.hora)}</span>
        ${CCUtils.dot(ev.nivel==='ok'?'ok':'blue')}
        <div>
          <div class="cc-log-evento">${CCUtils.esc(ev.evento)}</div>
          <div class="cc-log-detalle">${CCUtils.esc(ev.detalle||'')}</div>
        </div>
      </div>`).join('');
  },

  _renderConcentracion(el, result) {
    if (!el) return;
    if (result.state === 'error') return CCState.error(el, result.path);
    if (result.state === 'noperm') return CCState.noperm(el);
    if (result.state !== 'ok')    return CCState.empty(el, 'Sin datos de diversificación.');

    const c   = result.data;
    const pd  = c[CCViews._salud_concPeriod] || c.mes || {};
    const top3pct = pd.concentracion_top3_pct || 0;
    const color   = top3pct >= (c.umbral_riesgo_pct||30) ? 'var(--cc-red)'
                  : top3pct >= (c.umbral_alerta_pct||15) ? 'var(--cc-amber)'
                  : 'var(--cc-green)';
    const estadoMap = {saludable:'Diversificación saludable',observacion:'En observación',riesgo_elevado:'Riesgo elevado',sin_datos:'Sin datos'};

    const alert = top3pct >= (c.umbral_riesgo_pct||30)
      ? `<div class="cc-conc-alert cc-conc-alert-risk"><i class="bi bi-exclamation-triangle-fill"></i>Concentración elevada en top-3 dominios (${top3pct.toFixed(1)}%). Riesgo de impacto masivo si un proveedor aplica penalización.</div>`
      : top3pct >= (c.umbral_alerta_pct||15)
      ? `<div class="cc-conc-alert cc-conc-alert-obs"><i class="bi bi-exclamation-circle"></i>Top-3 dominios en ${top3pct.toFixed(1)}% — sobre umbral de observación. Diversificación recomendada.</div>`
      : '';

    const domTabla = pd.top_dominios && pd.top_dominios.length > 0 ? `
      <div style="font-size:10.5px;font-weight:600;color:var(--cc-text-4);text-transform:uppercase;letter-spacing:.06em;margin:8px 0 4px">Top dominios</div>
      <table class="cc-conc-table">
        <thead><tr><th>Dominio</th><th>Tipo</th><th style="text-align:right">Envíos</th><th style="text-align:right">%</th><th style="width:80px"></th></tr></thead>
        <tbody>${(pd.top_dominios||[]).map(d => {
          const dcolor = d.pct>=(c.umbral_riesgo_pct||30)?'var(--cc-red)':d.pct>=(c.umbral_alerta_pct||15)?'var(--cc-amber)':'var(--cc-text-2)';
          const barW = pd.top_dominios[0] ? Math.round((d.pct/pd.top_dominios[0].pct)*100) : 0;
          return `<tr>
            <td class="cc-conc-dom">${CCUtils.esc(d.dominio)}</td>
            <td style="font-size:11px;color:var(--cc-text-4)">${CCUtils.esc(d.tipo||'')}</td>
            <td style="text-align:right;font-size:12px">${d.n||0}</td>
            <td style="text-align:right;font-size:12px;font-weight:600;color:${dcolor}">${(d.pct||0).toFixed(1)}%</td>
            <td><div class="cc-conc-bar-bg"><div class="cc-conc-bar-fill" style="width:${barW}%;background:${dcolor}"></div></div></td>
          </tr>`;
        }).join('')}</tbody>
      </table>` : (pd.nota ? `<div style="font-size:12px;color:var(--cc-text-4);font-style:italic;margin-top:8px">${CCUtils.esc(pd.nota)}</div>` : '');

    el.innerHTML = `
      <div class="cc-conc-kpi-row">
        <div class="cc-conc-kpi"><div class="cc-conc-kpi-val">${CCUtils.num(pd.empresas_contactadas||0)}</div><div class="cc-conc-kpi-lbl">Empresas alcanzadas</div></div>
        <div class="cc-conc-kpi"><div class="cc-conc-kpi-val">${CCUtils.num(pd.dominios_unicos||0)}</div><div class="cc-conc-kpi-lbl">Dominios únicos</div></div>
        <div class="cc-conc-kpi"><div class="cc-conc-kpi-val" style="color:${color}">${top3pct.toFixed(1)}%</div><div class="cc-conc-kpi-lbl">Top-3 dominios</div></div>
        <div class="cc-conc-kpi"><div class="cc-conc-kpi-val" style="font-size:12px;color:${color};padding-top:4px">${CCUtils.esc(estadoMap[pd.estado]||pd.estado||'—')}</div><div class="cc-conc-kpi-lbl">Estado</div></div>
      </div>
      ${alert}${domTabla}
      <div style="font-size:11px;color:var(--cc-text-4);margin-top:4px">Umbral observación: ${c.umbral_alerta_pct||15}% · Umbral riesgo: ${c.umbral_riesgo_pct||30}%</div>`;
  },

  _renderEntregabilidad(el, result) {
    if (!el) return;
    if (result.state === 'error') return CCState.error(el, result.path);
    if (result.state === 'noperm') return CCState.noperm(el);
    if (result.state !== 'ok')    return CCState.empty(el, 'Sin datos de entregabilidad.');

    const e = result.data;
    const tilesDef = [
      {key:'rebotes_permanentes', icon:'bi-x-circle'},
      {key:'rebotes_temporales',  icon:'bi-clock-history'},
      {key:'bloqueos_politica',   icon:'bi-shield-x'},
      {key:'sin_clasificar',      icon:'bi-question-circle'},
      {key:'supresiones',         icon:'bi-slash-circle', noPct:true},
    ];
    const tiles = tilesDef.map(t => {
      const d = e[t.key];
      if (!d) return '';
      return `
        <div class="cc-em em-${d.nivel||'saludable'}">
          <div class="cc-em-head"><i class="bi ${t.icon} cc-em-icon"></i><span class="cc-em-cat">${CCUtils.esc(d.categoria||t.key)}</span></div>
          <div class="cc-em-tasa">${t.noPct ? CCUtils.num(d.total) : `${(d.tasa_pct||0).toFixed(1)}%`}</div>
          <div class="cc-em-total">${CCUtils.num(d.total||0)} en el mes</div>
          ${!t.noPct ? CCUtils.levelBadge(d.nivel) : ''}
          <div class="cc-em-desc">${CCUtils.esc(d.descripcion||'')}</div>
        </div>`;
    }).join('');

    const bandejas = (e.bandejas||[]).map(b => {
      let pctTxt, pctTitle;
      if (!b.gmail_id_disponible) {
        pctTxt   = '—';
        pctTitle = 'Sin gmail_message_id en el período — valor no disponible';
      } else if (b.cobertura_documental_pct != null && b.cobertura_documental_pct < 99.9) {
        // Cobertura parcial: mostrar conteos, no porcentaje que induzca a error
        pctTxt   = `${CCUtils.num(b.aceptaciones_documentadas)} acept. · ${CCUtils.num(b.sin_evidencia_historica)} sin evidencia`;
        pctTitle = `Cobertura parcial: ${b.aceptaciones_documentadas} con gmail_message_id, ${b.sin_evidencia_historica} sin información histórica (${(b.cobertura_documental_pct||0).toFixed(1)}% cobertura documental)`;
      } else {
        pctTxt   = (b.tasa_aceptacion_pct||0).toFixed(1) + '%';
        pctTitle = 'Basado en gmail_message_id — cobertura completa';
      }
      return `
      <div class="cc-ebr">
        ${CCUtils.dot(b.estado)}
        <span class="cc-ebr-email">${CCUtils.esc(b.email)}</span>
        <span class="cc-ebr-pct" title="${pctTitle}">${pctTxt}</span>
        ${b.alerta ? `<span class="cc-ebr-alerta">${CCUtils.esc(b.alerta)}</span>` : ''}
      </div>`;
    }).join('');

    const dominios = (e.dominios_incidencia||[]).map(d =>
      `<span class="cc-badge badge-${d.nivel==='warn'?'amber':'blue'}" style="font-size:11px;padding:3px 7px;margin:2px 2px 0 0"><i class="bi bi-globe2" style="font-size:10px"></i> ${CCUtils.esc(d.dominio)} · ${CCUtils.esc(d.tipo)} (${d.n})</span>`
    ).join('');

    /* Badge de estado global */
    const badgeEl = CCUtils.el('cc-entrega-estado-badge');
    if (badgeEl) badgeEl.innerHTML = CCUtils.levelBadge(e.estado_global);
    const ultimaEl = CCUtils.el('cc-entrega-ultima');
    if (ultimaEl) ultimaEl.textContent = `Act. ${e.ultima_actualizacion||'—'}`;

    el.innerHTML = `
      <div class="cc-entrega-note">
        <i class="bi bi-info-circle"></i>
        <span>Gmail aceptó el mensaje. <strong>La entrega en la bandeja del destinatario no está confirmada</strong> sin seguimiento de lectura activo.</span>
      </div>
      <div class="cc-entrega-metrics">${tiles}</div>
      <div class="cc-entrega-bottom">
        <div>
          <div class="cc-entrega-col-label">Aceptación por bandeja</div>
          <div style="font-size:11px;color:var(--cc-text-4);margin-bottom:6px">Mensajes aceptados por Gmail por bandeja. Si la cobertura es parcial se muestran conteos (aceptadas · sin evidencia histórica) en lugar de porcentaje.</div>
          ${bandejas}
        </div>
        <div>
          <div class="cc-entrega-col-label">Dominios con incidencias</div>
          <div style="display:flex;flex-wrap:wrap">${dominios||'<span style="font-size:11px;color:var(--cc-text-4)">Sin incidencias registradas</span>'}</div>
        </div>
      </div>`;
  },

  /* ── HELPER: dispatch por estado ─────────────────────────── */
  _stateDispatch(el, result, path) {
    if (result.state === 'noperm') return CCState.noperm(el);
    if (result.state === 'empty')  return CCState.empty(el);
    return CCState.error(el, path, () => CCRouter.reload(path));
  },
};

/* ══════════════════════════════════════════════════════════
   DEBOUNCE HELPER
   ══════════════════════════════════════════════════════════ */
CCUtils._debounce = function(fn, ms) {
  let t; return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
};

/* ══════════════════════════════════════════════════════════
   MODALS — wiring close buttons
   ══════════════════════════════════════════════════════════ */
function _initModals() {
  /* Day detail */
  const dayModal = CCUtils.el('cc-modal-day');
  if (dayModal) {
    CCUtils.el('cc-modal-day-close').onclick = () => dayModal.classList.remove('open');
    dayModal.addEventListener('click', e => { if (e.target === dayModal) dayModal.classList.remove('open'); });
  }
  /* Side panel — close via button, overlay click, or Escape */
  const sp = CCUtils.el('cc-side-panel');
  if (sp) {
    const closeBtn = CCUtils.el('cc-side-panel-close');
    const overlay  = CCUtils.el('cc-side-panel-overlay');
    if (closeBtn) closeBtn.onclick = () => CCViews._closePanel();
    if (overlay)  overlay.onclick  = () => CCViews._closePanel();
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && sp.classList.contains('open')) CCViews._closePanel();
    });
  }
}

/* ══════════════════════════════════════════════════════════
   EXPORT & INIT
   ══════════════════════════════════════════════════════════ */
const CC = { Router: CCRouter, Views: CCViews, Utils: CCUtils, Controls: CCControls, Toast: CCToast, Confirm: CCConfirm };
window.CC = CC;

document.addEventListener('DOMContentLoaded', () => {
  _initModals();
  CCRouter.init();
});

}(window));
