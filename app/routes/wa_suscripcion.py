"""
wa_suscripcion.py — Rutas de suscripción WA Fase 3B.

ESTADO: Implementado — desactivado en producción.
Activar con: WA_SUSCRIPCIONES_ACTIVAS=true (solo desarrollo/staging).

Rutas:
  GET  /wa-prospectos/suscripcion                    Formulario web de suscripción
  POST /wa-prospectos/suscripcion                    Registra suscriptor + genera OTP
  POST /wa-prospectos/suscripcion/verificar-otp      Verifica OTP del número WA
  GET  /wa-prospectos/suscripcion/confirmar/<token>  Confirmación email (double opt-in)
  POST /wa-prospectos/suscripcion/confirmar/<token>  Confirmar double opt-in
  GET  /wa-prospectos/suscripcion/baja               Formulario de baja
  POST /wa-prospectos/suscripcion/baja               Procesar baja voluntaria
  POST /wa-prospectos/suscripcion/api/email-token    Genera token double opt-in (Worker)
"""
import logging
import os

from flask import Blueprint, jsonify, render_template_string, request

from app.extensions import csrf
from app.services import wa_suscripcion_service as suscripcion_svc
from app.services import wa_suscriptor_service as suscriptor_svc
from app.services.meta_wa_config import normalize_phone_9d

log = logging.getLogger(__name__)

wa_suscripcion_bp = Blueprint('wa_suscripcion', __name__,
                               url_prefix='/wa-prospectos/suscripcion')

# ── Constantes ────────────────────────────────────────────────────────────────

_FRECUENCIAS = [
    ('diario',            'Diario',           'Recibe el TC todos los días'),
    ('tres_veces_semana', '3 veces/semana',    'Lunes, miércoles y viernes'),
    ('semanal',           'Semanal',           'Una vez por semana'),
    ('quincenal',         'Quincenal',         'Cada dos semanas'),
    ('mensual',           'Mensual',           'Una vez al mes'),
]

# ── Template completo ─────────────────────────────────────────────────────────

_STYLES = """
  :root {
    --qori-green:  #16a34a;
    --qori-dark:   #0f172a;
    --qori-gray:   #64748b;
    --qori-light:  #f8fafc;
    --qori-border: #e2e8f0;
    --qori-radius: 10px;
  }
  *, *::before, *::after { box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: var(--qori-light);
    color: var(--qori-dark);
    margin: 0; padding: 16px;
    min-height: 100vh;
  }
  .card {
    background: #fff;
    border-radius: 16px;
    box-shadow: 0 4px 24px rgba(0,0,0,.08);
    max-width: 480px;
    margin: 24px auto;
    padding: 32px 28px;
  }
  .logo-row {
    display: flex; align-items: center; gap: 10px;
    margin-bottom: 24px;
  }
  .logo-circle {
    width: 42px; height: 42px; border-radius: 50%;
    background: linear-gradient(135deg, #16a34a, #22c55e);
    display: flex; align-items: center; justify-content: center;
    color: #fff; font-weight: 800; font-size: 18px;
  }
  .logo-name { font-weight: 700; font-size: 18px; color: var(--qori-dark); }
  .logo-sub  { font-size: 11px; color: var(--qori-gray); }
  h2 { font-size: 20px; font-weight: 700; margin: 0 0 6px; }
  .subtitle { color: var(--qori-gray); font-size: 14px; margin: 0 0 24px; }
  label { display: block; font-size: 13px; font-weight: 600;
          color: var(--qori-dark); margin-bottom: 5px; }
  .optional { font-weight: 400; color: var(--qori-gray); }
  .input {
    width: 100%; padding: 10px 13px;
    border: 1.5px solid var(--qori-border); border-radius: var(--qori-radius);
    font-size: 15px; outline: none; transition: border .15s;
    margin-bottom: 16px; background: #fff; color: var(--qori-dark);
  }
  .input:focus { border-color: var(--qori-green); }
  .freq-grid {
    display: grid; grid-template-columns: 1fr 1fr;
    gap: 8px; margin-bottom: 20px;
  }
  .freq-opt { display: none; }
  .freq-label {
    display: flex; flex-direction: column;
    border: 1.5px solid var(--qori-border);
    border-radius: var(--qori-radius);
    padding: 10px 12px; cursor: pointer;
    transition: border .15s, background .15s;
  }
  .freq-opt:checked + .freq-label {
    border-color: var(--qori-green); background: #f0fdf4;
  }
  .freq-name { font-weight: 600; font-size: 14px; }
  .freq-desc { font-size: 11px; color: var(--qori-gray); margin-top: 2px; }
  .consent-box {
    background: #f8fafc; border: 1.5px solid var(--qori-border);
    border-radius: var(--qori-radius); padding: 14px;
    margin-bottom: 20px;
  }
  .consent-row { display: flex; align-items: flex-start; gap: 10px; }
  .consent-row input[type=checkbox] {
    width: 18px; height: 18px; flex-shrink: 0; margin-top: 1px;
    accent-color: var(--qori-green); cursor: pointer;
  }
  .consent-text { font-size: 13px; color: var(--qori-gray); line-height: 1.5; }
  .consent-text a { color: var(--qori-green); }
  .btn {
    width: 100%; padding: 13px;
    background: linear-gradient(135deg, #16a34a, #22c55e);
    color: #fff; border: none; border-radius: var(--qori-radius);
    font-size: 16px; font-weight: 700; cursor: pointer;
    transition: opacity .15s;
  }
  .btn:hover { opacity: .9; }
  .btn:disabled { opacity: .5; cursor: not-allowed; }
  .alert {
    padding: 12px 16px; border-radius: var(--qori-radius);
    margin-bottom: 20px; font-size: 14px;
  }
  .alert-ok  { background: #dcfce7; color: #15803d; border: 1px solid #bbf7d0; }
  .alert-err { background: #fee2e2; color: #991b1b; border: 1px solid #fecaca; }
  .alert-info { background: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; }
  .divider { border: none; border-top: 1px solid var(--qori-border); margin: 20px 0; }
  .otp-section { display: none; }
  .otp-section.visible { display: block; }
  .otp-input {
    letter-spacing: 8px; font-size: 24px; font-weight: 700;
    text-align: center; width: 100%;
    padding: 12px; margin-bottom: 16px;
    border: 1.5px solid var(--qori-border); border-radius: var(--qori-radius);
  }
  .otp-input:focus { border-color: var(--qori-green); outline: none; }
  small { color: var(--qori-gray); font-size: 12px; }
  @media (max-width: 400px) {
    .card { padding: 20px 16px; }
    .freq-grid { grid-template-columns: 1fr; }
  }
"""

_FORM_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Qoricash — Tipo de cambio por WhatsApp</title>
  <style>{{ styles }}</style>
</head>
<body>
<div class="card">
  <div class="logo-row">
    <div class="logo-circle">Q</div>
    <div>
      <div class="logo-name">Qoricash</div>
      <div class="logo-sub">Casa de cambio digital</div>
    </div>
  </div>

  {% if mensaje %}
    <div class="alert {{ 'alert-ok' if ok else 'alert-err' }}">{{ mensaje }}</div>
  {% endif %}

  {% if paso == 'otp' %}
    <h2>Verifica tu número</h2>
    <p class="subtitle">Enviamos un código de {{ otp_ttl }} minutos a tu WhatsApp <strong>+51 {{ numero[-9:] }}</strong>.</p>
    <form method="post" action="{{ url }}/verificar-otp">
      <input type="hidden" name="numero" value="{{ numero }}">
      <label for="otp_codigo">Código de verificación</label>
      <input class="input otp-input" id="otp_codigo" name="otp_codigo"
             type="text" inputmode="numeric" pattern="[0-9]{6}"
             placeholder="000000" maxlength="6" required autofocus>
      <button class="btn" type="submit">Verificar código</button>
    </form>
    <hr class="divider">
    <small>¿No recibiste el código? <a href="{{ url }}" style="color:var(--qori-green)">Volver e intentar de nuevo</a>.</small>

  {% elif paso == 'exito' %}
    <div class="alert alert-ok">
      ✅ <strong>¡Verificación completada!</strong><br>
      Tu número está registrado. Pronto recibirás el tipo de cambio de Qoricash por WhatsApp.
    </div>
    <p class="subtitle">Gracias por suscribirte. Puedes darte de baja en cualquier momento respondiendo <strong>STOP</strong> a cualquier mensaje.</p>

  {% else %}
    <h2>Recibe el tipo de cambio por WhatsApp</h2>
    <p class="subtitle">Regístrate para recibir el mejor tipo de cambio directamente en tu celular.</p>

    <form method="post" action="{{ url }}" id="formSus">
      <input type="hidden" name="version_texto" value="{{ version }}">

      <label for="nombre">Nombre o razón social</label>
      <input class="input" id="nombre" name="nombre" type="text"
             placeholder="Empresa S.A.C. o Tu Nombre" required maxlength="200"
             value="{{ nombre or '' }}">

      <label for="numero">Número de WhatsApp</label>
      <input class="input" id="numero" name="numero" type="tel"
             placeholder="+51 9XX XXX XXX" required
             value="{{ numero or '' }}">

      <label>Frecuencia de envío</label>
      <div class="freq-grid">
        {% for valor, etiqueta, descripcion in frecuencias %}
          <span>
            <input class="freq-opt" type="radio" name="frecuencia"
                   id="frec_{{ valor }}" value="{{ valor }}"
                   {{ 'checked' if valor == frecuencia_default }}>
            <label class="freq-label" for="frec_{{ valor }}">
              <span class="freq-name">{{ etiqueta }}</span>
              <span class="freq-desc">{{ descripcion }}</span>
            </label>
          </span>
        {% endfor %}
      </div>

      <label for="ruc">RUC <span class="optional">(opcional)</span></label>
      <input class="input" id="ruc" name="ruc" type="text"
             placeholder="20XXXXXXXXX" maxlength="15"
             value="{{ ruc or '' }}" inputmode="numeric">

      <div class="consent-box">
        <div class="consent-row">
          <input type="checkbox" id="acepta" name="acepta_marketing" value="1" required>
          <label class="consent-text" for="acepta">
            Acepto recibir el tipo de cambio de Qoricash y comunicaciones comerciales
            por WhatsApp según la frecuencia elegida. Puedo cancelar respondiendo
            <strong>STOP</strong> o desde el enlace de baja.
            <a href="{{ politica_url }}" target="_blank" rel="noopener">Política de privacidad</a>.
          </label>
        </div>
      </div>

      <button class="btn" type="submit" id="btnEnviar">Registrar y verificar número</button>
    </form>
    <hr class="divider">
    <small>{{ version }} · Supervisado por la SBS · Qoricash EIRL</small>
  {% endif %}
</div>
</body>
</html>"""

_BAJA_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Qoricash — Baja de suscripción WA</title>
  <style>{{ styles }}</style>
</head>
<body>
<div class="card">
  <div class="logo-row">
    <div class="logo-circle">Q</div>
    <div>
      <div class="logo-name">Qoricash</div>
      <div class="logo-sub">Casa de cambio digital</div>
    </div>
  </div>

  {% if resultado %}
    <div class="alert {{ 'alert-ok' if resultado.ok else 'alert-err' }}">
      {{ resultado.mensaje or resultado.error }}
    </div>
    {% if resultado.ok %}
      <p class="subtitle">Ya no recibirás mensajes de WhatsApp de Qoricash.
      Puedes volver a suscribirte cuando quieras.</p>
    {% endif %}
  {% else %}
    <h2>Cancelar suscripción</h2>
    <p class="subtitle">Deja de recibir mensajes de WhatsApp de Qoricash.</p>
    <form method="post">
      <label for="numero">Número de WhatsApp</label>
      <input class="input" id="numero" name="numero" type="tel"
             placeholder="+51 9XX XXX XXX" required value="{{ numero or '' }}">
      <label for="motivo">Motivo <span class="optional">(opcional)</span></label>
      <input class="input" id="motivo" name="motivo" type="text"
             placeholder="p.ej. Ya no necesito el servicio">
      <button class="btn" type="submit"
              style="background:linear-gradient(135deg,#dc2626,#ef4444)">
        Dar de baja
      </button>
    </form>
  {% endif %}
</div>
</body>
</html>"""

_CONFIRM_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Qoricash — Confirmar suscripción</title>
  <style>{{ styles }}</style>
</head>
<body>
<div class="card" style="text-align:center">
  <div class="logo-row" style="justify-content:center">
    <div class="logo-circle">Q</div>
    <div>
      <div class="logo-name">Qoricash</div>
      <div class="logo-sub">Casa de cambio digital</div>
    </div>
  </div>

  {% if resultado %}
    <div class="alert {{ 'alert-ok' if resultado.ok else 'alert-err' }}">
      {{ resultado.mensaje or resultado.error }}
    </div>
  {% elif valido %}
    <h2>Confirmar suscripción WhatsApp</h2>
    <p class="subtitle">Haz clic para confirmar y empezar a recibir el tipo de cambio por WhatsApp.</p>
    <form method="post">
      <button class="btn" type="submit">✅ Confirmar suscripción</button>
    </form>
  {% else %}
    <div class="alert alert-err">Este enlace no es válido o ha expirado.</div>
  {% endif %}
</div>
</body>
</html>"""


def _guard():
    """Bloquea acceso si los mecanismos no están activos."""
    if not suscripcion_svc.suscripciones_activas():
        return jsonify({'ok': False, 'error': 'Mecanismo no disponible en este entorno'}), 503
    return None


def _render_form(paso='form', mensaje=None, ok=False, numero='',
                 nombre='', ruc='', frecuencia_default='semanal',
                 otp_ttl=15):
    return render_template_string(
        _FORM_TEMPLATE,
        styles=_STYLES,
        version=suscripcion_svc.VERSION_TEXTO_ACTUAL,
        politica_url=suscripcion_svc.POLITICA_URL,
        url=request.host_url.rstrip('/') + '/wa-prospectos/suscripcion',
        frecuencias=_FRECUENCIAS,
        frecuencia_default=frecuencia_default,
        paso=paso, mensaje=mensaje, ok=ok,
        numero=numero, nombre=nombre, ruc=ruc,
        otp_ttl=otp_ttl,
    )


# ── Formulario web ────────────────────────────────────────────────────────────

@wa_suscripcion_bp.route('', methods=['GET'], strict_slashes=False)
def formulario_get():
    guard = _guard()
    if guard:
        return guard
    return _render_form()


@wa_suscripcion_bp.route('', methods=['POST'], strict_slashes=False)
@csrf.exempt
def formulario_post():
    """Registra suscriptor desde el formulario y genera OTP."""
    guard = _guard()
    if guard:
        return guard

    numero_raw     = request.form.get('numero', '').strip()
    nombre         = request.form.get('nombre', '').strip()
    frecuencia     = request.form.get('frecuencia', 'semanal').strip()
    ruc            = request.form.get('ruc', '').strip() or None
    acepta         = request.form.get('acepta_marketing') == '1'
    version        = request.form.get('version_texto', suscripcion_svc.VERSION_TEXTO_ACTUAL)
    ip             = request.remote_addr or '0.0.0.0'
    referrer       = request.referrer or ''
    ua             = request.headers.get('User-Agent', '')

    if not acepta:
        return _render_form(mensaje='Debes aceptar los términos para registrarte.',
                            ok=False, numero=numero_raw, nombre=nombre, ruc=ruc,
                            frecuencia_default=frecuencia)

    if not nombre:
        return _render_form(mensaje='El nombre o razón social es obligatorio.',
                            ok=False, numero=numero_raw, nombre=nombre, ruc=ruc,
                            frecuencia_default=frecuencia)

    num9 = normalize_phone_9d(numero_raw)
    if not num9:
        return _render_form(mensaje='Número de celular inválido. Ejemplo: +51 991234567',
                            ok=False, numero=numero_raw, nombre=nombre, ruc=ruc,
                            frecuencia_default=frecuencia)

    res = suscriptor_svc.crear_suscriptor(
        numero=num9, nombre=nombre, frecuencia=frecuencia,
        ruc=ruc, version_texto=version,
        ip=ip, referrer=referrer, user_agent=ua, canal_origen='web',
    )

    if not res.get('ok'):
        estado_otp = res.get('estado_otp', '')
        if estado_otp == 'proveedor_no_configurado':
            # OBJ 3: nunca simular verificación exitosa cuando el proveedor no está configurado
            return _render_form(
                mensaje=res.get('error', 'El servicio de verificación no está disponible.'),
                ok=False, numero='', nombre='', ruc='',
                frecuencia_default=frecuencia,
            )
        return _render_form(mensaje=res.get('error', 'Error al registrar.'),
                            ok=False, numero=num9, nombre=nombre, ruc=ruc,
                            frecuencia_default=frecuencia)

    if res.get('cooldown'):
        return _render_form(paso='otp', mensaje=res.get('mensaje'), ok=False, numero=num9,
                            otp_ttl=suscriptor_svc.OTP_TTL_MIN)

    if res.get('otp_codigo') is None and not res.get('otp_entregado'):
        # Ya activo, preferencia actualizada
        return _render_form(paso='exito', ok=True, mensaje=res.get('mensaje'))

    # OTP entregado vía adaptador (Meta WA authentication template)
    # NUNCA incluir el código en la respuesta HTML (OBJ 3)
    return _render_form(
        paso='otp',
        mensaje='Código enviado a tu WhatsApp. Válido por 5 minutos.',
        ok=True, numero=num9,
        otp_ttl=suscriptor_svc.OTP_TTL_MIN,
    )


# ── Verificación OTP ──────────────────────────────────────────────────────────

@wa_suscripcion_bp.route('/verificar-otp', methods=['POST'])
@csrf.exempt
def verificar_otp_post():
    guard = _guard()
    if guard:
        return guard

    numero_raw = request.form.get('numero', '').strip()
    codigo     = request.form.get('otp_codigo', '').strip()

    num9 = normalize_phone_9d(numero_raw) or numero_raw

    res = suscriptor_svc.verificar_otp(num9, codigo)
    if not res.get('ok'):
        return _render_form(paso='otp', mensaje=res.get('error', 'Código incorrecto.'),
                            ok=False, numero=num9,
                            otp_ttl=suscriptor_svc.OTP_TTL_MIN)

    return _render_form(paso='exito', ok=True)


# ── Baja voluntaria ───────────────────────────────────────────────────────────

@wa_suscripcion_bp.route('/baja', methods=['GET'])
def baja_get():
    return render_template_string(_BAJA_TEMPLATE, styles=_STYLES,
                                  numero='', resultado=None)


@wa_suscripcion_bp.route('/baja', methods=['POST'])
@csrf.exempt
def baja_post():
    numero_raw = request.form.get('numero', '').strip()
    motivo     = request.form.get('motivo', '').strip() or None
    num9 = normalize_phone_9d(numero_raw) or numero_raw

    # Procesar baja en suscriptor (Fase 3B)
    res_suscriptor = suscriptor_svc.procesar_baja(
        num9, motivo=motivo, actor='web:baja_form'
    )

    # Revocar consentimiento WaConsent también (retrocompatibilidad Fase 2)
    try:
        from app.services.wa_consent_service import revoke
        from app.extensions import db
        revoke(num9, finalidad='marketing_wa',
               motivo=motivo or 'Baja desde formulario web',
               actor='web:baja_form')
        db.session.commit()
    except Exception:
        pass

    return render_template_string(_BAJA_TEMPLATE, styles=_STYLES,
                                  numero='', resultado=res_suscriptor)


# ── Confirmación email (double opt-in) ───────────────────────────────────────

@wa_suscripcion_bp.route('/confirmar/<token>', methods=['GET'])
def confirmar_get(token):
    guard = _guard()
    if guard:
        return guard
    datos = suscripcion_svc.email_verificar_token(token)
    return render_template_string(_CONFIRM_TEMPLATE, styles=_STYLES,
                                  valido=bool(datos), resultado=None)


@wa_suscripcion_bp.route('/confirmar/<token>', methods=['POST'])
@csrf.exempt
def confirmar_post(token):
    guard = _guard()
    if guard:
        return guard
    ip = request.remote_addr or '0.0.0.0'
    ua = request.headers.get('User-Agent', '')
    resultado = suscripcion_svc.email_confirmar_suscripcion(token, ip=ip, user_agent=ua)
    return render_template_string(_CONFIRM_TEMPLATE, styles=_STYLES,
                                  valido=True, resultado=resultado)


# ── API interna — generar token email ────────────────────────────────────────

@wa_suscripcion_bp.route('/api/email-token', methods=['POST'])
@csrf.exempt
def api_generar_token_email():
    """Genera token double opt-in. Solo Worker con X-WA-Key."""
    guard = _guard()
    if guard:
        return guard

    sync_key = os.environ.get('SYNC_API_KEY', '').strip()
    if not sync_key or request.headers.get('X-WA-Key', '') != sync_key:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data   = request.get_json(silent=True) or {}
    numero = normalize_phone_9d(data.get('numero', '').strip())
    email  = data.get('email', '').strip()

    if not numero or not email:
        return jsonify({'ok': False, 'error': 'numero y email requeridos'}), 400

    token = suscripcion_svc.email_generar_token(numero, email)
    confirm_url = (f'{request.host_url}wa-prospectos/suscripcion/confirmar/{token}')
    return jsonify({'ok': True, 'token': token, 'confirm_url': confirm_url,
                    'ttl_horas': suscripcion_svc.TOKEN_TTL_HOURS})


# ── QR descargable (OBJ 3) ────────────────────────────────────────────────────

@wa_suscripcion_bp.route('/qr.png', methods=['GET'])
def qr_descargable():
    """
    GET /wa-prospectos/suscripcion/qr.png
    Genera QR PNG descargable apuntando a la URL del formulario.
    No requiere autenticación — URL pública para campañas impresas.
    """
    try:
        import qrcode
        from io import BytesIO
        from flask import send_file, make_response

        url = request.host_url.rstrip('/') + '/wa-prospectos/suscripcion'
        qr = qrcode.QRCode(
            version=3,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=4,
        )
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color='#16a34a', back_color='white')

        buf = BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)

        resp = make_response(send_file(buf, mimetype='image/png', as_attachment=True,
                                        download_name='suscripcion-qoricash.png'))
        resp.headers['Cache-Control'] = 'public, max-age=3600'
        return resp
    except ImportError:
        return jsonify({'ok': False, 'error': 'qrcode library not installed'}), 501


@wa_suscripcion_bp.route('/qr', methods=['GET'])
def qr_info():
    """
    GET /wa-prospectos/suscripcion/qr
    Retorna URL de suscripción + URL del QR PNG para el dashboard.
    """
    base = request.host_url.rstrip('/')
    suscripcion_url = f'{base}/wa-prospectos/suscripcion'
    qr_url = f'{base}/wa-prospectos/suscripcion/qr.png'
    return jsonify({
        'ok': True,
        'suscripcion_url': suscripcion_url,
        'qr_url': qr_url,
        'instrucciones': 'Descarga el PNG y úsalo en material impreso o digital.',
    })
