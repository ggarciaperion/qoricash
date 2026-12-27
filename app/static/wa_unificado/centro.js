/* ═══ WhatsApp Comercial — Centro Unificado JS ══════════════════════════════
   Tabs: Conversaciones | Prospectos | Campañas | Configuración
   ═══════════════════════════════════════════════════════════════════════════ */

'use strict';

(function WacApp() {

  // ── API client ────────────────────────────────────────────────────────────
  const BASE = '/whatsapp-comercial';
  const API = {
    get: (path) => fetch(BASE + path, { credentials: 'same-origin' }).then(r => r.json()),
    resumen:         () => API.get('/api/resumen'),
    conversaciones:  () => API.get('/api/conversaciones'),
    mensajes:        (n) => API.get(`/api/mensajes/${encodeURIComponent(n)}`),
    prospectos:      (params) => API.get(`/api/prospectos?${new URLSearchParams(params)}`),
    campanas:        () => API.get('/api/campanas'),
    config:          () => API.get('/api/config'),
    estado:          () => API.get('/api/estado'),
    novedades:       (desde) => API.get(`/api/novedades-conv?desde_id=${desde}`),
  };

  // ── Estado ────────────────────────────────────────────────────────────────
  let _tabActivo      = 'conversaciones';
  let _convActiva     = null;
  let _convUltimoId   = 0;
  let _prospPage      = 1;
  let _prospQ         = '';
  let _pollInterval   = null;
  let _searchTimer    = null;

  // ── Init ──────────────────────────────────────────────────────────────────
  document.addEventListener('DOMContentLoaded', () => {
    _bindTabs();
    _bindConvSearch();
    _bindProspSearch();
    _loadTab('conversaciones');
    _startPolling();
    _loadEstado();
  });

  // ── Tabs ──────────────────────────────────────────────────────────────────
  function _bindTabs() {
    document.querySelectorAll('.wac-tab').forEach(btn => {
      btn.addEventListener('click', () => {
        const tab = btn.dataset.tab;
        document.querySelectorAll('.wac-tab').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        document.querySelectorAll('.wac-panel').forEach(p => p.style.display = 'none');
        const panel = document.getElementById(`wac-tab-${tab}`);
        if (panel) panel.style.display = '';
        if (tab !== _tabActivo) {
          _tabActivo = tab;
          _loadTab(tab);
        }
      });
    });
  }

  function _loadTab(tab) {
    if (tab === 'conversaciones') _loadConversaciones();
    if (tab === 'prospectos')     _loadProspectos(1, _prospQ);
    if (tab === 'campanas')       _loadCampanas();
    if (tab === 'configuracion')  _loadConfig();
  }

  // ── Estado badge ──────────────────────────────────────────────────────────
  function _loadEstado() {
    API.estado().then(d => {
      const badge = document.getElementById('wacEstadoBadge');
      const txt   = document.getElementById('wacEstadoTexto');
      if (!badge || !txt) return;
      badge.className = 'wac-estado-badge';
      if (!d.ok) { badge.classList.add('wac-estado-off'); txt.textContent = 'Error'; return; }
      if (!d.marketing_enabled) {
        badge.classList.add('wac-estado-off'); txt.textContent = 'Marketing OFF';
      } else if (d.pausa_activa) {
        badge.classList.add('wac-estado-pausa'); txt.textContent = `Pausado (${d.modo})`;
      } else {
        badge.classList.add('wac-estado-ok'); txt.textContent = `Activo · ${d.modo}`;
      }
    }).catch(() => {});
  }

  // ── Conversaciones ────────────────────────────────────────────────────────
  function _loadConversaciones() {
    API.conversaciones().then(d => {
      if (!d.ok) return;
      _renderConvList(d.conversaciones);
      if (d.conversaciones.length > 0) {
        _convUltimoId = Math.max(...d.conversaciones.map((_, i) => i));
      }
    }).catch(() => {});
  }

  function _renderConvList(convs) {
    const container = document.getElementById('wacConvItems');
    if (!container) return;
    const q = (document.getElementById('wacConvSearch')?.value || '').toLowerCase();
    const filtered = q
      ? convs.filter(c => c.numero.includes(q) || (c.nombre || '').toLowerCase().includes(q))
      : convs;

    if (!filtered.length) {
      container.innerHTML = '<div class="wac-loading">Sin conversaciones</div>';
      return;
    }
    container.innerHTML = filtered.map(c => `
      <div class="wac-conv-item ${_convActiva === c.numero ? 'active' : ''}"
           data-numero="${_esc(c.numero)}">
        <div class="wac-conv-item-meta">
          <span class="wac-conv-item-numero">${_esc(c.numero)}</span>
          <span class="wac-estado-pill ${_esc(c.estado_atencion)}">${_estadoLabel(c.estado_atencion)}</span>
        </div>
        ${c.nombre ? `<div class="wac-conv-item-nombre">${_esc(c.nombre)}${c.empresa ? ' · ' + _esc(c.empresa) : ''}</div>` : ''}
        <div class="wac-conv-item-meta">
          <span class="wac-conv-item-preview">${_esc((c.ultimo_mensaje || '').slice(0, 50))}</span>
          <span class="wac-conv-item-time">${_relTime(c.fecha)}</span>
        </div>
      </div>
    `).join('');

    container.querySelectorAll('.wac-conv-item').forEach(el => {
      el.addEventListener('click', () => _abrirConv(el.dataset.numero));
    });
  }

  function _abrirConv(numero) {
    _convActiva = numero;
    document.querySelectorAll('.wac-conv-item').forEach(el => {
      el.classList.toggle('active', el.dataset.numero === numero);
    });
    const panel = document.getElementById('wacChatPanel');
    if (!panel) return;
    panel.innerHTML = '<div class="wac-loading"><i class="bi bi-arrow-repeat"></i> Cargando mensajes...</div>';
    API.mensajes(numero).then(d => {
      if (!d.ok) { panel.innerHTML = '<div class="wac-loading">Error al cargar mensajes</div>'; return; }
      _renderChat(panel, d);
    }).catch(() => {
      panel.innerHTML = '<div class="wac-loading">Error de red</div>';
    });
  }

  function _renderChat(panel, d) {
    const sess = d.sesion || {};
    panel.innerHTML = `
      <div class="wac-chat-header">
        <div>
          <div class="wac-chat-numero">${_esc(_convActiva)}</div>
          <div class="wac-chat-nombre">
            ${sess.nombre ? _esc(sess.nombre) : ''}
            ${sess.empresa ? ' · ' + _esc(sess.empresa) : ''}
          </div>
        </div>
        <span class="wac-estado-pill ${_esc(sess.estado_atencion || 'bot')}">${_estadoLabel(sess.estado_atencion || 'bot')}</span>
      </div>
      <div class="wac-chat-msgs" id="wacChatMsgs">
        ${d.mensajes.map(m => `
          <div>
            <div class="wac-msg ${_esc(m.direccion || 'entrante')}">${_esc(m.contenido || '')}</div>
            <div class="wac-msg-time" style="text-align:${m.direccion === 'saliente' ? 'right' : 'left'}">${_fmtDate(m.fecha)}</div>
          </div>
        `).join('')}
      </div>
    `;
    const msgs = document.getElementById('wacChatMsgs');
    if (msgs) msgs.scrollTop = msgs.scrollHeight;
  }

  function _bindConvSearch() {
    const inp = document.getElementById('wacConvSearch');
    if (!inp) return;
    inp.addEventListener('input', () => {
      clearTimeout(_searchTimer);
      _searchTimer = setTimeout(() => _loadConversaciones(), 250);
    });
  }

  // ── Prospectos ────────────────────────────────────────────────────────────
  function _loadProspectos(page, q) {
    _prospPage = page;
    _prospQ    = q || '';
    const tbody = document.getElementById('wacProspBody');
    const total = document.getElementById('wacProspTotal');
    if (tbody) tbody.innerHTML = '<tr><td colspan="7" class="wac-loading"><i class="bi bi-arrow-repeat"></i> Cargando...</td></tr>';

    API.prospectos({ page, per_page: 50, q: _prospQ }).then(d => {
      if (!d.ok) return;
      if (total) total.textContent = `${d.total} prospectos`;
      if (!tbody) return;
      if (!d.prospectos.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="wac-loading">Sin resultados</td></tr>';
        _renderPager(0, 1);
        return;
      }
      tbody.innerHTML = d.prospectos.map(p => `
        <tr>
          <td>${_esc(p.numero)}</td>
          <td>${_esc(p.nombre)}</td>
          <td>${_esc(p.empresa)}</td>
          <td>${_esc(p.rubro)}</td>
          <td>${_waChip(p.wa_validado)}</td>
          <td>${_esc(p.resultado)}</td>
          <td>${p.fecha_wa ? _fmtDate(p.fecha_wa) : '—'}</td>
        </tr>
      `).join('');
      _renderPager(d.total, page);
    }).catch(() => {});
  }

  function _renderPager(total, page) {
    const pager = document.getElementById('wacProspPager');
    if (!pager) return;
    const pages = Math.ceil(total / 50);
    if (pages <= 1) { pager.innerHTML = ''; return; }
    let html = '';
    if (page > 1) html += `<button class="wac-pager-btn" data-page="${page - 1}">‹ Anterior</button>`;
    html += `<span class="wac-pager-btn active">${page} / ${pages}</span>`;
    if (page < pages) html += `<button class="wac-pager-btn" data-page="${page + 1}">Siguiente ›</button>`;
    pager.innerHTML = html;
    pager.querySelectorAll('[data-page]').forEach(btn => {
      btn.addEventListener('click', () => _loadProspectos(parseInt(btn.dataset.page), _prospQ));
    });
  }

  function _bindProspSearch() {
    const inp = document.getElementById('wacProspSearch');
    if (!inp) return;
    inp.addEventListener('input', () => {
      clearTimeout(_searchTimer);
      _searchTimer = setTimeout(() => _loadProspectos(1, inp.value.trim()), 350);
    });
  }

  // ── Campañas ──────────────────────────────────────────────────────────────
  function _loadCampanas() {
    Promise.all([API.campanas(), API.resumen()]).then(([cd, rd]) => {
      if (rd.ok) {
        _setKpi('wacKpiEnviados',  rd.campanas?.enviados_este_mes ?? '—');
        _setKpi('wacKpiTotal',     rd.prospectos?.total ?? '—');
        _setKpi('wacKpiConWa',     rd.prospectos?.con_wa ?? '—');
        _setKpi('wacKpiEsperando', rd.conversaciones?.esperando_asesor ?? '—');
      }
      if (!cd.ok) return;
      const tbody = document.getElementById('wacCampBody');
      if (!tbody) return;
      if (!cd.campanas.length) {
        tbody.innerHTML = '<tr><td colspan="6" class="wac-loading">Sin campañas registradas</td></tr>';
        return;
      }
      tbody.innerHTML = cd.campanas.map(c => `
        <tr>
          <td>${_esc(c.campana || '—')}</td>
          <td>${c.total}</td>
          <td>${c.respondidos}</td>
          <td>${c.tasa_respuesta}%</td>
          <td>${c.inicio ? _fmtDate(c.inicio) : '—'}</td>
          <td>${c.fin ? _fmtDate(c.fin) : '—'}</td>
        </tr>
      `).join('');
    }).catch(() => {});
  }

  // ── Configuración ─────────────────────────────────────────────────────────
  function _loadConfig() {
    Promise.all([API.config(), API.estado()]).then(([cd, ed]) => {
      const motorDiv = document.getElementById('wacConfigMotor');
      const estadoDiv = document.getElementById('wacConfigEstado');
      if (motorDiv && cd.ok) {
        const cfg = cd.config;
        motorDiv.innerHTML = Object.keys(cfg).length ? Object.entries(cfg).map(([k, v]) => `
          <div class="wac-config-row">
            <span class="wac-config-key">${_esc(k)}</span>
            <span class="wac-config-val">${_esc(String(v))}</span>
          </div>
        `).join('') : '<div class="wac-loading">Sin configuración</div>';
      }
      if (estadoDiv && ed.ok) {
        estadoDiv.innerHTML = `
          <div class="wac-config-row">
            <span class="wac-config-key">Marketing</span>
            <span class="wac-config-val" style="color:${ed.marketing_enabled ? '#22c55e' : '#ef4444'}">${ed.marketing_enabled ? 'ACTIVO' : 'DESACTIVADO'}</span>
          </div>
          <div class="wac-config-row">
            <span class="wac-config-key">Modo</span>
            <span class="wac-config-val">${_esc(ed.modo)}</span>
          </div>
          <div class="wac-config-row">
            <span class="wac-config-key">Pausa activa</span>
            <span class="wac-config-val" style="color:${ed.pausa_activa ? '#f59e0b' : '#94a3b8'}">${ed.pausa_activa ? 'SÍ' : 'No'}</span>
          </div>
        `;
      }
    }).catch(() => {});
  }

  // ── Polling ───────────────────────────────────────────────────────────────
  function _startPolling() {
    _pollInterval = setInterval(() => {
      API.novedades(_convUltimoId).then(d => {
        if (!d.ok) return;
        const badge = document.getElementById('wacBadgeConv');
        if (badge) {
          const n = d.esperando_asesor || 0;
          badge.style.display = n > 0 ? '' : 'none';
          badge.textContent = n;
        }
        if (d.nuevos > 0 && _tabActivo === 'conversaciones') {
          _convUltimoId = d.ultimo_id;
          _loadConversaciones();
          if (_convActiva) _abrirConv(_convActiva);
        }
      }).catch(() => {});
    }, 15000);
  }

  // ── Helpers ───────────────────────────────────────────────────────────────
  function _esc(s) {
    return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }

  function _estadoLabel(s) {
    const m = { bot: 'Bot', esperando: 'Esperando', en_atencion: 'En atención', resuelto: 'Resuelto' };
    return m[s] || s || '—';
  }

  function _waChip(v) {
    if (v === 'con_wa')  return '<span style="color:#22c55e;font-weight:600">✓ Válido</span>';
    if (v === 'sin_wa')  return '<span style="color:#ef4444">✗ Sin WA</span>';
    if (v === 'error')   return '<span style="color:#f59e0b">? Error</span>';
    return '<span style="color:#94a3b8">—</span>';
  }

  function _relTime(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    const diff = (Date.now() - d) / 1000;
    if (diff < 60)   return 'ahora';
    if (diff < 3600) return `${Math.floor(diff / 60)}m`;
    if (diff < 86400)return `${Math.floor(diff / 3600)}h`;
    return d.toLocaleDateString('es-PE', { day: '2-digit', month: '2-digit' });
  }

  function _fmtDate(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    return d.toLocaleString('es-PE', {
      day: '2-digit', month: '2-digit', year: 'numeric',
      hour: '2-digit', minute: '2-digit',
    });
  }

  function _setKpi(id, val) {
    const el = document.getElementById(id);
    if (el) el.textContent = val.toLocaleString?.() ?? val;
  }

})();
