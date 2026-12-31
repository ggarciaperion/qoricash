/* ═══ WhatsApp Comercial — Centro Unificado JS ══════════════════════════════
   Tabs: Conversaciones | Prospectos | Campañas | Configuración
   ═══════════════════════════════════════════════════════════════════════════ */
'use strict';

(function WacApp() {

  // ── API client ────────────────────────────────────────────────────────────
  const BASE_WAC = '/whatsapp-comercial';
  const BASE_CRM = '/crm';

  const API = {
    // Lectura — usa CRM para conversaciones (tiene cliente_info completo)
    resumen:        () => _get(BASE_WAC + '/api/resumen'),
    conversaciones: () => _get(BASE_CRM + '/api/conversaciones?formato=panel'),
    mensajes:       (n) => _get(BASE_CRM + '/api/mensajes/' + enc(n) + '?formato=panel'),
    actividades:    (n) => _get(BASE_CRM + '/api/actividades/' + enc(n) + '?formato=panel'),
    novedades:      () => _get(BASE_CRM + '/api/wa-novedades'),
    prospectos:     (p) => _get(BASE_WAC + '/api/prospectos?' + new URLSearchParams(p)),
    campanas:       () => _get(BASE_WAC + '/api/campanas'),
    reactivacion:   () => ['Master','Presidente de Negocios'].includes(document.getElementById('wac-app').dataset.user)
      ? _get(BASE_CRM + '/api/wa-campana-stats') : Promise.resolve(null),
    conversiones:   () => _get('/wa-prospectos/api/dashboard/conversiones'),
    config:         () => _get(BASE_WAC + '/api/config'),
    estado:         () => _get(BASE_WAC + '/api/estado'),

    // Acciones — CRM (donde vive la lógica real)
    enviar:          (numero, mensaje, clientMsgId) => _post(BASE_CRM + '/api/enviar', {numero, mensaje, client_msg_id: clientMsgId || ''}),
    nota:            (numero, nota)             => _post(BASE_CRM + '/api/nota', {numero, texto: nota}),
    asignar:         (numero, accion) => _post(BASE_CRM + '/api/asignar', {numero, accion}),
    resolver:        (numero)                   => _post(BASE_CRM + '/api/resolver/' + enc(numero)),
    guardarContacto: (numero, nombre, empresa)  => _post(BASE_CRM + '/api/guardar-contacto', {numero, nombre, empresa}),
  };

  function enc(n) { return encodeURIComponent(n); }

  function _handleResponse(r) {
    if (r.status === 401) {
      _manejarSesionVencida();
      return Promise.reject({ok: false, error: 'auth', status: 401});
    }
    if (r.status === 403) {
      _manejarAccesoDenegado();
      return Promise.reject({ok: false, error: 'forbidden', status: 403});
    }
    const ct = r.headers.get('content-type') || '';
    // 4xx/5xx: return as API error (do NOT treat as session expiry)
    if (r.status >= 400) {
      if (ct.includes('json') || ct.includes('javascript')) {
        return r.json().catch(() => ({ok: false, error: `Error HTTP ${r.status}`}));
      }
      return Promise.resolve({ok: false, error: `Error HTTP ${r.status}`});
    }
    // 2xx non-JSON: likely a login redirect followed → session expired
    if (!ct.includes('json') && !ct.includes('javascript')) {
      _manejarSesionVencida();
      return Promise.reject({ok: false, error: 'auth', status: r.status});
    }
    return r.json().catch(() => ({ok: false, error: 'parse'}));
  }

  function _get(url) {
    return fetch(url, {credentials: 'same-origin'})
      .then(_handleResponse)
      .catch(e => {
        if (e && (e.error === 'auth' || e.error === 'forbidden')) throw e;
        return {ok: false, error: 'network'};
      });
  }

  function _csrfToken() {
    return (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  }

  function _post(url, body) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': _csrfToken()},
      body: JSON.stringify(body || {}),
    }).then(_handleResponse)
      .catch(e => {
        if (e && (e.error === 'auth' || e.error === 'forbidden')) throw e;
        return {ok: false, error: 'network'};
      });
  }

  let _sesionVencida = false;
  function _manejarSesionVencida() {
    if (_sesionVencida) return;
    _sesionVencida = true;

    // Detener polling — la sesión venció, no tiene sentido seguir consultando
    clearInterval(S.pollId);
    S.pollId = null;

    // Bloquear envíos: el asesor no debe seguir enviando con sesión vencida
    S.ready = false;
    setDisplay('wacChatInputBar', 'none');

    // Ocultar conversaciones privadas: limpiar el área de mensajes
    const area = document.getElementById('wacMensajes');
    if (area) area.innerHTML = '';

    const nextUrl = encodeURIComponent(
      '/whatsapp-comercial/' + (S.numero ? '?numero=' + encodeURIComponent(S.numero) : '')
    );
    const loginUrl = '/login?next=' + nextUrl;

    const banner = document.createElement('div');
    banner.id = 'wacSesionBanner';
    banner.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:9999;background:#1a1a2e;color:#fff;' +
      'padding:14px 20px;display:flex;align-items:center;gap:12px;box-shadow:0 2px 8px rgba(0,0,0,.4);';
    banner.innerHTML =
      '<span style="flex:1">🔒 Tu sesión ha vencido. Para continuar, inicia sesión nuevamente.</span>' +
      '<a href="' + loginUrl + '" style="color:#196BFE;font-weight:600;white-space:nowrap;text-decoration:underline;">Iniciar sesión</a>';
    document.body.prepend(banner);
  }

  function _manejarAccesoDenegado() {
    const existing = document.getElementById('wacAccesoBanner');
    if (existing) return;
    const banner = document.createElement('div');
    banner.id = 'wacAccesoBanner';
    banner.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:9999;background:#7c3aed;color:#fff;' +
      'padding:14px 20px;display:flex;align-items:center;gap:12px;box-shadow:0 2px 8px rgba(0,0,0,.4);';
    banner.innerHTML =
      '<span style="flex:1">⛔ Sin acceso: tu rol no tiene permiso para esta operación.</span>' +
      '<button onclick="this.parentNode.remove()" style="background:transparent;border:none;color:#fff;cursor:pointer;font-size:1.2em">✕</button>';
    document.body.prepend(banner);
  }

  // ── Estado global ─────────────────────────────────────────────────────────
  const S = {
    tab:        'conversaciones',
    numero:     null,
    modoNota:   false,
    botActivo:  true,
    pollId:     null,
    convs:      [],
    prospPage:  1,
    prospQ:     '',
    prospTotal: 0,
    drafts:     new Map(),   // borradores independientes por número
    modoNotaPor: new Map(),  // modo nota independiente por número
  };

  // ── Inicialización ────────────────────────────────────────────────────────
  function init() {
    // Tabs
    document.querySelectorAll('.wac-tab').forEach(btn => {
      btn.addEventListener('click', () => goTab(btn.dataset.tab));
    });

    // Búsqueda y filtro conversaciones
    const convSearch = document.getElementById('wacConvSearch');
    const convFiltro = document.getElementById('wacConvFiltro');
    if (convSearch) convSearch.addEventListener('input', debounce(() => renderConvLista(S.convs), 200));
    if (convFiltro) convFiltro.addEventListener('change', () => cargarConversaciones());

    // Acciones chat
    const btnEnviar     = document.getElementById('wacBtnEnviar');
    const inputMensaje  = document.getElementById('wacMensajeInput');
    const btnBotToggle  = document.getElementById('wacBtnBotToggle');
    const btnResolver   = document.getElementById('wacBtnResolver');
    const btnNotaToggle = document.getElementById('wacBtnNotaToggle');

    if (btnEnviar)    btnEnviar.addEventListener('click', enviarMensaje);
    if (inputMensaje) inputMensaje.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); enviarMensaje(); }
    });
    if (btnBotToggle)  btnBotToggle.addEventListener('click', toggleBot);
    if (btnResolver)   btnResolver.addEventListener('click', resolverConv);
    if (btnNotaToggle) btnNotaToggle.addEventListener('click', toggleModoNota);

    // Búsqueda prospectos
    const prospSearch = document.getElementById('wacProspSearch');
    if (prospSearch) prospSearch.addEventListener('input', debounce(() => {
      S.prospQ = prospSearch.value.trim();
      S.prospPage = 1;
      cargarProspectos();
    }, 350));

    // Cargar tab inicial
    if (!['Master', 'Presidente de Negocios'].includes(document.getElementById('wac-app').dataset.user)) {
      document.querySelector('[data-tab="conversaciones"]').style.display = 'none';
      goTab('prospectos');
      API.estado().then(actualizarEstadoGlobal);
      return;
    }
    goTab('conversaciones');
    const inicial = document.getElementById('wac-app').dataset.inicial;
    if (inicial) seleccionarConversacion(inicial);
    startPolling();
  }

  function debounce(fn, ms) {
    let t;
    return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
  }

  // ── Navegación tabs ───────────────────────────────────────────────────────
  function goTab(tab) {
    S.tab = tab;
    document.querySelectorAll('.wac-tab').forEach(b => {
      b.classList.toggle('active', b.dataset.tab === tab);
    });
    document.querySelectorAll('.wac-panel').forEach(p => {
      const isActive = p.id === 'wac-tab-' + tab;
      p.style.display = isActive ? '' : 'none';
      p.classList.toggle('active', isActive);
    });
    if (tab === 'conversaciones') cargarConversaciones();
    else if (tab === 'prospectos') cargarProspectos();
    else if (tab === 'campanas') cargarCampanas();
    else if (tab === 'configuracion') cargarConfiguracion();
  }

  // ════════════════════════════════════════════════════════════════════════
  //  TAB CONVERSACIONES
  // ════════════════════════════════════════════════════════════════════════

  async function cargarConversaciones() {
    const seq = ++listSeq;
    const data = await API.conversaciones();
    if (seq !== listSeq) return;
    const rows = Array.isArray(data) ? data : data.conversaciones || data.data;
    if (!Array.isArray(rows)) {
      setText('wacConvItems', 'No se pudo actualizar la bandeja. Comprueba tu sesión.');
      return;
    }
    S.convs = rows.slice().sort((a,b) => Number(b.estado_atencion === 'esperando') - Number(a.estado_atencion === 'esperando'));
    renderConvLista(S.convs);
    actualizarBadgeConv(S.convs);
    actualizarEstadoGlobal(await API.estado());
  }

  function renderConvLista(convs) {
    const filtroEl = document.getElementById('wacConvFiltro');
    const searchEl = document.getElementById('wacConvSearch');
    const items    = document.getElementById('wacConvItems');
    if (!items) return;

    const filtro = filtroEl ? filtroEl.value : '';
    const q      = searchEl ? searchEl.value.toLowerCase().trim() : '';

    let lista = convs || [];
    if (filtro) lista = lista.filter(c => c.estado_atencion === filtro);
    if (q) lista = lista.filter(c =>
      (c.numero  || '').toLowerCase().includes(q) ||
      (c.nombre  || '').toLowerCase().includes(q) ||
      (c.empresa || '').toLowerCase().includes(q)
    );

    if (!lista.length) {
      items.innerHTML = '<p class="wac-empty-msg">Sin conversaciones</p>';
      return;
    }

    items.innerHTML = lista.map(c => {
      const isActiva = c.numero === S.numero;
      const estadoClass = {
        esperando:   'item-esperando',
        en_atencion: 'item-atencion',
        bot:         'item-bot',
        resuelto:    'item-resuelto',
      }[c.estado_atencion] || '';
      const unread  = (c.no_leidos > 0) ? '<span class="wac-badge-unread">' + c.no_leidos + '</span>' : '';
      const nombre  = esc(c.nombre || c.empresa || fmtNum(c.numero));
      return '<div class="wac-conv-item ' + (isActiva ? 'active ' : '') + estadoClass + '" ' +
             'onclick="WacSeleccionar(\'' + esc(c.numero) + '\')" data-numero="' + esc(c.numero) + '">' +
        '<div class="wac-conv-item-top"><strong class="wac-conv-nombre">' + nombre + '</strong>' + unread + '</div>' +
        '<div class="wac-conv-item-preview">' + esc((c.ultimo_mensaje || c.ultimo || '').slice(0, 55)) + '</div>' +
        '<div class="wac-conv-item-meta">' +
          '<span class="wac-estado-pill ' + (c.estado_atencion || 'bot') + '">' + estadoLabel(c.estado_atencion) + '</span>' +
          '<small>' + (c.hora || fmtFecha(c.fecha_ultimo)) + '</small>' +
        '</div>' +
        '</div>';
    }).join('');
  }

  function actualizarBadgeConv(convs) {
    const esperando = (convs || []).filter(c => c.estado_atencion === 'esperando').length;
    const badge = document.getElementById('wacBadgeConv');
    const badgeUnif = document.getElementById('waBadgeUnif');
    if (badge) { badge.style.display = esperando > 0 ? '' : 'none'; badge.textContent = esperando; }
    if (badgeUnif) { badgeUnif.style.display = esperando > 0 ? '' : 'none'; badgeUnif.textContent = esperando; }
  }

  let viewSeq = 0, listSeq = 0, msgSeq = 0;
  const sending = new Set();
  const draftKey = () => S.numero + (S.modoNota ? '/nota' : '/mensaje');

  function saveDraft() {
    if (!S.numero) return;
    const value = document.getElementById('wacMensajeInput').value;
    if (value) S.drafts.set(draftKey(), value);
    else S.drafts.delete(draftKey());
    S.modoNotaPor.set(S.numero, S.modoNota);
  }

  function syncEditor() {
    const input = document.getElementById('wacMensajeInput');
    const send = document.getElementById('wacBtnEnviar');
    const label = S.modoNota ? 'Guardar nota interna' : 'Enviar mensaje';
    input.value = S.drafts.get(draftKey()) || '';
    input.disabled = send.disabled = sending.has(draftKey());
    input.placeholder = S.modoNota ? 'Nota privada para el equipo' : 'Escribe un mensaje de WhatsApp…';
    send.setAttribute('aria-label', label);
    send.title = label;
    send.innerHTML = S.modoNota ? 'Guardar nota' : 'Enviar';
    setDisplay('wacNotaModeIndicator', S.modoNota ? '' : 'none');
    document.getElementById('wacBtnNotaToggle').classList.toggle('wac-btn-active', S.modoNota);
  }

  async function seleccionarConversacion(numero) {
    if (!/^\+?[1-9]\d{7,14}$/.test(numero)) return;
    if (/^9\d{8}$/.test(numero)) numero = '51' + numero;
    if (!numero.startsWith('+')) numero = '+' + numero;
    saveDraft();
    const seq = ++viewSeq;
    ++msgSeq;
    S.numero = numero;
    S.modoNota = S.modoNotaPor.get(numero) || false;
    S.ready = false;
    syncEditor();
    setText('wacMensajesArea', 'Cargando conversación…');
    setText('wacFichaContenido', 'Cargando ficha…');
    setText('wacChatEstadoBadge', '');
    setText('wacBotLabel', '…');

    // Marcar activo
    document.querySelectorAll('.wac-conv-item').forEach(el => {
      el.classList.toggle('active', el.dataset.numero === numero);
    });

    // Mostrar UI
    setDisplay('wacChatEmpty', 'none');
    setDisplay('wacChatHeader', '');
    setDisplay('wacChatInputBar', 'none');
    setDisplay('wacConvFicha', '');
    document.getElementById('wacBtnBotToggle').disabled = true;

    // Placeholder en header
    setText('wacChatNumero', fmtNum(numero));
    setText('wacChatNombre', '...');

    // Mostrar cada bloque al llegar. Ninguna respuesta anterior puede habilitar el chat.
    const history = API.mensajes(numero).then(data => {
      if (seq !== viewSeq) return false;
      if (!Array.isArray(data.mensajes)) {
        setText('wacMensajesArea', 'No se pudo cargar el historial. Vuelve a seleccionar el contacto.');
        return false;
      }
      renderMensajes(data);
      const area = document.getElementById('wacMensajesArea');
      area.scrollTop = area.scrollHeight;
      return true;
    });
    const profile = API.actividades(numero).then(data => {
      if (seq !== viewSeq) return false;
      if (!data.ok || !data.bot?.ok) {
        setText('wacFichaContenido', 'No se pudo cargar la ficha. Vuelve a seleccionar el contacto.');
        return false;
      }
      renderFichaComercial(data, data.bot, numero);
      actualizarHeaderChat(data, data.bot);
      document.getElementById('wacFichaNombre').disabled = true;
      document.querySelector('#wacFichaContenido button').disabled = true;
      return true;
    });
    const [historyOK, profileOK] = await Promise.all([history, profile]);
    if (seq !== viewSeq || !historyOK || !profileOK) return;
    S.ready = true;
    document.getElementById('wacFichaNombre').disabled = false;
    document.querySelector('#wacFichaContenido button').disabled = false;
    document.getElementById('wacBtnBotToggle').disabled = false;
    setDisplay('wacChatInputBar', '');
  }

  function renderMensajes(data) {
    const area = document.getElementById('wacMensajesArea');
    if (!area) return;
    const msgs = data.mensajes || data.data || [];
    if (!msgs.length) {
      area.innerHTML = '<p class="wac-empty-msg">Sin mensajes en este número</p>';
      return;
    }
    area.innerHTML = msgs.map(m => {
      const esSal  = m.direccion === 'saliente';
      const esNota = m.direccion === 'interna' || m.tipo === 'nota_interna' || m.tipo === 'nota' || m.origen === 'nota';
      const cls    = esNota ? 'wac-msg wac-msg-nota' : (esSal ? 'wac-msg wac-msg-out' : 'wac-msg wac-msg-in');
      const texto  = esc(m.contenido || m.mensaje || '');
      const hora   = fmtFechaHora(m.created_at || m.fecha);
      const _tickIcon = {enviado: '⏳', entregado: '✓', leido: '✓✓', fallido: '❌'};
      const _tickCls  = {enviado: 'wac-tick-sent', entregado: 'wac-tick-delivered', leido: 'wac-tick-read', fallido: 'wac-tick-failed'};
      const entrega = (esSal && m.estado_entrega)
        ? '<small class="wac-entrega ' + (_tickCls[m.estado_entrega] || '') + '">' + (_tickIcon[m.estado_entrega] || esc(m.estado_entrega)) + '</small>'
        : '';
      return '<div class="' + cls + '">' +
        (esNota ? '<div class="wac-nota-label">📌 Nota interna</div>' : '') +
        '<div class="wac-msg-bubble">' + texto + '</div>' +
        '<div class="wac-msg-meta"><small>' + hora + '</small>' + entrega + '</div>' +
        '</div>';
    }).join('');
  }

  function seguimientoLabel(ciclo) {
    if (!ciclo) return '—';
    if (ciclo.bloqueo === 'respondio') return 'Respondió · seguimiento detenido';
    if (ciclo.bloqueo === 'descanso') return 'Descanso hasta ' + fmtFecha(ciclo.hasta);
    return Number(ciclo.contactos) + ' de ' + Number(ciclo.limite) + ' entregados';
  }

  function renderFichaComercial(dataAct, dataBotSt, numero) {
    const f = document.getElementById('wacFichaContenido');
    if (!f) return;

    const ci   = (dataAct && dataAct.cliente_info) ? dataAct.cliente_info : {};
    const sess = (dataAct && dataAct.sesion)        ? dataAct.sesion       : {};
    const camps = (dataAct && dataAct.campanas)     ? dataAct.campanas     : [];
    const bot  = dataBotSt || {};

    const nombre  = sess.nombre_guardado  || ci.nombre       || '';
    const empresa = sess.empresa_guardada || ci.razon_social  || '';
    const tipo = ci.tipo || (dataAct.ok && !ci.nombre ? 'contacto_nuevo' : 'desconocido');

    const tipoLabel = {
      cliente:          '🟢 Cliente registrado',
      prospecto:        '🔵 Prospecto (Sheet)',
      sheet_only:       '🔵 Prospecto',
      contacto_nuevo:   '⚪ Contacto nuevo',
      requiere_revision:'🟡 Requiere revisión',
      desconocido:      '⚫ No identificado',
    }[tipo] || esc(tipo);

    const histCamps = camps.slice(0, 3).map(c =>
      '<div class="wac-ficha-row">' +
        '<span>' + fmtFecha(c.fecha_envio || c.fecha) + '</span>' +
        '<span class="wac-tag-small ' + (c.respondio ? 'wac-tag-ok' : '') + '">' +
          (c.respondio ? 'Respondió' : ({fallido: 'Fallido', leido: 'Leído', entregado: 'Entregado', enviado: 'Enviado'}[c.estado] || 'Pendiente')) +
        '</span>' +
      '</div>'
    ).join('') || '<p class="wac-empty-msg small">Sin contactos WA registrados</p>';

    f.innerHTML =
      '<div class="wac-ficha-seccion">' +
        '<div class="wac-ficha-tipo">' + tipoLabel + '</div>' +
        '<div class="wac-ficha-nombre-wrap">' +
          '<input type="text" class="wac-ficha-input" id="wacFichaNombre" value="' + esc(nombre) + '" placeholder="Nombre...">' +
        '</div>' +
        '<div class="wac-ficha-numero-wa">📱 ' + fmtNum(numero) + '</div>' +
        (empresa ? '<div class="wac-ficha-empresa">🏢 ' + esc(empresa) + '</div>' : '') +
        (ci.ruc || (ci.doc_tipo === 'RUC' ? ci.doc : '')
          ? '<div class="wac-ficha-ruc small">RUC: '  + esc(ci.ruc || ci.doc) + '</div>'
          : (ci.doc ? '<div class="wac-ficha-ruc small">' + esc(ci.doc_tipo || 'Doc') + ': ' + esc(ci.doc) + '</div>' : '')) +
        (ci.email ? '<div class="wac-ficha-email small">✉ '   + esc(ci.email) + '</div>' : '') +
      '</div>' +
      '<div class="wac-ficha-seccion">' +
        '<div class="wac-ficha-seccion-title">Estado chatbot</div>' +
        '<div class="wac-ficha-row"><span>Bot activo</span>' +
          '<span class="wac-tag-small ' + (!bot.bot_pausado ? 'wac-tag-ok' : 'wac-tag-off') + '">' +
            (!bot.bot_pausado ? 'Sí' : 'Pausado') + '</span></div>' +
        '<div class="wac-ficha-row"><span>Atención</span>' +
          '<span class="wac-tag-small">' + estadoLabel(bot.estado_atencion) + '</span></div>' +
      '</div>' +
      '<div class="wac-ficha-seccion">' +
        '<div class="wac-ficha-seccion-title">Últimos registros de campaña</div>' +
        '<div class="wac-ficha-row">' + esc(seguimientoLabel(dataAct.seguimiento)) + '</div>' +
        histCamps +
      '</div>' +
      (sess.notas
        ? '<div class="wac-ficha-seccion"><div class="wac-ficha-seccion-title">Notas</div><p class="small">' + esc(sess.notas) + '</p></div>'
        : '') +
      '<div class="wac-ficha-actions">' +
        '<button class="wac-btn wac-btn-sm wac-btn-outline" onclick="WacGuardarContacto()">' +
          '<i class="bi bi-floppy"></i> Guardar ficha' +
        '</button>' +
      '</div>';
  }

  function actualizarHeaderChat(dataMsgs, dataBotSt) {
    const sess = dataMsgs.sesion_info || dataMsgs.sesion || {};
    const bot  = dataBotSt || {};
    const nombre = sess.nombre_guardado || sess.empresa_guardada || S.convs.find(c => c.numero === S.numero)?.nombre || fmtNum(S.numero);

    setText('wacChatNombre', nombre);
    setText('wacChatNumero', fmtNum(S.numero));

    const estadoBadge = document.getElementById('wacChatEstadoBadge');
    if (estadoBadge) {
      const estado = bot.estado_atencion || 'bot';
      estadoBadge.textContent  = estadoLabel(estado);
      estadoBadge.className    = 'wac-estado-badge wac-estado-' + estado.replace(/_/g, '-');
    }

    S.botActivo = !bot.bot_pausado;
    S.accion = bot.estado_atencion === 'en_atencion' && bot.bot_pausado ? 'devolver' : 'tomar';
    setText('wacBotLabel', S.accion === 'tomar' ? 'Tomar chat' : 'Devolver al bot');
    const btnBot = document.getElementById('wacBtnBotToggle');
    if (btnBot) btnBot.classList.toggle('wac-btn-active', !S.botActivo);

    const input = document.getElementById('wacMensajeInput');
    if (input) input.placeholder = S.modoNota
      ? 'Escribe una nota interna (solo visible para operadores)...'
      : 'Escribe un mensaje de WhatsApp...';
  }

  async function refreshMessages(follow = false) {
    if (!S.ready) return;
    const seq = ++msgSeq;
    const data = await API.mensajes(S.numero);
    if (seq !== msgSeq || !Array.isArray(data.mensajes)) return;
    const area = document.getElementById('wacMensajesArea');
    const nearEnd = area.scrollHeight - area.scrollTop - area.clientHeight < 60;
    const oldTop = area.scrollTop;
    renderMensajes(data);
    area.scrollTop = follow || nearEnd ? area.scrollHeight : oldTop;
  }

  async function enviarMensaje() {
    if (!S.numero || !S.ready) return;
    const input = document.getElementById('wacMensajeInput');
    const texto = input.value.trim();
    const key = draftKey(), destinatario = S.numero, nota = S.modoNota;
    if (!texto || sending.has(key)) return;
    const clientMsgId = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : '';
    sending.add(key);
    input.value = '';
    S.drafts.delete(key);
    syncEditor();
    try {
      const res = await (nota ? API.nota(destinatario, texto) : API.enviar(destinatario, texto, clientMsgId));
      if (!(res.ok || res.success || res.enviado)) {
        S.drafts.set(key, texto);
        const motivo = res.ventana_cerrada
          ? 'La ventana de 24 horas ha cerrado — el cliente no ha escrito recientemente.\n\nUsa el botón "Iniciar Conversación" para contactarlo mediante una plantilla.'
          : (res.error || 'No se pudo enviar el mensaje.');
        alert(motivo + '\n\nSe conservó el borrador.');
      } else if (destinatario === S.numero) {
        if (!nota && res.estado_atencion === 'en_atencion') {
          S.botActivo = false;
          S.accion = 'devolver';
          setText('wacBotLabel', 'Devolver al bot');
        }
        await refreshMessages(true);
      }
    } catch (e) {
      // auth/forbidden throws (from _post re-throw): preserve draft so asesor doesn't lose text
      if (e && (e.error === 'auth' || e.error === 'forbidden')) {
        S.drafts.set(key, texto);
      }
    } finally {
      sending.delete(key);
      if (key === draftKey()) syncEditor();
    }
  }

  async function toggleBot() {
    if (!S.ready) return;
    const seq = viewSeq;
    const btn = document.getElementById('wacBtnBotToggle');
    btn.disabled = true;
    const res = await API.asignar(S.numero, S.accion);
    if (seq !== viewSeq) return;
    btn.disabled = false;
    if (res.ok) await seleccionarConversacion(S.numero);
    else alert(res.error || 'No se pudo actualizar la atención.');
  }

  async function resolverConv() {
    if (!S.ready || !confirm('¿Marcar esta conversación como resuelta?')) return;
    const seq = viewSeq;
    const res = await API.resolver(S.numero);
    if (seq !== viewSeq) return;
    if (!res.ok) return alert('No se pudo resolver la conversación.');
    saveDraft();
    ++viewSeq;
    ++msgSeq;
    S.numero = null;
    S.ready = false;
    for (const id of ['wacChatHeader','wacChatInputBar','wacConvFicha']) setDisplay(id, 'none');
    setDisplay('wacChatEmpty', '');
    setText('wacMensajesArea', '');
    await cargarConversaciones();
  }

  function toggleModoNota() {
    if (!S.ready) return;
    saveDraft();
    S.modoNota = !S.modoNota;
    syncEditor();
  }

  async function guardarContacto() {
    if (!S.ready) return;
    const nombre = document.getElementById('wacFichaNombre').value.trim();
    if (!nombre) return;
    const seq = viewSeq;
    const res = await API.guardarContacto(S.numero, nombre);
    if (seq !== viewSeq) return;
    if (res.ok || res.success) {
      setText('wacChatNombre', nombre);
      cargarConversaciones();
    } else alert('No se pudo guardar el nombre.');
  }

  // ════════════════════════════════════════════════════════════════════════
  //  TAB PROSPECTOS
  // ════════════════════════════════════════════════════════════════════════

  let prospectosSeq = 0;
  async function cargarProspectos() {
    const seq = ++prospectosSeq;
    const data = await API.prospectos({q: S.prospQ, page: S.prospPage, per_page: 50});
    if (seq !== prospectosSeq) return;
    if (!data.ok) {
      setText('wacProspTotal', 'No se pudieron actualizar los prospectos');
      document.getElementById('wacProspBody').replaceChildren();
      document.getElementById('wacProspPager').replaceChildren();
      return;
    }

    S.prospTotal = data.total || 0;
    setText('wacProspTotal', S.prospTotal.toLocaleString('es-PE') + ' prospectos');

    const tbody = document.getElementById('wacProspBody');
    if (!tbody) return;

    if (!data.prospectos || !data.prospectos.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="wac-empty-msg">Sin resultados</td></tr>';
      renderPager();
      return;
    }

    tbody.innerHTML = data.prospectos.map(p =>
      '<tr class="wac-prosp-row" onclick="WacAbrirProspecto(\'' + esc(p.numero) + '\')" style="cursor:pointer;">' +
        '<td>' + fmtNum(p.numero) + '</td>' +
        '<td>' + esc(p.nombre || '') + '</td>' +
        '<td>' + esc(p.empresa || '') + '</td>' +
        '<td>' + esc(p.rubro || '') + '</td>' +
        '<td><span class="wac-tag-small ' + (p.wa_validado === 'con_wa' ? 'wac-tag-ok' : '') + '">' +
          esc(p.wa_validado || '—') + '</span></td>' +
        '<td>' + esc(p.resultado || '—') + '</td>' +
        '<td>' + (p.opt_out_wa || p.no_contactar ? 'No contactar' : esc(seguimientoLabel(p.seguimiento))) + '<br><small>' + fmtFecha(p.fecha_wa) + '</small></td>' +
      '</tr>'
    ).join('');

    renderPager();
  }

  function renderPager() {
    const pager = document.getElementById('wacProspPager');
    if (!pager) return;
    const totalPages = Math.ceil(S.prospTotal / 50);
    if (totalPages <= 1) { pager.innerHTML = ''; return; }
    pager.innerHTML =
      '<button class="wac-pager-btn" onclick="WacProspPage(' + (S.prospPage - 1) + ')"' +
        (S.prospPage <= 1 ? ' disabled' : '') + '>‹</button>' +
      '<span style="font-size:.85rem;">Página ' + S.prospPage + ' de ' + totalPages + '</span>' +
      '<button class="wac-pager-btn" onclick="WacProspPage(' + (S.prospPage + 1) + ')"' +
        (S.prospPage >= totalPages ? ' disabled' : '') + '>›</button>';
  }

  function abrirProspecto(numero) {
    if (!['Master', 'Presidente de Negocios'].includes(document.getElementById('wac-app').dataset.user)) return;
    goTab('conversaciones');
    seleccionarConversacion(numero);
  }

  // ════════════════════════════════════════════════════════════════════════
  //  TAB CAMPAÑAS
  // ════════════════════════════════════════════════════════════════════════

  async function cargarCampanas() {
    const [resumen, campData, react, conv] = await Promise.all([
      API.resumen(),
      API.campanas(),
      API.reactivacion(),
      API.conversiones(),
    ]);

    // KPIs
    if (resumen && resumen.ok) {
      setText('wacKpiEnviados',  (resumen.campanas   && resumen.campanas.enviados_este_mes  != null) ? resumen.campanas.enviados_este_mes  : '—');
      setText('wacKpiTotal',     (resumen.prospectos && resumen.prospectos.total            != null) ? resumen.prospectos.total            : '—');
      setText('wacKpiConWa',     (resumen.prospectos && resumen.prospectos.con_wa           != null) ? resumen.prospectos.con_wa           : '—');
      setText('wacKpiEsperando', (resumen.conversaciones && resumen.conversaciones.esperando_asesor != null) ? resumen.conversaciones.esperando_asesor : '—');
    }

    // Tabla campañas
    const tbody = document.getElementById('wacCampBody');
    if (tbody && campData && campData.ok && campData.campanas && campData.campanas.length) {
      tbody.innerHTML = campData.campanas.map(c =>
        '<tr>' +
          '<td>' + esc(c.campana || '—') + '</td>' +
          '<td>' + (c.total || 0) + '</td>' +
          '<td>' + (c.respondidos || 0) + '</td>' +
          '<td>' + (c.tasa_respuesta || 0) + '%</td>' +
          '<td>' + fmtFecha(c.inicio) + '</td>' +
          '<td>' + fmtFecha(c.fin) + '</td>' +
        '</tr>'
      ).join('');
    } else if (tbody) {
      tbody.innerHTML = '<tr><td colspan="6" class="wac-empty-msg">Sin campañas registradas</td></tr>';
    }

    // Panel Motor Reactivación
    const reactPanel = document.getElementById('wacReactivacionPanel');
    if (reactPanel) {
      if (react && react.ok) {
        reactPanel.innerHTML =
          '<div class="wac-kpi-card"><div class="wac-kpi-label">Enviados hoy</div><div class="wac-kpi-val">' + (react.reactivaciones_hoy != null ? react.reactivaciones_hoy : '—') + '</div></div>' +
          '<div class="wac-kpi-card"><div class="wac-kpi-label">Secuencia 1</div><div class="wac-kpi-val">' + (react.por_secuencia?.[1] != null ? react.por_secuencia?.[1] : '—') + '</div></div>' +
          '<div class="wac-kpi-card"><div class="wac-kpi-label">Secuencia 2</div><div class="wac-kpi-val">' + (react.por_secuencia?.[2] != null ? react.por_secuencia?.[2] : '—') + '</div></div>' +
          '<div class="wac-kpi-card"><div class="wac-kpi-label">Opt-outs</div><div class="wac-kpi-val">' + (react.total_opt_out != null ? react.total_opt_out : '—') + '</div></div>';
      } else {
        reactPanel.innerHTML = '<p class="wac-empty-msg">Motor de reactivación sin datos disponibles</p>';
      }
    }

    // Embudo conversión
    const convPanel = document.getElementById('wacCampConvPanel');
    if (convPanel) {
      if (conv && conv.ok) {
        const e = conv.embudo || {};
        convPanel.innerHTML =
          row('Base total',   e.total_base)  +
          row('Contactados',  e.contactados) +
          row('Respondieron', e.respondidos) +
          row('Interesados',  e.interesados) +
          row('Clientes en la base', e.convertidos);
      } else {
        convPanel.innerHTML = '<p class="wac-empty-msg">Sin datos de conversión</p>';
      }
    }
  }

  function row(label, val) {
    return '<div class="wac-embudo-row"><span>' + label + '</span><strong>' + (val != null ? val : '—') + '</strong></div>';
  }

  // ════════════════════════════════════════════════════════════════════════
  //  TAB CONFIGURACIÓN
  // ════════════════════════════════════════════════════════════════════════

  async function cargarConfiguracion() {
    const [configData, estadoData] = await Promise.all([API.config(), API.estado()]);

    const motorDiv = document.getElementById('wacConfigMotor');
    if (motorDiv && (!configData.ok || !estadoData.ok)) {
      motorDiv.textContent = 'Configuración sin confirmar';
    } else if (motorDiv) {
      const c   = (configData && configData.config) ? configData.config : {};
      const mkt = estadoData && estadoData.marketing_enabled;
      motorDiv.innerHTML =
        cfgRow('Marketing WA',       '<span class="wac-tag-small ' + (mkt ? 'wac-tag-ok' : 'wac-tag-off') + '">' + (mkt ? 'Activo' : 'Desactivado') + '</span>') +
        cfgRow('Pausa manual',        c.pausa_activa ? 'Activa' : 'Inactiva') +
        cfgRow('Horario',             (esc(c.hora_inicio || '—')) + ' – ' + (esc(c.hora_fin || '—'))) +
        cfgRow('Presupuesto mensual', 'S/ ' + (esc(String(c.presupuesto_mensual_soles ?? '—')))) +
        cfgRow('Seguimiento', Number(c.limite) + ' entregas · ' + Number(c.descanso) + ' días de descanso') +
        cfgRow('Modo motor',          (estadoData && estadoData.modo) ? estadoData.modo : 'fase1');
    }

    const estadoDiv = document.getElementById('wacConfigEstado');
    if (estadoDiv && !estadoData.ok) {
      estadoDiv.textContent = 'Estado sin confirmar';
    } else if (estadoDiv) {
      const mkt2 = estadoData.marketing_enabled;
      estadoDiv.innerHTML =
        cfgRow('Marketing habilitado', '<span class="wac-tag-small ' + (mkt2 ? 'wac-tag-ok' : 'wac-tag-off') + '">' + (mkt2 ? 'Sí' : 'No') + '</span>') +
        cfgRow('Pausa activa',          estadoData.pausa_activa ? 'Sí' : 'No') +
        cfgRow('Motor',                 estadoData.modo || '—');
    }

    actualizarEstadoGlobal(estadoData);
  }

  function cfgRow(key, val) {
    return '<div class="wac-config-row"><span class="wac-config-key">' + key + '</span><span class="wac-config-val">' + val + '</span></div>';
  }

  function actualizarEstadoGlobal(estadoData) {
    const badge = document.getElementById('wacEstadoGlobal');
    const texto = document.getElementById('wacEstadoTexto');
    if (!badge || !texto) return;
    if (!estadoData?.ok) { texto.textContent = 'Estado sin confirmar'; return; }
    if (estadoData.marketing_enabled && estadoData.pausa_activa) {
      badge.className = 'wac-estado-badge wac-estado-pausa';
      texto.textContent = 'Prospección en pausa';
      return;
    }
    if (estadoData.marketing_enabled) {
      badge.className = 'wac-estado-badge wac-estado-ok';
      texto.textContent = 'Marketing habilitado';
    } else {
      badge.className = 'wac-estado-badge wac-estado-off';
      texto.textContent = 'Marketing desactivado';
    }
  }

  // ── POLLING ───────────────────────────────────────────────────────────────
  function startPolling() {
    clearInterval(S.pollId);
    S.pollId = setInterval(async () => {
      const data = await API.novedades();
      if (data && (data.ok || data.no_leidos !== undefined)) {
        const esperando = data.esperando_asesor || 0;
        const badge = document.getElementById('waBadgeUnif');
        if (badge) { badge.style.display = esperando > 0 ? '' : 'none'; badge.textContent = esperando; }
        const badgeConv = document.getElementById('wacBadgeConv');
        if (badgeConv) { badgeConv.style.display = esperando > 0 ? '' : 'none'; badgeConv.textContent = esperando; }
        if ((data.no_leidos > 0 || data.nuevos_mensajes > 0) && S.tab === 'conversaciones') {
          await cargarConversaciones();
          if (S.ready && S.tab === 'conversaciones' && !document.hidden &&
              S.convs.some(c => c.numero === S.numero && c.no_leidos > 0)) {
            await refreshMessages();
          }
        }
      }
    }, 15000);
  }

  // ── Helpers ───────────────────────────────────────────────────────────────
  function esc(s) {
    if (s == null) return '';
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtNum(n) {
    if (!n) return '—';
    const d = String(n).replace(/\D/g, '');
    if (d.length === 11 && d.startsWith('51')) {
      return '+51 ' + d.slice(2, 5) + ' ' + d.slice(5, 8) + ' ' + d.slice(8);
    }
    return String(n);
  }

  function fmtFecha(iso) {
    if (!iso) return '—';
    try { return new Date(iso).toLocaleDateString('es-PE'); } catch { return String(iso); }
  }

  function fmtFechaHora(iso) {
    if (!iso) return '';
    try {
      return new Date(iso).toLocaleString('es-PE', {
        hour: '2-digit', minute: '2-digit',
        day: '2-digit', month: '2-digit',
      });
    } catch { return String(iso); }
  }

  function estadoLabel(e) {
    return {
      bot:         'Bot',
      esperando:   'Espera asesor',
      en_atencion: 'En atención',
      resuelto:    'Resuelto',
    }[e] || e || '—';
  }

  function setText(id, val) {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  }

  function setDisplay(id, val) {
    const el = document.getElementById(id);
    if (el) el.style.display = val;
  }

  // ── Funciones globales (onclick HTML inline) ──────────────────────────────
  window.WacSeleccionar    = (n) => seleccionarConversacion(n);
  window.WacGuardarContacto = guardarContacto;
  window.WacAbrirProspecto = (n) => abrirProspecto(n);
  window.WacProspPage      = (p) => { S.prospPage = p; cargarProspectos(); };

  // ── Arranque ──────────────────────────────────────────────────────────────
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

})();
