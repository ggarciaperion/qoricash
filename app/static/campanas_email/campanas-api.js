/**
 * QORICASH — CENTRO DE CAMPAÑAS EMAIL
 * Capa de datos — Fase 14C
 *
 * Modos:
 *   demo        → llama a /api/campanas/* en el servidor local de pruebas
 *                 (tests/campanas_email_frontend/server.py devuelve mock data)
 *   integration → llama a los endpoints reales de Flask (feature/campanas-backend)
 *   production  → misma URL base, datos reales
 *
 * El modo se lee de #cc-app[data-mode].
 * En todos los modos el cliente JS es idéntico — solo cambia el servidor.
 *
 * Estados de petición que el cliente comunica al caller:
 *   ok       → data disponible
 *   loading  → petición en curso
 *   empty    → 200 pero sin contenido significativo
 *   error    → falla de red o respuesta >= 400
 *   stale    → datos desactualizados (backend indica updated_at > umbral)
 *   partial  → datos incompletos (backend indica partial: true)
 *   noperm   → 403
 */

'use strict';

(function (window) {
  /* ── Configuración ───────────────────────────────────────── */
  const _root = document.getElementById('cc-app');
  const MODE  = (_root && _root.dataset.mode) || 'demo';
  const BASE  = '/api/campanas';

  /* Umbral de datos desactualizados: si updated_at > STALE_MIN minutos */
  const STALE_MIN = 10;

  /* ── Cabeceras comunes ───────────────────────────────────── */
  function _headers(extra) {
    const csrf = document.querySelector('meta[name="csrf-token"]');
    return Object.assign({
      'X-Requested-With': 'XMLHttpRequest',
      'X-CSRFToken': csrf ? csrf.content : '',
    }, extra || {});
  }

  /* ── Evalúa si los datos están desactualizados ───────────── */
  function _isStale(data) {
    if (!data || !data.updated_at) return false;
    const diff = (Date.now() - new Date(data.updated_at).getTime()) / 60000;
    return diff > STALE_MIN;
  }

  /* ── Normaliza la respuesta a un resultado estándar ─────── */
  async function _parseResponse(res, path) {
    if (res.status === 403) return { state: 'noperm', path };
    if (res.status === 204) return { state: 'empty', path };
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      return { state: 'error', status: res.status, path, detail: text };
    }
    let data;
    try { data = await res.json(); }
    catch { return { state: 'error', status: res.status, path, detail: 'JSON inválido' }; }

    const state = data.partial  ? 'partial'
                : _isStale(data) ? 'stale'
                : 'ok';
    return { state, data, path };
  }

  /* ── Cliente HTTP ────────────────────────────────────────── */
  const CCAPI = {
    mode: MODE,

    /**
     * GET /api/campanas/{path}
     * Devuelve Promise<{ state, data?, status?, detail?, path }>
     */
    get(path) {
      return fetch(`${BASE}/${path}`, {
        headers: _headers(),
        credentials: 'same-origin',
      }).then(res => _parseResponse(res, path))
        .catch(err => ({ state: 'error', path, detail: err.message }));
    },

    /**
     * POST /api/campanas/{path}
     * Devuelve Promise<{ state, data?, status?, detail?, path }>
     */
    post(path, body) {
      return fetch(`${BASE}/${path}`, {
        method: 'POST',
        headers: _headers({ 'Content-Type': 'application/json' }),
        credentials: 'same-origin',
        body: JSON.stringify(body || {}),
      }).then(res => _parseResponse(res, path))
        .catch(err => ({ state: 'error', path, detail: err.message }));
    },

    /**
     * Helpers de polling para mantener datos frescos.
     * Llama callback(result) cada intervalMs ms.
     * Devuelve función de cleanup: clearPolling()
     */
    poll(path, callback, intervalMs) {
      let active = true;
      const run = () => CCAPI.get(path).then(r => { if (active) callback(r); });
      run();
      const id = setInterval(run, intervalMs || 30000);
      return () => { active = false; clearInterval(id); };
    },
  };

  /* Exponer globalmente */
  window.CCAPI = CCAPI;

}(window));
