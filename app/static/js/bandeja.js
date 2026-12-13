/**
 * bandeja.js — Bandeja Diaria QoriCash
 * Vanilla JS, sin eval(), sin Alpine. CSP-safe ('self' + 'unsafe-inline').
 * Máquina de estado: cargando → sin_entrega | generando | listo | parcial | error
 */
(function () {
  'use strict';

  /* ── Configuración ─────────────────────────────────────────────────────── */
  var POLL_MS = 5000;
  var API = {
    bandeja:  '/contenido/api/bandeja-hoy',
    generar:  '/contenido/api/generar-diario',
    aprobar:  function (id) { return '/contenido/api/propuesta/' + id + '/aprobar-diario'; },
    rechazar: function (id) { return '/contenido/api/propuesta/' + id + '/rechazar'; },
  };

  /* ── Estado interno ─────────────────────────────────────────────────────── */
  var _pollTimer  = null;
  var _generating = false;
  var _status     = 'cargando';
  var _proposals  = [];

  /* ── DOM ────────────────────────────────────────────────────────────────── */
  function el(id) { return document.getElementById(id); }

  var PANELS = ['bd-cargando', 'bd-generando', 'bd-sin-entrega', 'bd-error', 'bd-cards'];

  function showPanel(panelId) {
    PANELS.forEach(function (id) {
      var node = el(id);
      if (node) { node.hidden = (id !== panelId); }
    });
  }

  /* ── Fecha Lima ─────────────────────────────────────────────────────────── */
  function fechaHoyLima() {
    try {
      return new Intl.DateTimeFormat('es-PE', {
        timeZone: 'America/Lima',
        weekday: 'long', day: 'numeric', month: 'long', year: 'numeric',
      }).format(new Date());
    } catch (_) { return ''; }
  }

  /* ── Escape HTML/atributos ──────────────────────────────────────────────── */
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }
  function escA(s) { return String(s == null ? '' : s).replace(/"/g, '&quot;'); }

  /* ── Helpers de red ─────────────────────────────────────────────────────── */
  function netLabel(n) {
    return ({ linkedin: 'LinkedIn', instagram: 'Instagram',
              facebook: 'Facebook', reel: 'Reels' })[n] || (n || '');
  }
  function netIcon(n) {
    return ({ linkedin: 'bi-linkedin', instagram: 'bi-instagram',
              facebook: 'bi-facebook', reel: 'bi-camera-video' })[n] || 'bi-megaphone';
  }
  function badgeClass(p) {
    if (p.delivery_type === 'comercial') return 'bd-badge bd-badge-comercial';
    if (p.delivery_type === 'noticia')   return 'bd-badge bd-badge-noticia';
    return 'bd-badge bd-badge-default';
  }

  /* ── Footer de decisión ─────────────────────────────────────────────────── */
  function footerHTML(p) {
    if (p.status === 'aprobado') {
      return '<div class="bd-decision text-success">' +
             '<i class="bi bi-check-circle-fill me-1"></i>Aprobada</div>';
    }
    if (p.status === 'rechazado') {
      return '<div class="bd-decision text-danger">' +
             '<i class="bi bi-x-circle-fill me-1"></i>Rechazada</div>';
    }
    return '<div class="bd-actions">' +
           '<button class="btn-aprobar" data-pid="' + p.id + '">' +
           '<i class="bi bi-check-lg me-1"></i>Aprobar</button>' +
           '<button class="btn-rechazar" data-pid="' + p.id + '">' +
           '<i class="bi bi-x-lg me-1"></i>Rechazar</button>' +
           '</div>';
  }

  /* ── Render tarjetas ────────────────────────────────────────────────────── */
  function renderCards(proposals) {
    var grid = el('bd-grid');
    if (!grid) return;

    grid.innerHTML = proposals.map(function (p) {
      var visualSec = '';
      if (p.flow_prompt || p.visual_idea) {
        var label = p.flow_prompt ? 'Prompt de video' : 'Idea visual';
        var vcopy = escA(p.flow_prompt || p.visual_idea);
        var vtext = esc(p.flow_prompt || p.visual_idea);
        visualSec = '<div class="bd-section">' +
          '<div class="bd-section-hdr"><span>' + esc(label) + '</span>' +
          '<button class="btn-copy" data-copy="' + vcopy + '">Copiar</button></div>' +
          '<div class="bd-visual">' + vtext + '</div>' +
          '</div>';
      }
      var imgSec = p.image_url
        ? '<img src="' + escA(p.image_url) + '" alt="' + escA(p.topic) + '" class="bd-img">'
        : '';
      var ctaSec = p.cta ? '<div class="bd-cta">CTA: ' + esc(p.cta) + '</div>' : '';

      return '<div class="bd-card" data-pid="' + p.id + '">' +
        '<div class="bd-card-head">' +
          '<span class="' + badgeClass(p) + '">' + esc(p.tag || p.delivery_type || 'Propuesta') + '</span>' +
          '<span class="bd-network"><i class="bi ' + netIcon(p.network) + '"></i> ' +
            esc(netLabel(p.network)) + '</span>' +
        '</div>' +
        '<div class="bd-card-body">' +
          '<p class="bd-topic">' + esc(p.topic || '(Sin título)') + '</p>' +
          '<div class="bd-section">' +
            '<div class="bd-section-hdr"><span>Texto</span>' +
            '<button class="btn-copy" data-copy="' + escA(p.text_body) + '">Copiar</button></div>' +
            '<div class="bd-text">' + esc(p.text_body || '(vacío)') + '</div>' +
            ctaSec +
          '</div>' +
          visualSec +
          imgSec +
        '</div>' +
        '<div class="bd-card-foot" id="bd-foot-' + p.id + '">' +
          footerHTML(p) +
        '</div>' +
      '</div>';
    }).join('');

    /* Bind eventos después de insertar en el DOM */
    grid.querySelectorAll('.btn-copy').forEach(function (btn) {
      btn.addEventListener('click', function () { copiar(this.dataset.copy, this); });
    });
    grid.querySelectorAll('.btn-aprobar').forEach(function (btn) {
      btn.addEventListener('click', function () { decidir(parseInt(this.dataset.pid, 10), 'aprobar'); });
    });
    grid.querySelectorAll('.btn-rechazar').forEach(function (btn) {
      btn.addEventListener('click', function () { decidir(parseInt(this.dataset.pid, 10), 'rechazar'); });
    });
  }

  /* ── Máquina de estado ──────────────────────────────────────────────────── */
  function renderState(status, proposals, errorInfo) {
    _status    = status;
    _proposals = proposals || [];
    var hasCards = _proposals.length > 0;

    /* Ocultar error de generar cuando el estado es válido */
    var genErr = el('bd-generar-error');
    if (genErr) { genErr.hidden = true; }

    if (status === 'generando') {
      startPolling();
      if (hasCards) {
        /* Propuestas del ciclo anterior visibles durante regeneración */
        renderCards(_proposals);
        showPanel('bd-cards');
        var overlay = el('bd-cards-generando-banner');
        if (overlay) { overlay.hidden = false; }
      } else {
        showPanel('bd-generando');
      }
    } else if (status === 'listo' || status === 'parcial') {
      stopPolling();
      _generating = false;
      var overlay2 = el('bd-cards-generando-banner');
      if (overlay2) { overlay2.hidden = true; }
      if (hasCards) {
        renderCards(_proposals);
        showPanel('bd-cards');
      } else {
        showPanel('bd-sin-entrega');
      }
    } else if (status === 'error') {
      stopPolling();
      _generating = false;
      var errNode = el('bd-error-msg');
      if (errNode) { errNode.textContent = errorInfo || ''; }
      showPanel('bd-error');
    } else {
      /* sin_entrega */
      stopPolling();
      _generating = false;
      showPanel('bd-sin-entrega');
    }

    /* Restaurar botón Generar si ya no estamos generando */
    if (status !== 'generando' && !_generating) {
      var btn = el('bd-btn-generar');
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-lightning-charge-fill me-1"></i>Generar propuestas';
        btn.hidden = false;
      }
    }
  }

  /* ── Polling ────────────────────────────────────────────────────────────── */
  function startPolling() {
    if (_pollTimer) return;
    _pollTimer = setInterval(fetchStatus, POLL_MS);
  }
  function stopPolling() {
    if (_pollTimer) { clearInterval(_pollTimer); _pollTimer = null; }
  }

  function fetchStatus() {
    fetch(API.bandeja, { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        renderState(d.status, d.proposals, d.error_info || null);
      })
      .catch(function () {});
  }

  /* ── Generar propuestas ─────────────────────────────────────────────────── */
  function generar() {
    if (_generating || _status === 'generando') return;
    _generating = true;

    var btn = el('bd-btn-generar');
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>Iniciando...';
    }
    var genErr = el('bd-generar-error');
    if (genErr) { genErr.hidden = true; }

    fetch(API.generar, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.ok || d.duplicate) {
          renderState('generando', _proposals, null);
        } else {
          _generating = false;
          if (btn) {
            btn.disabled = false;
            btn.innerHTML = '<i class="bi bi-lightning-charge-fill me-1"></i>Generar propuestas';
          }
          if (genErr) {
            genErr.textContent = d.msg || 'Error al iniciar generación';
            genErr.hidden = false;
          }
        }
      })
      .catch(function () {
        _generating = false;
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = '<i class="bi bi-lightning-charge-fill me-1"></i>Generar propuestas';
        }
      });
  }

  /* ── Aprobar / Rechazar ─────────────────────────────────────────────────── */
  function decidir(pid, accion) {
    var foot = el('bd-foot-' + pid);
    if (!foot) return;
    foot.querySelectorAll('button').forEach(function (b) { b.disabled = true; });

    var url = accion === 'aprobar' ? API.aprobar(pid) : API.rechazar(pid);

    fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d.ok) {
          var p = _proposals.find(function (x) { return x.id === pid; });
          if (p) { p.status = accion === 'aprobar' ? 'aprobado' : 'rechazado'; }
          if (accion === 'aprobar') {
            foot.innerHTML = '<div class="bd-decision text-success">' +
              '<i class="bi bi-check-circle-fill me-1"></i>Aprobada</div>';
          } else {
            foot.innerHTML = '<div class="bd-decision text-danger">' +
              '<i class="bi bi-x-circle-fill me-1"></i>Rechazada</div>';
          }
        } else {
          foot.querySelectorAll('button').forEach(function (b) { b.disabled = false; });
        }
      })
      .catch(function () {
        foot.querySelectorAll('button').forEach(function (b) { b.disabled = false; });
      });
  }

  /* ── Copiar al portapapeles ──────────────────────────────────────────────── */
  function copiar(text, btn) {
    if (!text) return;
    var orig = btn.textContent;

    function done() {
      btn.textContent = '¡Copiado!';
      setTimeout(function () { btn.textContent = orig; }, 1500);
    }

    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(fallback);
    } else {
      fallback();
    }

    function fallback() {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.style.cssText = 'position:fixed;opacity:0;top:0;left:0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      try { document.execCommand('copy'); } catch (_) {}
      document.body.removeChild(ta);
      done();
    }
  }

  /* ── Bootstrap ──────────────────────────────────────────────────────────── */
  function init() {
    /* Fecha en español, zona Lima */
    var fechaEl = el('bd-fecha');
    if (fechaEl) { fechaEl.textContent = fechaHoyLima(); }

    /* Botón Generar */
    var btnGen = el('bd-btn-generar');
    if (btnGen) { btnGen.addEventListener('click', generar); }

    /* Botón Reintentar (panel de error) */
    var btnReintentar = el('bd-btn-reintentar');
    if (btnReintentar) { btnReintentar.addEventListener('click', generar); }

    /* Leer datos iniciales del DOM (sin eval) */
    var dataEl = el('bd-init-data');
    if (!dataEl) { showPanel('bd-sin-entrega'); return; }

    var status    = 'sin_entrega';
    var proposals = [];
    var errorInfo = null;

    try { status    = JSON.parse(dataEl.dataset.status);    } catch (_) {}
    try { proposals = JSON.parse(dataEl.dataset.proposals); } catch (_) {}
    try { errorInfo = JSON.parse(dataEl.dataset.error);     } catch (_) {}

    renderState(status, proposals, errorInfo);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
}());
