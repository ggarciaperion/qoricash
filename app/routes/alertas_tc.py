"""
Módulo Alertas TC — QoriCash Trading V2
Vista admin de alertas de tipo de cambio creadas en qoricash.pe
Visible para: Master

Notificaciones WhatsApp:
  - Se usan templates aprobados por Meta (qoricash_alerta_tc) → sin ventana de 24h.
  - Se notifica cuando /api/trigger detecta alertas disparadas en la respuesta de qoricashweb.
  - qoricashweb también puede llamar directamente a POST /alertas-tc/api/notificar con
    el secreto CRON_SECRET para notificar en tiempo real sin esperar el trigger manual.
"""
import os
import requests
import logging
from flask import Blueprint, render_template, jsonify, request
from flask_login import login_required
from app.utils.decorators import require_role

alertas_tc_bp = Blueprint('alertas_tc', __name__, url_prefix='/alertas-tc')
logger = logging.getLogger(__name__)

_WEB_URL    = lambda: os.environ.get('QORICASH_WEB_URL', 'https://www.qoricash.pe')
_SECRET     = lambda: os.environ.get('CRON_SECRET', '')


def _fetch_admin_data():
    """Obtiene alertas + lastCheck desde el endpoint admin de qoricashweb."""
    try:
        resp = requests.get(
            f'{_WEB_URL()}/api/alertas/admin',
            params={'secret': _SECRET()},
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json()
            # Support both old format (list) and new format ({alertas, lastCheck})
            if isinstance(data, list):
                return data, None, None
            return data.get('alertas', []), data.get('lastCheck'), None
        return [], None, f'Error {resp.status_code} desde qoricashweb'
    except Exception as e:
        return [], None, str(e)


@alertas_tc_bp.route('/')
@login_required
@require_role('Master')
def index():
    alertas, last_check, error = _fetch_admin_data()

    # Obtener TC actual para mostrar en el dashboard
    try:
        from app.models.exchange_rate import ExchangeRate
        rates   = ExchangeRate.get_current_rates()
        tc_compra = rates.get('compra')
        tc_venta  = rates.get('venta')
    except Exception:
        tc_compra = tc_venta = None

    total      = len(alertas)
    prospectos = sum(1 for a in alertas if a.get('esProspecto'))
    clientes   = total - prospectos
    activas    = sum(1 for a in alertas if a.get('activa'))
    disparadas = sum(1 for a in alertas if a.get('notificada'))

    return render_template(
        'alertas_tc/index.html',
        alertas=alertas,
        error=error,
        total=total,
        cnt_prospectos=prospectos,
        cnt_clientes=clientes,
        cnt_activas=activas,
        cnt_disparadas=disparadas,
        last_check=last_check,
        tc_compra=tc_compra,
        tc_venta=tc_venta,
    )


@alertas_tc_bp.route('/api/data')
@login_required
@require_role('Master')
def api_data():
    """Endpoint AJAX para refrescar la tabla sin recargar la página."""
    alertas, last_check, error = _fetch_admin_data()
    if error:
        return jsonify({'success': False, 'error': error}), 502
    return jsonify({'success': True, 'alertas': alertas, 'lastCheck': last_check})


def _enviar_wa_alertas_disparadas(fired: list, tc_compra: float, tc_venta: float):
    """
    Envía WhatsApp a cada alerta disparada usando la plantilla qoricash_alerta_tc.
    fired: lista de dicts con claves nombre, telefono, tipo, tcObjetivo (opcionales).
    Llama de forma no-bloqueante vía eventlet.spawn_n.
    """
    if not fired:
        return
    try:
        from app.services.wa_bot import wa_notify_alerta_tc
        import eventlet as _ev
        from flask import current_app

        def _send_all():
            with current_app.app_context():
                for alerta in fired:
                    nombre   = (alerta.get('nombre') or alerta.get('name') or 'Cliente').split()[0]
                    telefono = alerta.get('telefono') or alerta.get('phone') or ''
                    tipo_raw = (alerta.get('tipo') or alerta.get('type') or 'compra').lower()
                    tipo     = 'Compra' if tipo_raw == 'compra' else 'Venta'
                    tc_obj   = alerta.get('tcObjetivo') or alerta.get('objetivo') or ''
                    # tc_actual proviene de la alerta si está disponible; fallback al TC del ciclo
                    tc_act   = alerta.get('tcActual') or (tc_compra if tipo_raw == 'compra' else tc_venta)
                    if not telefono:
                        logger.warning(f'[AlertasTC] Alerta sin teléfono — skipping WA: {alerta}')
                        continue
                    wa_notify_alerta_tc(
                        nombre=str(nombre),
                        telefono=str(telefono),
                        tipo=tipo,
                        tc_objetivo=f'{float(tc_obj):.4f}' if tc_obj else '—',
                        tc_actual=f'{float(tc_act):.4f}' if tc_act else '—',
                    )

        _ev.spawn_n(_send_all)
    except Exception as e:
        logger.error(f'[AlertasTC] Error preparando WA para alertas disparadas: {e}')


@alertas_tc_bp.route('/api/trigger', methods=['POST'])
@login_required
@require_role('Master')
def api_trigger():
    """
    Dispara manualmente la verificación de alertas TC en qoricashweb.
    Si la respuesta incluye alertas disparadas (campo 'fired'), envía WA a cada una.
    """
    try:
        from app.models.exchange_rate import ExchangeRate
        rates  = ExchangeRate.get_current_rates()
        compra = float(rates.get('compra') or 0)
        venta  = float(rates.get('venta')  or 0)
        if not compra or not venta:
            return jsonify({'success': False, 'error': 'TC no disponible'}), 400

        resp = requests.post(
            f'{_WEB_URL()}/api/alertas/check',
            json={'compra': compra, 'venta': venta},
            timeout=20,
        )
        if resp.status_code == 200:
            result = resp.json()
            fired  = result.get('fired') or []
            logger.info(f'[AlertasTC] Trigger manual: {len(fired)} alertas disparadas')
            if fired:
                _enviar_wa_alertas_disparadas(fired, compra, venta)
            return jsonify({'success': True, 'result': result,
                            'wa_notificadas': len(fired),
                            'tc': {'compra': compra, 'venta': venta}})
        return jsonify({'success': False, 'error': f'HTTP {resp.status_code}'}), 502
    except Exception as e:
        logger.error(f'[AlertasTC] Error en trigger: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@alertas_tc_bp.route('/api/notificar', methods=['POST'])
def api_notificar():
    """
    Webhook interno: qoricashweb llama a este endpoint en tiempo real cuando
    detecta alertas disparadas, sin esperar el trigger manual del operador.

    Autenticación: campo 'secret' en el body JSON debe coincidir con CRON_SECRET.

    Body esperado:
    {
      "secret": "<CRON_SECRET>",
      "fired": [
        {
          "nombre":     "Juan Pérez",
          "telefono":   "51999999999",
          "tipo":       "compra",
          "tcObjetivo": 3.70,
          "tcActual":   3.68
        }
      ],
      "compra": 3.68,
      "venta":  3.72
    }
    """
    data   = request.get_json(silent=True) or {}
    secret = data.get('secret', '')
    if not secret or secret != _SECRET():
        return jsonify({'success': False, 'error': 'Unauthorized'}), 401

    fired  = data.get('fired') or []
    compra = float(data.get('compra') or 0)
    venta  = float(data.get('venta')  or 0)

    if not fired:
        return jsonify({'success': True, 'wa_notificadas': 0})

    _enviar_wa_alertas_disparadas(fired, compra, venta)
    logger.info(f'[AlertasTC] Webhook notificar: {len(fired)} alertas → WA encoladas')
    return jsonify({'success': True, 'wa_notificadas': len(fired)})
