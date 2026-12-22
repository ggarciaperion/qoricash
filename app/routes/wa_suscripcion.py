"""
wa_suscripcion.py — Rutas de suscripción WA Fase 2.

ESTADO: Implementado — desactivado en producción.
Activar con: WA_SUSCRIPCIONES_ACTIVAS=true (solo desarrollo/staging).

Rutas:
  GET  /wa-prospectos/suscripcion              Formulario web de suscripción
  POST /wa-prospectos/suscripcion              Procesar formulario web
  GET  /wa-prospectos/suscripcion/confirmar/<token>  Página de confirmación (clic en email)
  POST /wa-prospectos/suscripcion/confirmar/<token>  Confirmación explícita (double opt-in)
  GET  /wa-prospectos/suscripcion/baja         Formulario de baja
  POST /wa-prospectos/suscripcion/baja         Procesar baja
"""
import logging
import os

from flask import Blueprint, jsonify, render_template_string, request

from app.extensions import csrf
from app.services import wa_suscripcion_service as suscripcion_svc
from app.services.meta_wa_config import normalize_phone_9d

log = logging.getLogger(__name__)

wa_suscripcion_bp = Blueprint('wa_suscripcion', __name__,
                               url_prefix='/wa-prospectos/suscripcion')

# ── Template HTML mínimo (producción usará template real) ─────────────────────

_FORM_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"><title>Qoricash — Suscripción WhatsApp</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  body{font-family:sans-serif;max-width:480px;margin:40px auto;padding:20px}
  .btn{background:#16a34a;color:#fff;padding:12px 24px;border:none;border-radius:6px;cursor:pointer;width:100%}
  .input{width:100%;padding:10px;border:1px solid #d1d5db;border-radius:6px;margin-bottom:12px;box-sizing:border-box}
  .check-row{display:flex;align-items:flex-start;gap:8px;margin-bottom:12px}
  .check-row input{margin-top:3px;flex-shrink:0}
  .alert{padding:12px;border-radius:6px;margin-bottom:16px}
  .alert-ok{background:#dcfce7;color:#15803d}
  .alert-err{background:#fee2e2;color:#991b1b}
  small{color:#6b7280;font-size:0.85rem}
</style>
</head>
<body>
{% if mensaje %}
  <div class="alert {{ 'alert-ok' if ok else 'alert-err' }}">{{ mensaje }}</div>
{% endif %}
<h2>Recibe el tipo de cambio por WhatsApp</h2>
<p>Ingresa tu número de celular para recibir el tipo de cambio de Qoricash.</p>
<form method="post">
  <input type="hidden" name="version_texto" value="{{ version }}">
  <input class="input" type="tel" name="numero" placeholder="+51 9XX XXX XXX"
         required value="{{ numero or '' }}">

  <div class="check-row">
    <!-- Casilla NO premarcada — requerimiento de consentimiento libre -->
    <input type="checkbox" id="acepta" name="acepta_marketing" value="1">
    <label for="acepta">
      Acepto recibir el tipo de cambio de Qoricash por WhatsApp
      (máx. 1 mensaje semanal). Puedo cancelar en cualquier momento.
      <a href="{{ politica_url }}" target="_blank">Política de privacidad</a>.
    </label>
  </div>

  <button class="btn" type="submit">Registrar preferencia</button>
</form>
<small>{{ version }}</small>
</body>
</html>"""

_CONFIRM_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"><title>Qoricash — Confirmar suscripción</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  body{font-family:sans-serif;max-width:480px;margin:40px auto;padding:20px;text-align:center}
  .btn{background:#16a34a;color:#fff;padding:12px 24px;border:none;border-radius:6px;cursor:pointer}
  .alert{padding:12px;border-radius:6px;margin:16px 0}
  .alert-ok{background:#dcfce7;color:#15803d}
  .alert-err{background:#fee2e2;color:#991b1b}
</style>
</head>
<body>
{% if resultado %}
  <div class="alert {{ 'alert-ok' if resultado.ok else 'alert-err' }}">
    {{ resultado.mensaje or resultado.error }}
  </div>
{% else %}
  <h2>Confirmar suscripción WhatsApp</h2>
  <p>Haz clic en el botón para confirmar tu suscripción al tipo de cambio de Qoricash.</p>
  {% if valido %}
    <form method="post">
      <button class="btn" type="submit">✅ Confirmar suscripción</button>
    </form>
  {% else %}
    <div class="alert alert-err">Este enlace no es válido o ha expirado.</div>
  {% endif %}
{% endif %}
</body>
</html>"""


def _guard():
    """Bloquea acceso si los mecanismos no están activos."""
    if not suscripcion_svc.suscripciones_activas():
        return jsonify({'ok': False, 'error': 'Mecanismo no disponible en este entorno'}), 503
    return None


# ── Formulario web ────────────────────────────────────────────────────────────

@wa_suscripcion_bp.route('', methods=['GET'])
def formulario_get():
    guard = _guard()
    if guard:
        return guard
    return render_template_string(
        _FORM_TEMPLATE,
        version=suscripcion_svc.VERSION_TEXTO_ACTUAL,
        politica_url=suscripcion_svc.POLITICA_URL,
        numero='', mensaje=None, ok=False,
    )


@wa_suscripcion_bp.route('', methods=['POST'])
@csrf.exempt
def formulario_post():
    guard = _guard()
    if guard:
        return guard

    numero_raw = request.form.get('numero', '').strip()
    acepta     = request.form.get('acepta_marketing') == '1'
    version    = request.form.get('version_texto', suscripcion_svc.VERSION_TEXTO_ACTUAL)
    ip         = request.remote_addr or '0.0.0.0'
    referrer   = request.referrer or ''

    num9 = normalize_phone_9d(numero_raw)
    if not num9:
        return render_template_string(
            _FORM_TEMPLATE,
            version=version,
            politica_url=suscripcion_svc.POLITICA_URL,
            numero=numero_raw, mensaje='Número de celular inválido.', ok=False,
        )

    resultado = suscripcion_svc.web_procesar_formulario(
        numero=num9, acepta_marketing=acepta,
        finalidad='marketing_wa', version=version,
        ip=ip, referrer=referrer,
    )
    return render_template_string(
        _FORM_TEMPLATE,
        version=version,
        politica_url=suscripcion_svc.POLITICA_URL,
        numero='', mensaje=resultado.get('mensaje') or resultado.get('error'),
        ok=resultado.get('ok', False),
    )


# ── Confirmación email (double opt-in) ───────────────────────────────────────

@wa_suscripcion_bp.route('/confirmar/<token>', methods=['GET'])
def confirmar_get(token):
    guard = _guard()
    if guard:
        return guard
    datos = suscripcion_svc.email_verificar_token(token)
    return render_template_string(_CONFIRM_TEMPLATE, valido=bool(datos), resultado=None)


@wa_suscripcion_bp.route('/confirmar/<token>', methods=['POST'])
@csrf.exempt
def confirmar_post(token):
    guard = _guard()
    if guard:
        return guard
    ip = request.remote_addr or '0.0.0.0'
    ua = request.headers.get('User-Agent', '')
    resultado = suscripcion_svc.email_confirmar_suscripcion(token, ip=ip, user_agent=ua)
    return render_template_string(_CONFIRM_TEMPLATE, valido=True, resultado=resultado)


# ── API interna — generar token email ────────────────────────────────────────

@wa_suscripcion_bp.route('/api/email-token', methods=['POST'])
@csrf.exempt
def api_generar_token_email():
    """
    Genera token double opt-in. Llamado por el sistema de email al insertar
    el enlace en un correo. No publica el consentimiento — solo crea el token.
    """
    guard = _guard()
    if guard:
        return guard

    # Solo el Worker con X-WA-Key puede generar tokens
    sync_key = os.environ.get('SYNC_API_KEY', '').strip()
    if not sync_key or request.headers.get('X-WA-Key', '') != sync_key:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    numero = normalize_phone_9d(data.get('numero', '').strip())
    email  = data.get('email', '').strip()

    if not numero or not email:
        return jsonify({'ok': False, 'error': 'numero y email requeridos'}), 400

    token = suscripcion_svc.email_generar_token(numero, email)
    confirm_url = f'{request.host_url}wa-prospectos/suscripcion/confirmar/{token}'
    return jsonify({'ok': True, 'token': token, 'confirm_url': confirm_url,
                    'ttl_horas': suscripcion_svc.TOKEN_TTL_HOURS})
