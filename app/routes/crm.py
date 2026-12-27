"""
CRM WhatsApp — QoriCash Trading V2
Webhook + Panel de conversaciones para Master
"""
import os, json, logging, requests as http_req, threading, uuid, time, hmac as _hmac_mod, hashlib as _hashlib_mod
from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, jsonify, abort, current_app
from flask_login import login_required, current_user
from app.extensions import db, csrf
from app.models.wa_message import WaMessage
from app.utils.decorators import require_role
from app.utils.formatters import now_peru
from app.services.meta_wa_config import (
    get_messages_url, get_phone_id, classify_error, build_error_msg,
    CODES_SIN_WA, CODES_OPT_OUT_META, META_BASE_URL, normalize_phone_9d,
)

# ── Estado en memoria de jobs de campaña WA ───────────────────────────────────
_campana_jobs: dict = {}  # job_id → { estado, total, enviados, errores, log[] }

crm_bp = Blueprint('crm', __name__, url_prefix='/crm')
log    = logging.getLogger(__name__)

def _fmt_hora_conv(dt):
    """Devuelve HH:MM para hoy, 'Ayer' para ayer, 'DD/MM' para más antiguo."""
    if not dt:
        return ''
    hoy  = now_peru().date()
    ayer = hoy - timedelta(days=1)
    if dt.date() == hoy:
        return dt.strftime('%H:%M')
    if dt.date() == ayer:
        return 'Ayer'
    return dt.strftime('%d/%m')

# ── Notificación email — nueva conversación WhatsApp ─────────────
_NOTIF_DEST = 'gerencia@qoricash.pe'
_CONV_GAP_H = 4   # horas de inactividad para considerar conversación nueva

def _enviar_notif_wa_email(numero: str, nombre: str, preview: str):
    """Envía alerta a gerencia cuando inicia nueva conversación entrante."""
    try:
        from flask_mail import Message as _MailMsg
        from app.extensions import mail as _mail
        hora        = now_peru().strftime('%d/%m/%Y %H:%M')
        nombre_disp = nombre or numero
        html_parts  = [
            '<div style="font-family:Arial,sans-serif;max-width:480px;margin:0 auto;'
            'background:#fff;border-radius:10px;overflow:hidden;border:1px solid #e0e0e0;">',
            '<div style="background:#075e54;padding:18px 22px;">',
            '<p style="margin:0;color:rgba(255,255,255,.7);font-size:.8rem;">QORICASH CRM WHATSAPP</p>',
            '<h2 style="margin:4px 0 0;color:#fff;font-size:1.1rem;">💬 Nuevo mensaje</h2>',
            '</div>',
            '<div style="padding:22px;">',
            '<p style="margin:0 0 6px;color:#555;font-size:.85rem;">Contacto</p>',
            f'<p style="margin:0 0 14px;color:#111;font-weight:600;font-size:1rem;">{nombre_disp} &middot; {numero}</p>',
            '<p style="margin:0 0 6px;color:#555;font-size:.85rem;">Hora</p>',
            f'<p style="margin:0 0 16px;color:#111;">{hora}</p>',
            '<div style="background:#f0fdf4;border-left:3px solid #25d366;'
            'padding:12px 15px;border-radius:0 6px 6px 0;'
            f'color:#333;font-size:.9rem;line-height:1.5;margin-bottom:20px;">{preview}</div>',
            '<a href="https://app.qoricash.pe/crm/whatsapp"'
            ' style="display:block;text-align:center;background:#075e54;color:#fff;'
            'padding:11px 0;border-radius:7px;text-decoration:none;font-size:.9rem;font-weight:600;">'
            'Abrir conversación →</a>',
            '</div>',
            '<div style="padding:10px;text-align:center;border-top:1px solid #f0f0f0;">',
            '<span style="color:#bbb;font-size:.72rem;">QoriCash · Notificación automática</span>',
            '</div></div>',
        ]
        html = ''.join(html_parts)
        msg = _MailMsg(
            subject=f'💬 WA: {nombre_disp} escribió',
            recipients=[_NOTIF_DEST],
            html=html,
        )
        _mail.send(msg)
        log.info(f'[CRM] Notif email WA enviado a {_NOTIF_DEST} ({nombre_disp} {numero})')
    except Exception as _e:
        log.warning(f'[CRM] Notif email WA falló: {_e}')


WA_VERIFY_TOKEN   = os.environ.get('WA_VERIFY_TOKEN',    'qoricash_wa_verify_2026')
WA_APP_SECRET     = os.environ.get('WA_APP_SECRET',      '')
WA_ACCESS_TOKEN   = os.environ.get('WA_ACCESS_TOKEN',    '')
WA_PHONE_ID       = get_phone_id()  # from meta_wa_config — fails loudly if unset
WA_TEMPLATE_NAME  = os.environ.get('WA_TEMPLATE_NAME',   'qoricash_precios_ok')
WA_HEADER_IMAGE   = os.environ.get('WA_HEADER_IMAGE',    'https://www.qoricash.pe/banerwsp.png')
WA_API_URL        = get_messages_url(WA_PHONE_ID)  # version via META_GRAPH_API_VERSION env var
CRM_API_KEY       = os.environ.get('CRM_API_KEY',        'qoricash_crm_2026')



# ── Panel CRM WhatsApp ───────────────────────────────────────────
@crm_bp.route('/whatsapp')
@login_required
@require_role('Master')
def whatsapp_panel():
    return render_template('crm/whatsapp.html')


@crm_bp.route('/whatsapp-redirect')
@login_required
def whatsapp_redirect():
    from flask import redirect, url_for
    return redirect(url_for('wa_unificado.index'), code=301)


# ── API — lista de conversaciones ────────────────────────────────
@crm_bp.route('/api/conversaciones')
@login_required
@require_role('Master')
def api_conversaciones():
    """Devuelve la última conversación por número, ordenada por reciente."""
    from sqlalchemy import func
    try:
        # Excluir notas internas del "último mensaje" del sidebar
        sub = (
            db.session.query(
                WaMessage.numero,
                func.max(WaMessage.id).label('last_id')
            )
            .filter(WaMessage.direccion != 'interna')
            .group_by(WaMessage.numero)
            .subquery()
        )
        rows = (
            db.session.query(WaMessage)
            .join(sub, WaMessage.id == sub.c.last_id)
            .order_by(WaMessage.id.desc())
            .all()
        )
        no_leidos = (
            db.session.query(WaMessage.numero, func.count(WaMessage.id))
            .filter(WaMessage.leido == False, WaMessage.direccion == 'entrante')
            .group_by(WaMessage.numero)
            .all()
        )
        no_leidos_map = {r[0]: r[1] for r in no_leidos}

        # Números que tienen al menos 1 mensaje entrante (respondieron alguna vez)
        respondio_set = {
            r[0] for r in
            db.session.query(WaMessage.numero)
            .filter(WaMessage.direccion == 'entrante')
            .distinct()
            .all()
        }
        # Números que respondieron HOY (para el filtro "Respondieron")
        from datetime import date as _date
        hoy_str = _date.today()
        respondio_hoy_set = {
            r[0] for r in
            db.session.query(WaMessage.numero)
            .filter(
                WaMessage.direccion == 'entrante',
                func.date(WaMessage.created_at) == hoy_str,
            )
            .distinct()
            .all()
        }
        # Números que solo tienen mensajes salientes (contactado, sin respuesta)
        saliente_set = {
            r[0] for r in
            db.session.query(WaMessage.numero)
            .filter(WaMessage.direccion == 'saliente')
            .distinct()
            .all()
        }

        # Última marca de tiempo por dirección — para "quién escribió último"
        _ult_ent = {
            r[0]: r[1] for r in
            db.session.query(WaMessage.numero, func.max(WaMessage.created_at))
            .filter(WaMessage.direccion == 'entrante')
            .group_by(WaMessage.numero).all()
        }
        _ult_sal = {
            r[0]: r[1] for r in
            db.session.query(WaMessage.numero, func.max(WaMessage.created_at))
            .filter(WaMessage.direccion == 'saliente')
            .group_by(WaMessage.numero).all()
        }

        # Cargar estados de atención + contacto guardado por número
        from app.models.wa_bot_session import WaBotSession
        from app.models.user import User
        sesiones = WaBotSession.query.with_entities(
            WaBotSession.numero,
            WaBotSession.estado_atencion,
            WaBotSession.assigned_to,
            WaBotSession.bot_pausado,
            WaBotSession.nombre_guardado,
            WaBotSession.empresa_guardada,
            WaBotSession.opt_out_wa,
        ).all()
        sesion_map = {s.numero: s for s in sesiones}

        # Cargar nombres de asesores asignados
        assigned_ids = {s.assigned_to for s in sesiones if s.assigned_to}
        users_map = {}
        if assigned_ids:
            users_map = {u.id: u.username for u in User.query.filter(User.id.in_(assigned_ids)).all()}

        # Mapa last_id → para sort secundario determinista
        last_id_map = {m.numero: m.id for m in rows}

        result = []
        for m in rows:
            num = m.numero
            if num in respondio_set:
                estado = 'respondio'
            elif num in saliente_set:
                estado = 'contactado'
            else:
                estado = 'nuevo'
            ses = sesion_map.get(num)
            estado_atencion  = getattr(ses, 'estado_atencion', 'bot') if ses else 'bot'
            assigned_to      = getattr(ses, 'assigned_to', None) if ses else None
            assigned_name    = users_map.get(assigned_to, '') if assigned_to else ''
            nombre_guardado  = (getattr(ses, 'nombre_guardado', '') or '') if ses else ''
            empresa_guardada = (getattr(ses, 'empresa_guardada', '') or '') if ses else ''
            # Nombre: guardado manualmente tiene prioridad; luego el del mensaje; luego número
            nombre_disp  = nombre_guardado  or m.nombre  or num
            empresa_disp = empresa_guardada or m.empresa or ''
            result.append({
                'numero':          num,
                'nombre':          nombre_disp,
                'empresa':         empresa_disp,
                'nombre_guardado': nombre_guardado,
                'ultimo':          m.mensaje[:60] + ('...' if len(m.mensaje) > 60 else ''),
                'hora':            _fmt_hora_conv(m.created_at),
                'direccion':       m.direccion,
                'no_leidos':       no_leidos_map.get(num, 0),
                'estado':          estado,
                'estado_atencion': estado_atencion,
                'assigned_to':     assigned_to,
                'assigned_name':   assigned_name,
                'last_id':         m.id,
                'respondio_hoy':       num in respondio_hoy_set,
                'opt_out_wa':          bool(getattr(ses, 'opt_out_wa', False)) if ses else False,
                'ultima_entrante':     _ult_ent[num].isoformat() if num in _ult_ent and _ult_ent[num] else None,
                'ultima_saliente':     _ult_sal[num].isoformat() if num in _ult_sal and _ult_sal[num] else None,
                'pendiente_respuesta': m.direccion == 'entrante' and estado_atencion not in ('resuelto',),
            })

        # Ordenar: esperando > no leídos > resto; secundario: last_id desc (determinista)
        def _sort_key(x):
            lid = -x['last_id']
            if x['estado_atencion'] == 'esperando':
                return (0, lid)
            if x['no_leidos'] > 0:
                return (1, lid)
            return (2, lid)
        result.sort(key=_sort_key)
        if request.args.get('formato') == 'panel':
            return jsonify({'conversaciones': result, 'total': len(result)})
        return jsonify(result)
    except Exception as e:
        log.error(f'[CRM] api_conversaciones error: {e}')
        return jsonify({'error': str(e)}), 500


# ── API — mensajes de una conversación ───────────────────────────
@crm_bp.route('/api/mensajes/<path:numero>')
@login_required
@require_role('Master')
def api_mensajes(numero):
    """Devuelve los últimos 150 mensajes de un número y los marca como leídos."""
    from sqlalchemy import desc as _desc
    LIMITE = 150
    sub = (
        WaMessage.query
        .with_entities(WaMessage.id)
        .filter(WaMessage.numero == numero)
        .order_by(_desc(WaMessage.id))
        .limit(LIMITE)
        .subquery()
    )
    mensajes = (
        WaMessage.query
        .filter(WaMessage.id.in_(sub))
        .order_by(WaMessage.created_at.asc())
        .all()
    )
    # Marcar como leídos
    WaMessage.query.filter_by(numero=numero, leido=False, direccion='entrante').update({'leido': True})
    db.session.commit()

    # Buscar info del cliente/prospecto por teléfono
    cliente_info = None
    try:
        import re as _re
        from app.models.client import Client
        from app.models.prospecto import Prospecto
        from sqlalchemy import or_ as _or
        digits = _re.sub(r'\D', '', numero)
        if digits.startswith('51') and len(digits) == 11:
            digits = digits[2:]

        # 1) Buscar cliente por TELÉFONO (Client.phone puede tener múltiples, sep ";")
        client = None
        if digits:
            client = Client.query.filter(
                _or(
                    Client.phone.contains(digits),
                    Client.dni == digits,          # edge case: DNI como teléfono
                )
            ).first()

        # 2) Si no, buscar en Prospecto por teléfono y escalar por RUC → Client
        prospecto_obj = None
        if not client and digits:
            prospecto_obj = Prospecto.query.filter(
                _or(
                    Prospecto.telefono     == digits,
                    Prospecto.telefono_alt == digits,
                    Prospecto.telefono_3   == digits,
                    Prospecto.telefono_4   == digits,
                    Prospecto.contacto_wa  == digits,
                )
            ).first()
            if prospecto_obj and prospecto_obj.ruc:
                # El prospecto tiene RUC → verificar si ya es cliente registrado
                client = Client.query.filter_by(dni=str(prospecto_obj.ruc)).first()

        if client:
            cliente_info = {
                'tipo':         'cliente',
                'nombre':       f"{client.nombres or ''} {client.apellido_paterno or ''}".strip(),
                'razon_social': client.razon_social or '',
                'doc':          client.dni,
                'doc_tipo':     client.document_type,
                'email':        client.email or '',
                'canal':        client.registration_canal or '',
                'kyc':          client.kyc_status or '',
            }
        elif prospecto_obj:
            cliente_info = {
                'tipo':         'prospecto',
                'nombre':       prospecto_obj.nombre_contacto or '',
                'razon_social': prospecto_obj.razon_social or '',
                'ruc':          prospecto_obj.ruc or '',
                'email':        prospecto_obj.email or '',
                'estado':       prospecto_obj.estado_comercial or '',
                'rubro':        prospecto_obj.rubro or '',
            }
    except Exception as _e:
        log.warning(f'[CRM] Error buscando cliente_info para {numero}: {_e}')

    # Datos de sesión del bot (cotización activa, estado, tiempo esperando)
    sesion_info = None
    try:
        from app.models.wa_bot_session import WaBotSession
        ses = WaBotSession.query.filter_by(numero=numero).first()
        if ses:
            sesion_info = {
                'nombre_guardado': ses.nombre_guardado or '',
                'empresa_guardada': ses.empresa_guardada or '',
                'estado':          ses.estado or '',
                'estado_atencion': getattr(ses, 'estado_atencion', 'bot') or 'bot',
                'bot_pausado':     ses.bot_pausado,
                'opt_out_wa':      bool(ses.opt_out_wa),
                'cotiz_op':        ses.cotiz_op or '',
                'cotiz_importe':   ses.cotiz_importe or 0,
                'cotiz_tc':        ses.cotiz_tc or 0,
                'updated_at':      ses.updated_at.isoformat() if ses.updated_at else None,
            }
    except Exception:
        pass

    # Operaciones recientes del cliente identificado por teléfono
    _operaciones = []
    try:
        from app.models.operation import Operation as _Op
        from app.models.client import Client as _Cl2
        from sqlalchemy import or_ as _or3
        import re as _re3
        _d3 = _re3.sub(r'\D', '', numero)
        if _d3.startswith('51') and len(_d3) == 11:
            _d3 = _d3[2:]
        if _d3:
            _cl2 = _Cl2.query.filter(
                _or3(_Cl2.phone.contains(_d3), _Cl2.dni == _d3)
            ).first()
            if _cl2:
                for _op in (_Op.query.filter_by(client_id=_cl2.id)
                            .order_by(_Op.created_at.desc()).limit(5).all()):
                    _operaciones.append({
                        'id':     _op.operation_id,
                        'tipo':   _op.operation_type,
                        'monto':  float(_op.amount_usd or 0),
                        'estado': _op.status,
                        'fecha':  _op.created_at.strftime('%d/%m/%Y') if _op.created_at else '',
                    })
    except Exception as _e4:
        log.warning(f'[CRM] ops: {_e4}')

    return jsonify({
        'mensajes':     [m.to_dict() for m in mensajes],
        'cliente_info': cliente_info,
        'sesion_info':  sesion_info,
        'operaciones':  _operaciones,
    })


# ── API — Estado del bot para un número ──────────────────────────
@crm_bp.route('/api/bot-status/<path:numero>')
@login_required
def api_bot_status(numero):
    """Devuelve si el bot está pausado y el estado de atención para un número."""
    try:
        from app.models.wa_bot_session import WaBotSession
        from app.models.user import User
        bot_session = WaBotSession.query.filter_by(numero=numero).first()
        bot_pausado     = bot_session.bot_pausado     if bot_session else False
        estado_atencion = getattr(bot_session, 'estado_atencion', 'bot') if bot_session else 'bot'
        assigned_to     = getattr(bot_session, 'assigned_to', None)     if bot_session else None
        assigned_name   = ''
        if assigned_to:
            u = User.query.get(assigned_to)
            assigned_name = u.username if u else ''
        return jsonify({
            'ok':             True,
            'bot_pausado':    bot_pausado,
            'estado_atencion': estado_atencion,
            'assigned_to':    assigned_to,
            'assigned_name':  assigned_name,
        })
    except Exception:
        return jsonify(ok=False, error='Estado del bot no disponible'), 503


# ── API — enviar mensaje de texto libre ──────────────────────────
@crm_bp.route('/api/enviar', methods=['POST'])
@login_required
@require_role('Master')
def api_enviar():
    data   = request.get_json()
    numero = data.get('numero', '').strip()
    texto  = data.get('mensaje', '').strip()

    if not numero or not texto:
        return jsonify({'ok': False, 'error': 'Faltan datos'}), 400

    # Formato sin + (consistente con send_text / send_template del bot)
    digits = ''.join(c for c in numero if c.isdigit())
    if not numero.startswith('+') and len(digits) == 9 and digits.startswith('9'):
        digits = f'51{digits}'
    # numero_db: con + (como está guardado en WaMessage); destino_wa: sin + (para Meta API)
    numero_db  = f'+{digits}'
    destino_wa = digits

    from app.models.wa_bot_session import WaBotSession
    ses = WaBotSession.query.filter_by(numero=numero_db).with_for_update().first()
    if ses and ses.assigned_to not in (None, current_user.id):
        db.session.rollback()
        return jsonify(ok=False, error='Otro asesor está atendiendo este chat.'), 409

    headers = {'Authorization': f'Bearer {WA_ACCESS_TOKEN}', 'Content-Type': 'application/json'}
    payload = {
        'messaging_product': 'whatsapp',
        'to': destino_wa,
        'type': 'text',
        'text': {'body': texto},
    }
    resp = http_req.post(WA_API_URL, headers=headers, json=payload, timeout=10)

    if resp.status_code == 200:
        # Recuperar nombre/empresa del historial para que el sidebar no pierda el nombre
        prev = WaMessage.query.filter(
            WaMessage.numero.in_([numero_db, destino_wa]),
            WaMessage.nombre != '',
            WaMessage.nombre != None,
            WaMessage.direccion != 'interna',
        ).order_by(WaMessage.id.desc()).first()
        nombre_contacto  = prev.nombre  if prev else ''
        empresa_contacto = prev.empresa if prev else ''
        msg = WaMessage(
            numero    = numero_db,
            nombre    = nombre_contacto,
            empresa   = empresa_contacto,
            mensaje   = texto,
            direccion = 'saliente',
            leido     = True,
            tipo      = 'mensaje',
            origen    = 'asesor',
        )
        db.session.add(msg)
        if not ses:
            ses = WaBotSession(numero=numero_db, estado='inicio')
            db.session.add(ses)
        ses.estado_atencion = 'en_atencion'
        ses.assigned_to = current_user.id
        ses.bot_pausado = True
        db.session.commit()
        return jsonify(ok=True, estado_atencion='en_atencion')
    else:
        try:
            err_body = resp.json().get('error', {})
            err_code = err_body.get('code', '')
            err_msg  = err_body.get('message', 'Error API')
            err_data = err_body.get('error_data', {})
            log.error(f'[CRM] Error enviando a {destino_wa}: code={err_code} msg={err_msg} data={err_data} body={resp.text[:500]}')
            # Código 131026: ventana de 24h expirada — solo se permiten templates
            if '131026' in str(err_code) or '131026' in str(err_msg):
                return jsonify({
                    'ok': False,
                    'ventana_cerrada': True,
                    'error': 'Ventana de 24h cerrada — el cliente no ha escrito recientemente.',
                }), 400
            return jsonify({'ok': False, 'error': f'({err_code}) {err_msg} [to:{destino_wa}]'}), 400
        except Exception:
            err_msg = 'Error al enviar (API WhatsApp)'
            log.error(f'[CRM] Error enviando a {destino_wa}: {resp.text[:400]}')
        return jsonify({'ok': False, 'error': err_msg}), 400


# ── API — iniciar conversación vía template (sin ventana de 24h) ─
@crm_bp.route('/api/iniciar-conversacion', methods=['POST'])
@login_required
@require_role('Master')
def api_iniciar_conversacion():
    """Envía el template de reactivación para abrir ventana con el cliente."""
    from app.services.wa_bot import send_template
    from app.models.wa_bot_session import WaBotSession
    from app.models.exchange_rate import ExchangeRate

    data   = request.get_json(silent=True) or {}
    numero = data.get('numero', '').strip()
    if not numero:
        return jsonify({'ok': False, 'error': 'Falta numero'}), 400

    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    destino = f'+{digits}'

    # Nombre del contacto
    ses = WaBotSession.query.filter_by(numero=destino).first()
    nombre = ''
    if ses:
        nombre = (getattr(ses, 'nombre_guardado', '') or getattr(ses, 'nombre', '') or '').strip()
    if not nombre:
        prev = WaMessage.query.filter(
            WaMessage.numero == destino,
            WaMessage.nombre != '',
            WaMessage.nombre != None,
        ).order_by(WaMessage.id.desc()).first()
        nombre = (prev.nombre or '').strip() if prev else ''
    if not nombre:
        nombre = 'Estimado/a'

    # TC actual
    try:
        rates  = ExchangeRate.get_current_rates()
        compra = str(round(rates['compra'], 4))
        venta  = str(round(rates['venta'],  4))
    except Exception:
        compra = '3.75'
        venta  = '3.77'

    try:
        send_template(
            destino,
            CAMPANA_TEMPLATE_NAME,
            CAMPANA_TEMPLATE_LANG,
            [nombre, compra, venta],
            header_image_url=CAMPANA_BANNER_URL,
        )
        # Guardar en historial
        prev = WaMessage.query.filter(
            WaMessage.numero == destino,
            WaMessage.nombre != '',
            WaMessage.nombre != None,
            WaMessage.direccion != 'interna',
        ).order_by(WaMessage.id.desc()).first()
        empresa_contacto = prev.empresa if prev else ''
        msg = WaMessage(
            numero    = destino,
            nombre    = nombre if nombre != 'Estimado/a' else '',
            empresa   = empresa_contacto,
            mensaje   = f'[Reactivación] Template {CAMPANA_TEMPLATE_NAME} — TC compra {compra} / venta {venta}',
            direccion = 'saliente',
            leido     = True,
            tipo      = 'mensaje',
            origen    = 'asesor',
        )
        db.session.add(msg)
        db.session.commit()
        return jsonify({'ok': True})
    except Exception as e:
        log.error(f'[CRM] Error iniciar-conversacion {destino}: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API — enviar imagen ──────────────────────────────────────────
@crm_bp.route('/api/enviar-imagen', methods=['POST'])
@login_required
@require_role('Master')
def api_enviar_imagen():
    numero  = request.form.get('numero', '').strip()
    caption = request.form.get('caption', '').strip()
    imagen  = request.files.get('imagen')

    if not numero or not imagen:
        return jsonify({'ok': False, 'error': 'Faltan datos'}), 400

    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    numero_db  = f'+{digits}'
    destino_wa = digits

    auth_hdr = {'Authorization': f'Bearer {WA_ACCESS_TOKEN}'}
    mime     = imagen.mimetype or 'image/jpeg'

    # 1. Subir media a WhatsApp
    upload_url = f'{META_BASE_URL}/{WA_PHONE_ID}/media'
    try:
        up = http_req.post(
            upload_url,
            headers=auth_hdr,
            files={'file': (imagen.filename, imagen.stream, mime)},
            data={'messaging_product': 'whatsapp', 'type': mime},
            timeout=30,
        )
        up.raise_for_status()
        media_id = up.json().get('id')
    except Exception as e:
        log.error(f'[CRM] Error subiendo imagen: {e}')
        return jsonify({'ok': False, 'error': 'Error al subir imagen'}), 400

    # 2. Enviar mensaje de imagen
    payload = {
        'messaging_product': 'whatsapp',
        'to': destino_wa,
        'type': 'image',
        'image': {'id': media_id},
    }
    if caption:
        payload['image']['caption'] = caption

    resp = http_req.post(
        WA_API_URL,
        headers={**auth_hdr, 'Content-Type': 'application/json'},
        json=payload, timeout=15,
    )
    if resp.status_code == 200:
        prev2 = WaMessage.query.filter(
            WaMessage.numero.in_([numero_db, destino_wa]),
            WaMessage.nombre != '',
            WaMessage.nombre != None,
            WaMessage.direccion != 'interna',
        ).order_by(WaMessage.id.desc()).first()
        msg = WaMessage(
            numero=numero_db,
            nombre=prev2.nombre if prev2 else '',
            empresa=prev2.empresa if prev2 else '',
            mensaje=caption or '[Imagen]',
            direccion='saliente', leido=True, media_tipo='image',
            tipo='mensaje', origen='asesor',
        )
        db.session.add(msg)
        try:
            from app.models.wa_bot_session import WaBotSession
            ses = WaBotSession.query.filter_by(numero=numero_db).first()
            if ses:
                ses.estado_atencion = 'en_atencion'
                ses.assigned_to     = current_user.id
        except Exception:
            pass
        db.session.commit()
        return jsonify({'ok': True})
    else:
        err = resp.json().get('error', {}).get('message', 'Error API')
        log.error(f'[CRM] Error enviando imagen a {destino_wa}: {err}')
        return jsonify({'ok': False, 'error': err}), 400


# ── API — registro desde campana externa (script local) ──────────
@crm_bp.route('/api/registro-campana', methods=['POST'])
@csrf.exempt
def api_registro_campana():
    """Recibe los mensajes enviados por campana_wa_lfc.py y los guarda como salientes."""
    api_key = request.headers.get('X-API-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data    = request.get_json(silent=True) or {}
    numero  = data.get('numero', '').strip()
    nombre  = data.get('nombre', '').strip()
    empresa = data.get('empresa', '').strip()
    mensaje = data.get('mensaje', '').strip()

    if not numero or not mensaje:
        return jsonify({'ok': False, 'error': 'Faltan datos'}), 400

    # Normalizar a formato E.164 (+51XXXXXXXXX) para unificar con webhook/bot
    _digits = ''.join(c for c in numero if c.isdigit())
    if not _digits.startswith('51'):
        _digits = f'51{_digits}'
    numero = f'+{_digits}'

    # Actualizar nombre/empresa en mensajes previos si estaban vacíos
    if nombre or empresa:
        WaMessage.query.filter_by(numero=numero, nombre='').update({'nombre': nombre})
        WaMessage.query.filter_by(numero=numero, empresa='').update({'empresa': empresa})

    db.session.add(WaMessage(
        numero    = numero,
        nombre    = nombre,
        empresa   = empresa,
        mensaje   = mensaje,
        direccion = 'saliente',
        leido     = True,
        tipo      = 'mensaje',
        origen    = 'campaña',
    ))

    # Vincular al prospecto si hay coincidencia por teléfono
    try:
        from app.models.prospecto import Prospecto, ActividadProspecto
        from app.models.user import User
        from sqlalchemy import or_ as _or
        from app.utils.formatters import now_peru as _now
        import re as _re
        digits = _re.sub(r'\D', '', numero)
        if digits.startswith('51') and len(digits) == 11:
            digits = digits[2:]
        if digits:
            p = (Prospecto.query
                 .filter(_or(
                     Prospecto.telefono     == digits,
                     Prospecto.telefono_alt == digits,
                     Prospecto.telefono_3   == digits,
                     Prospecto.telefono_4   == digits,
                     Prospecto.contacto_wa  == digits,
                 )).first())
            if p:
                sys_user = User.query.filter_by(role='Master').order_by(User.id).first()
                uid = sys_user.id if sys_user else 1
                act = ActividadProspecto(
                    prospecto_id=p.id,
                    user_id=uid,
                    tipo='whatsapp',
                    canal='whatsapp',
                    descripcion=f'WhatsApp enviado (campaña): {mensaje[:120]}',
                    resultado='Enviado',
                )
                db.session.add(act)
                Prospecto.query.filter_by(id=p.id).update({
                    'fecha_ultimo_contacto': _now().strftime('%Y-%m-%d %H:%M'),
                    'estado_comercial': 'contactado',
                }, synchronize_session=False)
    except Exception as _e:
        log.warning(f'[CRM Campaña] No se pudo vincular WA a prospecto: {_e}')

    db.session.commit()
    log.info(f'[CRM Campaña] Registrado envío → {numero} ({nombre})')
    return jsonify({'ok': True})


# ── API — perfil + actividades para right panel ──────────────────
@crm_bp.route('/api/actividades/<path:numero>')
@login_required
def api_actividades(numero):
    """Devuelve perfil + actividades + stats de campaña para un número."""
    from sqlalchemy import func as _func
    import re as _re
    from app.models.client import Client
    from app.models.prospecto import Prospecto, ActividadProspecto
    from app.models.wa_campana_prospecto import WaCampanaProspecto
    from sqlalchemy import or_ as _or

    try:
        raw = _re.sub(r'\D', '', numero)
        if raw.startswith('51') and len(raw) == 11:
            num9 = raw[2:]
        elif len(raw) == 9:
            num9 = raw
        else:
            num9 = raw
        num_e164 = f'+51{num9}'

        # ── Identificación del contacto (fuente de verdad: Client DB + Sheet) ──────
        from app.models.wa_prospecto_base import WaProspectoBase
        cliente_info = None
        client       = None
        prospecto_obj = None

        # 1) Cliente por TELÉFONO — Client.phone puede tener múltiples (sep ";")
        if num9:
            client = Client.query.filter(
                _or(
                    Client.phone.contains(num9),
                    Client.dni == num9,        # edge case: DNI = teléfono
                )
            ).first()

        # 2) Buscar en Prospecto por teléfono
        if not client and num9:
            prospecto_obj = Prospecto.query.filter(
                _or(
                    Prospecto.telefono     == num9,
                    Prospecto.telefono_alt == num9,
                    Prospecto.telefono_3   == num9,
                    Prospecto.telefono_4   == num9,
                    Prospecto.contacto_wa  == num9,
                )
            ).first()
            # Escalación por RUC: si el prospecto tiene RUC, verificar en Client
            if prospecto_obj and prospecto_obj.ruc:
                client = Client.query.filter_by(dni=str(prospecto_obj.ruc)).first()

        # 3) Verificación Sheet (WaProspectoBase — sincronizado desde Fuente de datos)
        sheet_info = None
        if num9:
            wb = WaProspectoBase.query.filter_by(numero=num9).first()
            if wb:
                sheet_info = {
                    'empresa':   wb.empresa or '',
                    'rubro':     wb.rubro   or '',
                    'resultado': (wb.resultado or '').upper().strip(),
                    'ruc':       wb.ruc or '',
                    'email':     wb.email or '',
                    'cargo':     wb.cargo or '',
                }
                # Si el Sheet registra CLIENTE y aún no encontramos Client por teléfono,
                # intentar por RUC del Sheet
                if not client and sheet_info.get('ruc'):
                    client = Client.query.filter_by(dni=sheet_info['ruc']).first()

        # 4) Construir cliente_info
        if client:
            cliente_info = {
                'tipo':         'cliente',
                'nombre':       f"{client.nombres or ''} {client.apellido_paterno or ''}".strip(),
                'razon_social': client.razon_social or '',
                'doc':          client.dni,
                'doc_tipo':     client.document_type,
                'email':        client.email or '',
                'canal':        client.registration_canal or '',
                'kyc':          client.kyc_status or '',
                'sheet_resultado': sheet_info.get('resultado') if sheet_info else '',
                'en_sheet':     sheet_info is not None,
            }
        elif sheet_info and sheet_info.get('resultado') in ('CLIENTE',):
            # Sheet dice CLIENTE pero no encontramos registro en DB → requiere revisión
            cliente_info = {
                'tipo':         'requiere_revision',
                'razon_social': sheet_info.get('empresa', ''),
                'ruc':          sheet_info.get('ruc', ''),
                'email':        sheet_info.get('email', ''),
                'rubro':        sheet_info.get('rubro', ''),
                'nota':         'Sheet lo clasifica como CLIENTE pero no hay registro en la base de datos.',
                'en_sheet':     True,
            }
        elif prospecto_obj:
            cliente_info = {
                'tipo':         'prospecto',
                'nombre':       prospecto_obj.nombre_contacto or '',
                'razon_social': prospecto_obj.razon_social or '',
                'ruc':          prospecto_obj.ruc or '',
                'email':        prospecto_obj.email or '',
                'estado':       prospecto_obj.estado_comercial or '',
                'rubro':        prospecto_obj.rubro or '',
                'sheet_resultado': sheet_info.get('resultado') if sheet_info else '',
                'en_sheet':     sheet_info is not None,
            }
        elif sheet_info:
            # Solo en Sheet (no en Prospecto ni Client)
            resultado = sheet_info.get('resultado', '')
            cliente_info = {
                'tipo':         'sheet_only',
                'razon_social': sheet_info.get('empresa', ''),
                'rubro':        sheet_info.get('rubro', ''),
                'email':        sheet_info.get('email', ''),
                'cargo':        sheet_info.get('cargo', ''),
                'ruc':          sheet_info.get('ruc', ''),
                'estado':       resultado,
                'en_sheet':     True,
            }

        # Stats de mensajes
        all_nums = list({numero, num_e164, num9})
        num_cond = WaMessage.numero.in_(all_nums)

        total_msgs = WaMessage.query.filter(num_cond).count()
        entrantes  = WaMessage.query.filter(num_cond, WaMessage.direccion == 'entrante').count()
        primer_msg = db.session.query(_func.min(WaMessage.created_at)).filter(num_cond).scalar()
        dias_contacto = (now_peru() - primer_msg).days if primer_msg else 0

        # Campañas WA
        campanas_q = WaCampanaProspecto.query.filter(
            WaCampanaProspecto.numero.in_(all_nums)
        ).order_by(WaCampanaProspecto.id.desc()).limit(5).all()
        campanas = [{
            'campana':    c.campana or '',
            'estado':     c.estado or 'enviado',
            'fecha':      c.creado_en.strftime('%d/%m %H:%M') if c.creado_en else '',
            'fecha_envio': c.fecha_envio.isoformat() if c.fecha_envio else None,
            'respondio':  c.respondio_en is not None,
        } for c in campanas_q]

        # Actividades
        actividades = []

        # Notas internas recientes
        notas = WaMessage.query.filter(
            num_cond, WaMessage.direccion == 'interna'
        ).order_by(WaMessage.id.desc()).limit(5).all()
        for n in notas:
            actividades.append({
                'tipo': 'nota',
                'descripcion': (n.mensaje or '')[:80],
                'fecha': n.created_at.strftime('%d/%m %H:%M') if n.created_at else '',
            })

        # ActividadProspecto si hay match
        if prospecto_obj:
            acts = ActividadProspecto.query.filter_by(
                prospecto_id=prospecto_obj.id
            ).order_by(ActividadProspecto.id.desc()).limit(8).all()
            for a in acts:
                actividades.append({
                    'tipo': a.tipo or 'default',
                    'descripcion': (a.descripcion or a.resultado or '')[:80],
                    'fecha': a.creado_en.strftime('%d/%m %H:%M') if getattr(a, 'creado_en', None) else '',
                })

        # Campañas como actividades
        for c in campanas_q[:3]:
            actividades.append({
                'tipo': 'campana',
                'descripcion': f"WA enviado — {c.estado or 'enviado'}",
                'fecha': c.creado_en.strftime('%d/%m %H:%M') if c.creado_en else '',
            })

        actividades = actividades[:12]

        return jsonify({
            'ok': True,
            'cliente_info': cliente_info,
            'stats': {
                'total_mensajes':    total_msgs,
                'mensajes_entrantes': entrantes,
                'campanas_enviadas': len(campanas_q),
                'dias_contacto':     max(dias_contacto, 0),
            },
            'campanas':    campanas,
            'actividades': actividades,
        })
    except Exception as e:
        log.error(f'[CRM] api_actividades error: {e}')
        return jsonify({'ok': False, 'error': str(e), 'cliente_info': None,
                        'stats': {}, 'campanas': [], 'actividades': []}), 500


# ── API — crear tarea programada ──────────────────────────────────
@crm_bp.route('/api/tarea', methods=['POST'])
@login_required
def api_tarea():
    """Guarda una tarea programada como nota interna en el chat."""
    data   = request.get_json(silent=True) or {}
    numero = data.get('numero', '').strip()
    texto  = data.get('texto', '').strip()
    fecha  = data.get('fecha', '').strip()
    if not numero or not texto:
        return jsonify({'ok': False, 'error': 'Faltan datos'}), 400

    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    numero_db = f'+{digits}'

    fecha_label = f' [{fecha}]' if fecha else ''
    mensaje     = f'📋 TAREA{fecha_label}: {texto}'

    nombre_asesor = getattr(current_user, 'username', '') or ''
    db.session.add(WaMessage(
        numero    = numero_db,
        nombre    = nombre_asesor,
        empresa   = '',
        mensaje   = mensaje,
        direccion = 'interna',
        leido     = True,
        tipo      = 'nota_interna',
        origen    = 'asesor',
    ))
    db.session.commit()
    return jsonify({'ok': True})


# ── API interna — exportar documentos de clientes ────────────────
@crm_bp.route('/api/clientes-docs', methods=['GET'])
@csrf.exempt
def api_clientes_docs():
    """Devuelve lista de DNI/RUC de todos los clientes registrados. Protegido por API key."""
    api_key = request.headers.get('X-API-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False}), 401
    try:
        from app.models.client import Client
        clientes = db.session.query(Client.dni, Client.document_type, Client.razon_social, Client.nombres, Client.apellido_paterno, Client.email).all()
        result = [{'dni': c.dni, 'tipo': c.document_type, 'razon_social': c.razon_social or '', 'nombre': f"{c.nombres or ''} {c.apellido_paterno or ''}".strip(), 'email': c.email} for c in clientes]
        return jsonify({'ok': True, 'total': len(result), 'clientes': result})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── WEBHOOK — verificación (GET) ─────────────────────────────────
@crm_bp.route('/webhook', methods=['GET'])
@csrf.exempt
def webhook_verify():
    mode      = request.args.get('hub.mode')
    token     = request.args.get('hub.verify_token')
    challenge = request.args.get('hub.challenge')
    if mode == 'subscribe' and token == WA_VERIFY_TOKEN:
        log.info('[CRM Webhook] Verificación OK')
        return challenge, 200
    return 'Forbidden', 403


# ── WEBHOOK — mensajes entrantes (POST) ──────────────────────────
@crm_bp.route('/webhook', methods=['POST'])
@csrf.exempt
def webhook_receive():
    # ── HMAC-SHA256 webhook signature validation ──────────────────────────────
    # WA_APP_SECRET configura la verificación de firma de Meta (X-Hub-Signature-256).
    # Modos:
    #   WA_APP_SECRET configurado → OBLIGATORIO: rechaza cualquier POST sin firma válida.
    #   WA_APP_SECRET ausente     → PERMISIVO: procesa sin validar (modo transición).
    #     → Registra WARNING en cada request para detectar cuándo se debe configurar.
    #     → Nunca silencioso: el operador siempre sabe que la validación está inactiva.
    # Para activar: configurar WA_APP_SECRET en Render Dashboard → Flask service.
    # Nota: NO loguear el valor del secreto ni fragmentos del mismo.
    _raw_body   = request.get_data()   # leer ANTES de cualquier otro acceso al body
    _sig_header = request.headers.get('X-Hub-Signature-256', '')
    _app_secret = WA_APP_SECRET  # cargado al inicio del módulo desde env var

    if _app_secret:
        # Verificación activa — cualquier firma ausente o inválida → 403
        if not _sig_header:
            log.warning('[CRM Webhook] X-Hub-Signature-256 ausente — rechazando (WA_APP_SECRET activo)')
            return jsonify({'error': 'Firma requerida'}), 403
        _expected = 'sha256=' + _hmac_mod.new(
            _app_secret.encode('utf-8'), _raw_body, _hashlib_mod.sha256
        ).hexdigest()
        if not _hmac_mod.compare_digest(_sig_header, _expected):
            log.warning('[CRM Webhook] Firma HMAC inválida — rechazando')
            return jsonify({'error': 'Firma inválida'}), 403
    else:
        # Modo transición: procesar sin validar, pero registrar para diagnóstico
        log.warning(
            '[CRM Webhook] WA_APP_SECRET no configurado — webhook sin validación HMAC. '
            'Configura WA_APP_SECRET en Render Dashboard para activar verificación.'
        )

    try:
        body     = request.get_json(silent=True) or {}
        entry    = body.get('entry', [{}])[0]
        changes  = entry.get('changes', [{}])[0]
        value    = changes.get('value', {})
        messages  = value.get('messages', [])
        contacts  = value.get('contacts', [])
        statuses  = value.get('statuses', [])

        # ── Delivery / read receipts para campañas WA Prospectos ─────────────
        if statuses:
            try:
                from app.models.wa_campana_prospecto import WaCampanaProspecto
                _ahora = now_peru()
                for st in statuses:
                    _st_wa_id  = st.get('id', '')
                    _st_status = st.get('status', '')  # sent / delivered / read / failed
                    if not _st_wa_id or not _st_status:
                        continue
                    registro = WaCampanaProspecto.query.filter_by(wa_id=_st_wa_id).first()
                    if not registro:
                        continue

                    # ── Protección de orden: no degradar estados confirmados ──
                    # Un webhook 'delivered' fuera de orden no debe revertir 'leido'.
                    # Un webhook 'failed' tardío no debe revertir 'leido'/'entregado'.
                    _estado_actual = registro.estado
                    _ORDEN = {'pendiente': 0, 'enviado': 1, 'fallido': 1,
                              'entregado': 2, 'leido': 3}
                    _orden_actual = _ORDEN.get(_estado_actual, 0)

                    if _st_status == 'delivered':
                        if _orden_actual < _ORDEN['entregado']:
                            registro.estado          = 'entregado'
                            registro.fecha_entregado = _ahora
                            registro.actualizado_en  = _ahora
                    elif _st_status == 'read':
                        if _orden_actual < _ORDEN['leido']:
                            registro.estado         = 'leido'
                            registro.fecha_leido    = _ahora
                            registro.actualizado_en = _ahora
                    elif _st_status == 'failed':
                        # Solo marcar fallido si aún no fue entregado/leído
                        if _orden_actual < _ORDEN['entregado']:
                            registro.estado         = 'fallido'
                            registro.actualizado_en = _ahora
                            # ── Capturar código de error Meta ──────────────
                            _errors = st.get('errors', [])
                            if _errors:
                                _err0 = _errors[0]
                                _code = int(_err0.get('code', 0) or 0)
                                _title = str(_err0.get('title', '') or '')[:100]
                                _msg   = str(_err0.get('message', '') or '')[:100]
                                registro.meta_error_code = _code or None
                                registro.error_msg = build_error_msg(_code, _title, _msg)
                                _cat, _retry = classify_error(_code)
                                registro.retry_eligible = _retry
                                # ── Propagar opt-out de Marketing Meta ─────
                                if _code in CODES_OPT_OUT_META:
                                    _num9 = normalize_phone_9d(registro.numero) or registro.numero[-9:]
                                    try:
                                        from app.models.wa_prospecto_base import WaProspectoBase
                                        _base = WaProspectoBase.query.filter_by(numero=_num9).first()
                                        if _base and not _base.opt_out_wa:
                                            _base.opt_out_wa = True
                                            _base.opt_out_at = _ahora
                                            _base.actualizado_en = _ahora
                                    except Exception as _oe:
                                        log.warning('[Webhook] No se pudo propagar opt-out Meta: %s', _oe)
                                # ── Propagar sin_wa (número confirmado sin WA) ──
                                if _code in CODES_SIN_WA:
                                    registro.wa_validado = 'sin_wa'
                                    _num9 = normalize_phone_9d(registro.numero) or registro.numero[-9:]
                                    try:
                                        from app.models.wa_prospecto_base import WaProspectoBase
                                        _base_sinwa = WaProspectoBase.query.filter_by(numero=_num9).first()
                                        if _base_sinwa:
                                            _base_sinwa.wa_validado    = 'sin_wa'
                                            _base_sinwa.actualizado_en = _ahora
                                    except Exception as _oe2:
                                        log.warning('[Webhook] No se pudo propagar sin_wa: %s', _oe2)
                db.session.commit()
            except Exception as _e:
                log.warning(f'[Webhook] Error actualizando WaCampanaProspecto statuses: {_e}')
                db.session.rollback()

        if not messages:
            return jsonify({'status': 'ok'})

        _newly_inserted = set()  # wa_ids insertados en este request; evita duplicados
        for msg in messages:
            numero    = f"+{msg.get('from', '')}"
            wa_id     = msg.get('id', '')
            tipo      = msg.get('type', '')

            media_id_val   = ''
            media_tipo_val = ''
            if tipo == 'text':
                texto = msg['text']['body']
            elif tipo == 'image':
                media_id_val   = msg.get('image', {}).get('id', '')
                media_tipo_val = 'image'
                caption        = msg.get('image', {}).get('caption', '')
                texto          = caption or '[Imagen]'
            elif tipo == 'sticker':
                media_id_val   = msg.get('sticker', {}).get('id', '')
                media_tipo_val = 'sticker'
                texto          = '[Sticker]'
            elif tipo == 'audio':
                media_id_val   = msg.get('audio', {}).get('id', '')
                media_tipo_val = 'audio'
                texto          = '[Audio de voz]'
            elif tipo == 'video':
                media_id_val   = msg.get('video', {}).get('id', '')
                media_tipo_val = 'video'
                caption        = msg.get('video', {}).get('caption', '')
                texto          = caption or '[Video]'
            elif tipo == 'document':
                media_id_val   = msg.get('document', {}).get('id', '')
                media_tipo_val = 'document'
                filename       = msg.get('document', {}).get('filename', 'Documento')
                texto          = filename
            elif tipo == 'contacts':
                import json as _json
                contact_list = msg.get('contacts', [])
                if contact_list:
                    c0     = contact_list[0]
                    cname  = c0.get('name', {}).get('formatted_name', 'Contacto')
                    phones = [p.get('phone', '') for p in c0.get('phones', []) if p.get('phone')]
                    emails = [e.get('email', '') for e in c0.get('emails', []) if e.get('email')]
                    texto  = '[CONTACTO:' + _json.dumps(
                        {'name': cname, 'phones': phones, 'emails': emails},
                        ensure_ascii=False
                    ) + ']'
                else:
                    texto = '[Contacto]'
            elif tipo == 'button':
                # Quick Reply button de template (distinto de interactive button_reply)
                texto = msg.get('button', {}).get('payload', '') or msg.get('button', {}).get('text', '') or '[button]'
                # ── Reactivación voluntaria — botones qoricash_reactivacion ────
                _btn_payload = msg.get('button', {}).get('payload', '')
                if _btn_payload in {'REACTIVAR_SI', 'Sí, deseo reactivarla', 'si_reactivar'}:
                    try:
                        from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria as _creac
                        _num9_reac = normalize_phone_9d(numero) or numero[-9:]
                        _r_reac = _creac(_num9_reac, 'si')
                        db.session.flush()
                        log.info('[WA-REACTIVACION] SI id=%s num=...%s accion=%s',
                                 _r_reac.get('suscriptor_id'), numero[-4:], _r_reac.get('accion'))
                    except Exception as _er:
                        log.error('[WA-REACTIVACION] Error procesando SI: %s', _er)
                elif _btn_payload in {'REACTIVAR_NO', 'No, gracias', 'no_reactivar'}:
                    try:
                        from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria as _creac
                        _num9_reac = normalize_phone_9d(numero) or numero[-9:]
                        _r_reac = _creac(_num9_reac, 'no')
                        db.session.flush()
                        log.info('[WA-REACTIVACION] NO id=%s num=...%s accion=%s',
                                 _r_reac.get('suscriptor_id'), numero[-4:], _r_reac.get('accion'))
                    except Exception as _er:
                        log.error('[WA-REACTIVACION] Error procesando NO: %s', _er)
            elif tipo == 'interactive':
                interactive = msg.get('interactive', {})
                i_type = interactive.get('type', '')
                if i_type == 'button_reply':
                    _btn_id = interactive.get('button_reply', {}).get('id', '')
                    texto = _btn_id
                    # ── Reactivación voluntaria — interactive button_reply ──────
                    if _btn_id in {'REACTIVAR_SI', 'si_reactivar'}:
                        try:
                            from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria as _creac
                            _num9_reac = normalize_phone_9d(numero) or numero[-9:]
                            _r_reac = _creac(_num9_reac, 'si')
                            db.session.flush()
                            log.info('[WA-REACTIVACION-INT] SI id=%s num=...%s',
                                     _r_reac.get('suscriptor_id'), numero[-4:])
                        except Exception as _er:
                            log.error('[WA-REACTIVACION-INT] Error SI: %s', _er)
                    elif _btn_id in {'REACTIVAR_NO', 'no_reactivar'}:
                        try:
                            from app.services.wa_suscriptor_service import confirmar_reactivacion_voluntaria as _creac
                            _num9_reac = normalize_phone_9d(numero) or numero[-9:]
                            _r_reac = _creac(_num9_reac, 'no')
                            db.session.flush()
                            log.info('[WA-REACTIVACION-INT] NO id=%s num=...%s',
                                     _r_reac.get('suscriptor_id'), numero[-4:])
                        except Exception as _er:
                            log.error('[WA-REACTIVACION-INT] Error NO: %s', _er)
                elif i_type == 'list_reply':
                    texto = interactive.get('list_reply', {}).get('id', '')
                else:
                    texto = f'[interactive:{i_type}]'
            else:
                import json as _json_dbg
                import logging as _log_dbg
                _log_dbg.getLogger(__name__).warning(f'[WEBHOOK-MSG-UNKNOWN] tipo={tipo} msg={_json_dbg.dumps(msg, ensure_ascii=False)[:500]}')
                texto = f'[{tipo}]'

            contacto = next((c for c in contacts if c.get('wa_id') == msg.get('from')), {})
            nombre   = contacto.get('profile', {}).get('name', '')

            # Buscar empresa desde mensajes anteriores
            prev = WaMessage.query.filter_by(numero=numero).first()
            empresa = prev.empresa if prev else ''

            # Dedup: skip if wa_id already stored (retry or duplicate delivery)
            if wa_id and WaMessage.query.filter_by(wa_id=wa_id).first():
                log.debug(f'[CRM Webhook] wa_id duplicado ignorado: {wa_id}')
                continue

            wa_msg = WaMessage(
                numero     = numero,
                nombre     = nombre,
                empresa    = empresa,
                mensaje    = texto,
                direccion  = 'entrante',
                wa_id      = wa_id,
                leido      = False,
                media_id   = media_id_val,
                media_tipo = media_tipo_val,
            )
            db.session.add(wa_msg)
            if wa_id:
                _newly_inserted.add(wa_id)

            # Vincular respuesta WA al prospecto
            try:
                from app.models.prospecto import Prospecto, ActividadProspecto
                import re as _re
                from sqlalchemy import or_ as _or
                from app.utils.formatters import now_peru as _now
                digits = _re.sub(r'\D', '', numero)
                if digits.startswith('51') and len(digits) == 11:
                    digits = digits[2:]
                if digits:
                    p = (Prospecto.query
                         .filter(_or(
                             Prospecto.telefono     == digits,
                             Prospecto.telefono_alt == digits,
                             Prospecto.telefono_3   == digits,
                             Prospecto.telefono_4   == digits,
                             Prospecto.contacto_wa  == digits,
                         )).first())
                    if p:
                        from app.models.user import User
                        sys_user = User.query.filter_by(role='Master').order_by(User.id).first()
                        uid = sys_user.id if sys_user else 1
                        act_in = ActividadProspecto(
                            prospecto_id=p.id,
                            user_id=uid,
                            tipo='whatsapp',
                            canal='whatsapp',
                            descripcion=f'WhatsApp recibido: {texto[:120]}',
                            resultado='Respondió',
                        )
                        db.session.add(act_in)
                        # Si estaba sin contactar o contactado, avanzar a interesado
                        if p.estado_comercial in (None, '', 'sin_contactar', 'contactado'):
                            p.estado_comercial = 'interesado'
                        Prospecto.query.filter_by(id=p.id).update({
                            'fecha_ultimo_contacto': _now().strftime('%Y-%m-%d %H:%M')
                        }, synchronize_session=False)
            except Exception as _e:
                log.warning(f'[CRM Webhook] No se pudo vincular WA entrante a prospecto: {_e}')

        db.session.commit()
        log.info(f'[CRM Webhook] {len(messages)} mensaje(s) recibido(s)')

        # Si una conversación marcada como "resuelta" recibe nuevo mensaje, resetear estado
        # También detectar opt-out de campaña WA (palabras clave de baja)
        # Opt-out keywords: palabras EXACTAS (no subcadenas) para evitar falsos positivos.
        # "baja" en "baja el dólar" NO debe activar opt-out.
        # Se usa split en tokens y comparación exacta.
        import re as _re_opt
        _OPT_OUT_TOKENS_EXACTOS = frozenset({
            'stop', 'baja', 'unsub', 'unsubscribe', 'detener',
        })
        _OPT_OUT_FRASES = [
            ['no', 'mas'],
            ['no', 'más'],
            ['no', 'quiero', 'recibir'],
            ['no', 'deseo', 'recibir'],
            ['darme', 'de', 'baja'],
            ['cancelar', 'suscripcion'],
            ['cancelar', 'suscripción'],
            ['quiero', 'baja'],
            ['dejar', 'de', 'recibir'],
            ['no', 'quiero', 'mensajes'],
        ]
        _CONTEXTO_FINANCIERO_OPT = frozenset({
            'dolar', 'dólar', 'euro', 'operacion', 'operación',
            'transaccion', 'transacción', 'cotizacion', 'cotización',
            'mercado', 'bajara', 'bajará', 'subira', 'subirá',
        })

        def _es_optout_wa(texto_raw: str) -> bool:
            toks = [t for t in _re_opt.split(r'[^\w]+', texto_raw.lower().strip()) if t]
            if set(toks) & _CONTEXTO_FINANCIERO_OPT:
                return False
            if set(toks) & _OPT_OUT_TOKENS_EXACTOS:
                return True
            n = None
            for frase in _OPT_OUT_FRASES:
                nf = len(frase)
                for i in range(len(toks) - nf + 1):
                    if toks[i:i+nf] == frase:
                        return True
            return False

        try:
            from app.models.wa_bot_session import WaBotSession
            for msg in messages:
                _num  = f"+{msg.get('from', '')}"
                _num9_opt = normalize_phone_9d(_num) or _num[-9:]
                _ses  = WaBotSession.query.filter_by(numero=_num).first()
                if _ses:
                    if getattr(_ses, 'estado_atencion', '') == 'resuelto':
                        _ses.estado_atencion = 'bot'
                    if msg.get('type') == 'text':
                        _txt = msg.get('text', {}).get('body', '').strip()
                        if _es_optout_wa(_txt):
                            _ses.opt_out_wa = True
                            log.info('[CRM-WA-CAMP] Opt-out automático registrado para %s', _num9_opt[-4:])
                            try:
                                from app.models.wa_prospecto_base import WaProspectoBase as _WPB
                                _bopt = _WPB.query.filter_by(numero=_num9_opt).first()
                                if _bopt and not _bopt.opt_out_wa:
                                    _bopt.opt_out_wa = True
                                    _bopt.opt_out_at = now_peru()
                                    _bopt.actualizado_en = now_peru()
                            except Exception as _oe2:
                                log.warning('[CRM-WA-CAMP] No se pudo propagar opt_out: %s', _oe2)
                            # OBJ 5 — R9: propagar baja también a WaSuscriptor (Fase 3B)
                            # Garantía: si falla, el error se registra con nivel ERROR
                            # (no WARNING) para que sea visible en Render logs.
                            # La baja se reintenta en el próximo commit vía revalidar_consentimiento().
                            try:
                                from app.services.wa_suscriptor_service import procesar_baja as _sus_baja
                                _r_baja = _sus_baja(_num, motivo='Opt-out vía chatbot/webhook',
                                                     actor='chatbot:opt_out')
                                if _r_baja.get('ok'):
                                    log.info('[CRM-WA-SUSCRIPTOR] Baja Fase3B procesada para ...%s',
                                             _num[-4:] if _num else '???')
                            except Exception as _sus_err3b:
                                # ERROR (no WARNING) — necesita revisión manual
                                log.error('[CRM-WA-SUSCRIPTOR] FALLO baja Fase3B numero=...%s err=%s '
                                          '— verificar manualmente en /dashboard/suscripciones',
                                          _num[-4:] if _num else '???', _sus_err3b)

                        # ── Conectar con servicio de suscripción Fase 2 ───────────
                        # El servicio gestiona sus propios estados y persiste en WaConsent.
                        # Solo actúa si reconoce el mensaje como comando de suscripción.
                        try:
                            from app.services.wa_suscripcion_service import chatbot_procesar_mensaje
                            _resp_suscripcion = chatbot_procesar_mensaje(_num9_opt, _txt)
                            if _resp_suscripcion:
                                # Enviar respuesta al usuario vía WA (best-effort)
                                try:
                                    from app.services.meta_wa_config import (
                                        get_messages_url, get_phone_id,
                                    )
                                    _wa_token = os.environ.get('WA_ACCESS_TOKEN', '')
                                    if _wa_token:
                                        import requests as _req_wa
                                        _req_wa.post(
                                            get_messages_url(),
                                            headers={'Authorization': f'Bearer {_wa_token}',
                                                     'Content-Type': 'application/json'},
                                            json={
                                                'messaging_product': 'whatsapp',
                                                'to': msg.get('from', ''),
                                                'type': 'text',
                                                'text': {'body': _resp_suscripcion},
                                            },
                                            timeout=5,
                                        )
                                except Exception as _wa_err:
                                    log.warning('[CRM-WA-SUSCRIPCION] No se pudo enviar respuesta: %s',
                                                _wa_err)
                        except Exception as _sus_err:
                            log.warning('[CRM-WA-SUSCRIPCION] Error procesando suscripcion: %s',
                                        _sus_err)

            db.session.commit()
        except Exception as _er:
            log.warning(f'[CRM Webhook] Error reseteando estado resuelto: {_er}')

        # ── Bot automático ────────────────────────────────────────
        # Solo procesa wa_ids nuevos (insertados en este request).
        # Mensajes duplicados o retried se ignoran por no estar en _newly_inserted.
        try:
            from app.services.wa_bot import handle_message as _bot
            for msg in messages:
                wa_id_b = msg.get('id', '')
                if wa_id_b not in _newly_inserted:
                    continue
                numero_b = f"+{msg.get('from', '')}"
                tipo_b   = msg.get('type', '')
                if tipo_b == 'text':
                    texto_b   = msg['text']['body']
                    media_b   = ''
                elif tipo_b == 'button':
                    # Quick Reply de template — mantener tipo 'button' para que el bot
                    # lo detecte y omita la bienvenida (este tipo SOLO ocurre en respuestas a templates)
                    texto_b = msg.get('button', {}).get('payload', '') or msg.get('button', {}).get('text', '')
                    media_b = ''
                elif tipo_b == 'interactive':
                    interactive_b = msg.get('interactive', {})
                    i_type_b = interactive_b.get('type', '')
                    if i_type_b == 'button_reply':
                        texto_b = interactive_b.get('button_reply', {}).get('id', '')
                    elif i_type_b == 'list_reply':
                        texto_b = interactive_b.get('list_reply', {}).get('id', '')
                    else:
                        texto_b = ''
                    media_b = ''
                elif tipo_b == 'image':
                    texto_b = msg.get('image', {}).get('caption', '')
                    media_b = msg.get('image', {}).get('id', '')
                elif tipo_b == 'document':
                    texto_b = msg.get('document', {}).get('filename', '')
                    media_b = msg.get('document', {}).get('id', '')
                else:
                    texto_b = ''
                    media_b = ''
                contacto_b     = next((c for c in contacts if c.get('wa_id') == msg.get('from')), {})
                nombre_b       = contacto_b.get('profile', {}).get('name', '')
                context_wa_id  = msg.get('context', {}).get('id', '')
                _bot(numero_b, nombre_b, tipo_b, texto_b, media_b, wa_id_b, context_wa_id=context_wa_id)
        except Exception as _eb:
            log.warning(f'[CRM Webhook] Bot error: {_eb}')

        # Emitir notificación real-time para cada mensaje entrante nuevo
        if messages:
            try:
                from app.services.notification_service import NotificationService
                unread = WaMessage.query.filter_by(leido=False, direccion='entrante').count()
                for msg in messages:
                    numero_ev = f"+{msg.get('from', '')}"
                    contacto_ev = next((c for c in contacts if c.get('wa_id') == msg.get('from')), {})
                    nombre_ev = contacto_ev.get('profile', {}).get('name', numero_ev)
                    tipo_ev = msg.get('type', '')
                    preview = msg['text']['body'][:60] if tipo_ev == 'text' else f'[{tipo_ev}]'
                    NotificationService.notify_new_wa_message(numero_ev, nombre_ev, preview, unread)
            except Exception as _es:
                log.warning(f'[CRM Webhook] Notif error: {_es}')

        # ── Email: notificar gerencia cuando inicia conversación nueva ──
        try:
            nums_seen = set()
            for msg in messages:
                if msg.get('type') not in ('text','image','audio','video','document','sticker','contacts','interactive'):
                    continue
                numero_n = f"+{msg.get('from','')}"
                if numero_n in nums_seen:
                    continue
                nums_seen.add(numero_n)
                # Contar mensajes entrantes previos (sin el que acabamos de guardar)
                prev_entrantes = (WaMessage.query
                    .filter_by(numero=numero_n, direccion='entrante')
                    .order_by(WaMessage.created_at.desc())
                    .limit(2).all())
                es_nueva = False
                if len(prev_entrantes) <= 1:
                    es_nueva = True   # primer mensaje de este número
                else:
                    penultimo = prev_entrantes[1]
                    if penultimo.created_at:
                        delta = now_peru() - penultimo.created_at
                        es_nueva = delta > timedelta(hours=_CONV_GAP_H)
                if es_nueva:
                    contacto_n = next((c for c in contacts if c.get('wa_id') == msg.get('from')), {})
                    nombre_n   = contacto_n.get('profile', {}).get('name', '') or numero_n
                    tipo_n     = msg.get('type', '')
                    preview_n  = msg['text']['body'][:200] if tipo_n == 'text' else f'[{tipo_n}]'
                    _enviar_notif_wa_email(numero_n, nombre_n, preview_n)
        except Exception as _en:
            log.warning(f'[CRM Webhook] Notif email error: {_en}')

    except Exception as e:
        log.error(f'[CRM Webhook] Error: {e}')

    return jsonify({'status': 'ok'})


# ── API — proxy de media WhatsApp ────────────────────────────────
@crm_bp.route('/api/media/<media_id>')
@login_required
@require_role('Master')
def api_media_proxy(media_id):
    """
    Sirve un archivo media de WhatsApp al browser.
    Prioridad:
      1. URL persistente en Cloudinary (media_local_path en wa_messages) — sobrevive >30 días.
      2. Proxy en vivo contra Meta API — funciona mientras el media_id sea válido.
    """
    from flask import Response, stream_with_context
    # Intento 1: copia persistente en Cloudinary — servida server-side (no redirect)
    # para no exponer la URL de Cloudinary y permitir assets con acceso restringido.
    try:
        from app.models.wa_message import WaMessage as _WaMsgProxy
        _persisted = _WaMsgProxy.query.filter_by(media_id=media_id).first()
        if _persisted and _persisted.media_local_path:
            import requests as _req_cld
            _path = _persisted.media_local_path
            # media_local_path puede contener:
            #   a) JSON {"public_id": ..., "resource_type": ..., "delivery_type": ...}
            #      (formato actual) — firmamos con el resource_type real del proveedor.
            #   b) URL completa (http/https) — registros anteriores; usar directamente
            #      (sin posibilidad de firma; el acceso depende del tipo de entrega original).
            if _path.startswith('{'):
                try:
                    import json as _json_proxy, cloudinary.utils as _cld_utils
                    _meta      = _json_proxy.loads(_path)
                    _pub_id    = _meta.get('public_id', '')
                    _res_type  = _meta.get('resource_type', 'image')
                    _del_type  = _meta.get('delivery_type', 'authenticated')
                    _signed, _ = _cld_utils.cloudinary_url(
                        _pub_id,
                        resource_type=_res_type,
                        type=_del_type,
                        sign_url=True,
                        secure=True,
                    )
                    _fetch_url = _signed or _pub_id
                except Exception as _cld_sign_err:
                    log.warning(f'[CRM] Error firmando URL Cloudinary: {_cld_sign_err}')
                    _fetch_url = _path
            else:
                # URL completa (registros anteriores): usar como está
                _fetch_url = _path
            _cld_r = _req_cld.get(_fetch_url, stream=True, timeout=20)
            if _cld_r.ok:
                _ct = _cld_r.headers.get('Content-Type', 'application/octet-stream')
                return Response(
                    stream_with_context(_cld_r.iter_content(chunk_size=8192)),
                    content_type=_ct,
                    headers={'Content-Disposition': f'inline; filename="{media_id}"'},
                )
    except Exception as _e_proxy:
        log.warning(f'[CRM] Error sirviendo media_local_path para {media_id}: {_e_proxy}')

    if not WA_ACCESS_TOKEN:
        return 'No access token', 503
    try:
        # Paso 1: obtener URL de descarga
        meta_r = http_req.get(
            f'{META_BASE_URL}/{media_id}',
            headers={'Authorization': f'Bearer {WA_ACCESS_TOKEN}'},
            timeout=10,
        )
        if not meta_r.ok:
            return 'Media no disponible', 404
        dl_url = meta_r.json().get('url', '')
        if not dl_url:
            return 'URL no encontrada', 404

        # Paso 2: descargar el archivo
        media_r = http_req.get(
            dl_url,
            headers={'Authorization': f'Bearer {WA_ACCESS_TOKEN}'},
            stream=True,
            timeout=20,
        )
        if not media_r.ok:
            return 'Error descargando media', 502

        content_type = media_r.headers.get('Content-Type', 'application/octet-stream')
        return Response(
            stream_with_context(media_r.iter_content(chunk_size=8192)),
            content_type=content_type,
            headers={'Cache-Control': 'private, max-age=86400'},
        )
    except Exception as e:
        log.error(f'[CRM] media_proxy error: {e}')
        return 'Error interno', 500


# ── API — contador de mensajes WA no leídos ───────────────────────
@crm_bp.route('/api/wa-novedades')
@login_required
@require_role('Master')
def api_wa_novedades():
    """Devuelve el conteo de mensajes entrantes no leídos."""
    try:
        from app.models.wa_bot_session import WaBotSession
        count = WaMessage.query.filter_by(leido=False, direccion='entrante').count()
        esp = WaBotSession.query.filter_by(estado_atencion='esperando').count()
        return jsonify({'ok': True, 'unread': count, 'no_leidos': count,
                        'nuevos_mensajes': count, 'esperando_asesor': esp})
    except Exception as e:
        log.error(f'[CRM] wa-novedades error: {e}')
        return jsonify({'ok': True, 'unread': 0, 'no_leidos': 0,
                        'nuevos_mensajes': 0, 'esperando_asesor': 0})


# ── IMPORT desde Google Sheets (uso único) ────────────────────────
@crm_bp.route('/import-sheets')
@login_required
@require_role('Master')
def import_sheets():
    """Lee WA_Respuestas del Sheets master e importa a la BD. Idempotente por wa_id."""
    try:
        import gspread
        from google.oauth2.credentials import Credentials as GCreds
        from google.auth.transport.requests import Request as GRequest

        SCOPES = [
            'https://www.googleapis.com/auth/spreadsheets',
            'https://www.googleapis.com/auth/drive.file',
        ]
        SHEETS_ID = os.environ.get('WA_SHEETS_ID', '1JERPeGFzZPkgB9of22gFGf6_ckJjAOnnR0bxDA55c-A')

        creds_data = {
            'client_id':     os.environ.get('GOOGLE_CLIENT_ID', ''),
            'client_secret': os.environ.get('GOOGLE_CLIENT_SECRET', ''),
            'refresh_token': os.environ.get('GOOGLE_REFRESH_TOKEN', ''),
            'token_uri':     'https://oauth2.googleapis.com/token',
        }
        creds = GCreds.from_authorized_user_info(creds_data, SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(GRequest())

        gc = gspread.Client(auth=creds)
        sh = gc.open_by_key(SHEETS_ID)
        ws = sh.worksheet('WA_Respuestas')
        filas = ws.get_all_values()

        if len(filas) <= 1:
            return jsonify({'ok': True, 'importados': 0, 'msg': 'Hoja vacía'})

        headers = [h.strip() for h in filas[0]]
        idx = {h: i for i, h in enumerate(headers)}

        importados = omitidos = 0
        for row in filas[1:]:
            def g(col): return row[idx[col]].strip() if col in idx and idx[col] < len(row) else ''

            wa_id   = g('WA_ID')
            numero  = g('NÚMERO')
            nombre  = g('NOMBRE')
            empresa = g('EMPRESA')
            mensaje = g('MENSAJE')
            fecha_s = g('FECHA')

            if not numero or not mensaje:
                continue

            if wa_id and WaMessage.query.filter_by(wa_id=wa_id).first():
                omitidos += 1
                continue

            created = now_peru()
            for fmt in ('%d/%m/%Y %H:%M', '%Y-%m-%d %H:%M', '%d/%m/%Y'):
                try:
                    created = datetime.strptime(fecha_s[:16], fmt[:len(fecha_s[:16])])
                    break
                except Exception:
                    pass

            db.session.add(WaMessage(
                numero     = numero,
                nombre     = nombre,
                empresa    = empresa,
                mensaje    = mensaje,
                direccion  = 'entrante',
                wa_id      = wa_id,
                leido      = False,
                created_at = created,
            ))
            importados += 1

        db.session.commit()
        log.info(f'[CRM] Import Sheets: {importados} importados, {omitidos} omitidos')
        return jsonify({'ok': True, 'importados': importados, 'omitidos': omitidos})

    except Exception as e:
        log.error(f'[CRM] import_sheets error: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API interna — importar prospectos en lote ─────────────────────
@crm_bp.route('/api/import-prospectos', methods=['POST'])
@csrf.exempt
def api_import_prospectos():
    """Inserta lotes de prospectos. Protegido por CRM_API_KEY."""
    api_key = request.headers.get('X-API-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.prospecto import Prospecto

    data   = request.get_json(silent=True) or {}
    action = data.get('action', 'insert')

    if action == 'truncate':
        from sqlalchemy import text
        db.session.execute(text("TRUNCATE TABLE prospectos CASCADE"))
        db.session.commit()
        return jsonify({'ok': True, 'msg': 'Tabla limpiada'})

    if action == 'count':
        return jsonify({'ok': True, 'total': Prospecto.query.count()})

    if action == 'lfc_emails':
        rows = Prospecto.query.filter(
            Prospecto.cliente_lfc.isnot(None), Prospecto.cliente_lfc != '',
            Prospecto.email.isnot(None), Prospecto.email != ''
        ).with_entities(
            Prospecto.id, Prospecto.razon_social, Prospecto.email,
            Prospecto.estado_comercial, Prospecto.estado_email,
            Prospecto.fecha_ultimo_contacto
        ).all()
        return jsonify({
            'ok': True,
            'total': len(rows),
            'emails': [{
                'id':                   r.id,
                'razon_social':         r.razon_social or '',
                'email':                r.email,
                'estado':               r.estado_comercial or '',
                'estado_email':         r.estado_email or '',
                'fecha_ultimo_contacto': r.fecha_ultimo_contacto or '',
            } for r in rows],
        })

    if action == 'restore_lfc_batch':
        emails_list = data.get('emails', [])
        if not emails_list:
            return jsonify({'ok': False, 'error': 'emails requerido'}), 400
        emails_lower = {e.lower().strip() for e in emails_list}
        updated = 0
        not_found = []
        for email in emails_lower:
            p = Prospecto.query.filter(
                db.func.lower(Prospecto.email) == email
            ).first()
            if p:
                p.cliente_lfc = 'LFC'
                updated += 1
            else:
                not_found.append(email)
        db.session.commit()
        return jsonify({'ok': True, 'updated': updated, 'not_found': len(not_found)})

    if action == 'update_contacto_batch':
        from app.models.prospecto import ActividadProspecto
        from app.models.user import User
        ids     = data.get('ids', [])
        ts      = now_peru()
        ts_str  = ts.strftime("%Y-%m-%d %H:%M")
        # Usar el primer usuario admin disponible para actividades automáticas
        sistema_user = User.query.order_by(User.id.asc()).first()
        sistema_uid  = sistema_user.id if sistema_user else None
        updated = 0
        for pid in ids:
            p = db.session.get(Prospecto, pid)
            if not p:
                continue
            p.fecha_ultimo_contacto  = ts_str
            p.fecha_proximo_contacto = (ts + timedelta(days=3)).strftime("%Y-%m-%d %H:%M")
            if not p.fecha_primer_contacto:
                p.fecha_primer_contacto = ts_str
            p.num_contactos = (p.num_contactos or 0) + 1
            if sistema_uid:
                act = ActividadProspecto(
                    prospecto_id=p.id, user_id=sistema_uid,
                    tipo='email', canal='email',
                    bandeja='ggarcia@qoricash.pe',
                    descripcion='Correo de precios LFC enviado (campaña automática)',
                    resultado='Enviado',
                )
                db.session.add(act)
            updated += 1
        db.session.commit()
        return jsonify({'ok': True, 'updated': updated})

    if action == 'lfc_stats':
        from sqlalchemy import func
        total_lfc = Prospecto.query.filter(
            Prospecto.cliente_lfc.isnot(None), Prospecto.cliente_lfc != ''
        ).count()
        con_email = Prospecto.query.filter(
            Prospecto.cliente_lfc.isnot(None), Prospecto.cliente_lfc != '',
            Prospecto.email.isnot(None), Prospecto.email != ''
        ).count()
        valores = db.session.query(Prospecto.cliente_lfc, func.count()).filter(
            Prospecto.cliente_lfc.isnot(None), Prospecto.cliente_lfc != ''
        ).group_by(Prospecto.cliente_lfc).order_by(func.count().desc()).all()
        return jsonify({
            'ok': True,
            'total_lfc': total_lfc,
            'con_email': con_email,
            'sin_email': total_lfc - con_email,
            'valores': [{'valor': v, 'cantidad': c} for v, c in valores],
        })

    if action == 'update_email_prospecto':
        # Actualiza el email de un prospecto y agrega nota de cambio
        from app.models.prospecto import ActividadProspecto
        from app.models.user import User
        email_viejo = (data.get('email_viejo') or '').strip().lower()
        email_nuevo = (data.get('email_nuevo') or '').strip().lower()
        if not email_viejo or not email_nuevo:
            return jsonify({'ok': False, 'error': 'email_viejo y email_nuevo requeridos'}), 400
        p = Prospecto.query.filter(db.func.lower(Prospecto.email) == email_viejo).first()
        if not p:
            return jsonify({'ok': False, 'error': f'Prospecto no encontrado: {email_viejo}'}), 404
        sistema_user = User.query.order_by(User.id.asc()).first()
        sistema_uid  = sistema_user.id if sistema_user else None
        p.email = email_nuevo
        if sistema_uid:
            act = ActividadProspecto(
                prospecto_id=p.id,
                user_id=sistema_uid,
                tipo='sistema',
                canal='email',
                bandeja='ggarcia@qoricash.pe',
                descripcion=f'Email actualizado automáticamente: {email_viejo} → {email_nuevo} (notificación de cambio de dirección recibida)',
                resultado='Email actualizado',
            )
            db.session.add(act)
        db.session.commit()
        return jsonify({'ok': True, 'razon_social': p.razon_social, 'email_nuevo': email_nuevo})

    if action == 'marcar_bounces':
        # Marca emails rebotados en prospectos y agrega nota en ActividadProspecto
        from app.models.prospecto import ActividadProspecto
        from app.models.user import User
        emails_list = data.get('emails', [])  # [{"email": "...", "razon": "..."}]
        bandeja     = data.get('bandeja', 'ggarcia@qoricash.pe')
        sistema_user = User.query.order_by(User.id.asc()).first()
        sistema_uid  = sistema_user.id if sistema_user else None
        marcados = 0
        no_encontrados = []
        for item in emails_list:
            email  = (item.get('email') or '').strip().lower().rstrip('.')
            razon  = (item.get('razon') or 'Email rebotado — dirección inválida')[:200]
            if not email or '@' not in email:
                continue
            p = Prospecto.query.filter(
                db.func.lower(Prospecto.email) == email
            ).first()
            if not p:
                no_encontrados.append(email)
                continue
            # Marcar estado_email como rebote (NO nullificar email, conservar para referencia)
            p.estado_email = 'rebote'
            # Agregar actividad/nota en timeline
            if sistema_uid:
                act = ActividadProspecto(
                    prospecto_id=p.id,
                    user_id=sistema_uid,
                    tipo='bounce',
                    canal='email',
                    bandeja=bandeja,
                    descripcion=f'Email inválido / rebote detectado automáticamente. Razón: {razon}',
                    resultado='Rebote',
                    nuevo_estado='rebote',
                )
                db.session.add(act)
            marcados += 1
        db.session.commit()
        return jsonify({
            'ok': True,
            'marcados': marcados,
            'no_encontrados': len(no_encontrados),
            'emails_no_encontrados': no_encontrados[:20],
        })

    if action == 'prospeccion_emails':
        # Prospectos NO-LFC con email válido, para campaña de precios
        rows = Prospecto.query.filter(
            db.or_(Prospecto.cliente_lfc.is_(None), Prospecto.cliente_lfc == ''),
            Prospecto.email.isnot(None), Prospecto.email != '',
            db.or_(
                Prospecto.estado_comercial.is_(None),
                ~Prospecto.estado_comercial.in_(['no_contactar', 'no contactar']),
            ),
            db.or_(
                Prospecto.estado_email.is_(None),
                ~Prospecto.estado_email.in_(['rebote', 'bounce', 'no_contactar', 'no contactar', 'rechazado']),
            ),
        ).with_entities(
            Prospecto.id, Prospecto.razon_social, Prospecto.email,
            Prospecto.estado_comercial, Prospecto.estado_email,
            Prospecto.fecha_ultimo_contacto
        ).all()
        return jsonify({
            'ok': True,
            'total': len(rows),
            'emails': [{
                'id':                    r.id,
                'razon_social':          r.razon_social or '',
                'email':                 r.email,
                'estado':                r.estado_comercial or '',
                'estado_email':          r.estado_email or '',
                'fecha_ultimo_contacto': r.fecha_ultimo_contacto or '',
            } for r in rows],
        })

    if action == 'update_prospeccion_batch':
        from app.models.prospecto import ActividadProspecto
        from app.models.user import User
        ids     = data.get('ids', [])
        bandeja = data.get('bandeja', 'ggarcia@qoricash.pe')
        ts      = now_peru()
        ts_str  = ts.strftime("%Y-%m-%d %H:%M")
        sistema_user = User.query.order_by(User.id.asc()).first()
        sistema_uid  = sistema_user.id if sistema_user else None
        updated = 0
        for pid in ids:
            p = db.session.get(Prospecto, pid)
            if not p:
                continue
            p.fecha_ultimo_contacto  = ts_str
            p.fecha_proximo_contacto = (ts + timedelta(days=3)).strftime("%Y-%m-%d %H:%M")
            if not p.fecha_primer_contacto:
                p.fecha_primer_contacto = ts_str
            p.num_contactos = (p.num_contactos or 0) + 1
            if sistema_uid:
                act = ActividadProspecto(
                    prospecto_id=p.id, user_id=sistema_uid,
                    tipo='email', canal='email',
                    bandeja=bandeja,
                    descripcion='Correo de precios enviado (campaña automática)',
                    resultado='Enviado',
                )
                db.session.add(act)
            updated += 1
        db.session.commit()
        return jsonify({'ok': True, 'updated': updated})

    if action == 'export_all':
        # Exporta TODOS los prospectos con campos completos (incluyendo LFC)
        from app.models.prospecto import Prospecto as P, AsignacionProspecto, ActividadProspecto, ProspectoEmail
        from sqlalchemy import func as _func
        prosp_all = P.query.order_by(P.id.asc()).all()
        ids_all   = [p.id for p in prosp_all]
        # Trader map
        asigs_all = AsignacionProspecto.query.filter(
            AsignacionProspecto.prospecto_id.in_(ids_all),
            AsignacionProspecto.activo == True
        ).all() if ids_all else []
        tmap_all = {}
        for a in asigs_all:
            if a.prospecto_id not in tmap_all and a.trader:
                tmap_all[a.prospecto_id] = a.trader.username
        # Emails extra
        extras_all = ProspectoEmail.query.filter(
            ProspectoEmail.prospecto_id.in_(ids_all),
            ProspectoEmail.activo == True,
        ).all() if ids_all else []
        emap_all = {}
        for e in extras_all:
            emap_all.setdefault(e.prospecto_id, []).append(e.email)
        # Última actividad
        lat_subq = (
            db.session.query(
                ActividadProspecto.prospecto_id,
                _func.max(ActividadProspecto.creado_en).label('max_ts'),
            ).group_by(ActividadProspecto.prospecto_id).subquery()
        )
        act_rows_all = (
            db.session.query(ActividadProspecto)
            .join(lat_subq, (ActividadProspecto.prospecto_id == lat_subq.c.prospecto_id) &
                  (ActividadProspecto.creado_en == lat_subq.c.max_ts))
            .all()
        )
        amap_all = {a.prospecto_id: a for a in act_rows_all}
        result = []
        for p in prosp_all:
            extra_emails = emap_all.get(p.id, [])
            ult = amap_all.get(p.id)
            result.append({
                'id':                     p.id,
                'razon_social':           p.razon_social or '',
                'ruc':                    p.ruc or '',
                'tipo':                   p.tipo or '',
                'rubro':                  p.rubro or '',
                'departamento':           p.departamento or '',
                'provincia':              p.provincia or '',
                'distrito':               getattr(p, 'distrito', '') or '',
                'web':                    getattr(p, 'web', '') or '',
                'nombre_contacto':        p.nombre_contacto or '',
                'cargo':                  p.cargo or '',
                'email':                  p.email or '',
                'email_alt':              p.email_alt or '',
                'emails_extra':           extra_emails,
                'telefono':               p.telefono or '',
                'telefono_alt':           getattr(p, 'telefono_alt', '') or '',
                'telefono_3':             getattr(p, 'telefono_3', '') or '',
                'telefono_4':             getattr(p, 'telefono_4', '') or '',
                'tamano_empresa':         getattr(p, 'tamano_empresa', '') or '',
                'volumen_estimado_usd':   float(getattr(p, 'volumen_estimado_usd', None) or 0) or None,
                'prioridad':              getattr(p, 'prioridad', '') or '',
                'cliente_lfc':            p.cliente_lfc or '',
                'score':                  p.score or 0,
                'clasificacion':          p.clasificacion or '',
                'canal':                  p.canal or '',
                'fuente':                 p.fuente or '',
                'remitente':              p.remitente or '',
                'tipo_ultimo_envio':      p.tipo_ultimo_envio or '',
                'contacto_wa':            getattr(p, 'contacto_wa', '') or '',
                'estado_email':           p.estado_email or '',
                'estado_comercial':       p.estado_comercial or '',
                'nivel_interes':          p.nivel_interes or '',
                'grupo':                  p.grupo or '',
                'notas':                  p.notas or '',
                'sin_whatsapp':           getattr(p, 'sin_whatsapp', False) or False,
                'fecha_primer_contacto':  p.fecha_primer_contacto or '',
                'fecha_ultimo_contacto':  p.fecha_ultimo_contacto or '',
                'fecha_proximo_contacto': p.fecha_proximo_contacto or '',
                'num_contactos':          p.num_contactos or 0,
                'trader':                 tmap_all.get(p.id, ''),
                'ult_actividad_tipo':     ult.tipo if ult else '',
                'ult_actividad_fecha':    ult.creado_en.strftime('%Y-%m-%d %H:%M') if ult and ult.creado_en else '',
                'ult_actividad_desc':     (ult.descripcion or '')[:200] if ult else '',
                'creado_en':              p.creado_en.strftime('%Y-%m-%d %H:%M') if p.creado_en else '',
                'actualizado_en':         p.actualizado_en.strftime('%Y-%m-%d %H:%M') if p.actualizado_en else '',
            })
        return jsonify({'ok': True, 'total': len(result), 'prospectos': result})

    if action == 'list_identifiers':
        # Devuelve RUC + razon_social de todos los prospectos
        from app.models.client import Client
        prosp = Prospecto.query.with_entities(
            Prospecto.ruc, Prospecto.razon_social, Prospecto.email
        ).all()
        clientes = Client.query.with_entities(
            Client.dni, Client.razon_social, Client.email,
            Client.document_type
        ).all()
        return jsonify({
            'ok': True,
            'prospectos': [
                {'ruc': r.ruc, 'razon_social': r.razon_social, 'email': r.email}
                for r in prosp
            ],
            'clientes': [
                {
                    'ruc': c.dni if c.document_type == 'RUC' else None,
                    'razon_social': c.razon_social,
                    'email': c.email,
                    'document_type': c.document_type
                }
                for c in clientes
            ],
        })

    if action == 'delete_prospecto':
        from app.models.prospecto import AsignacionProspecto, ActividadProspecto, ProspectoEmail, SeguimientoProspecto
        email = (data.get('email') or '').strip().lower()
        if not email:
            return jsonify({'ok': False, 'error': 'email requerido'}), 400
        p = Prospecto.query.filter(db.func.lower(Prospecto.email) == email).first()
        if not p:
            return jsonify({'ok': False, 'error': f'No encontrado: {email}'}), 404
        pid = p.id
        razon = p.razon_social
        AsignacionProspecto.query.filter_by(prospecto_id=pid).delete()
        ActividadProspecto.query.filter_by(prospecto_id=pid).delete()
        ProspectoEmail.query.filter_by(prospecto_id=pid).delete()
        SeguimientoProspecto.query.filter_by(prospecto_id=pid).delete()
        db.session.delete(p)
        db.session.commit()
        return jsonify({'ok': True, 'eliminado': {'id': pid, 'razon_social': razon, 'email': email}})

    if action == 'delete_por_nombre':
        from app.models.prospecto import AsignacionProspecto, ActividadProspecto, ProspectoEmail, SeguimientoProspecto
        nombre = (data.get("nombre") or "").strip()
        if not nombre or len(nombre) < 3:
            return jsonify({"ok": False, "error": "nombre requerido (min 3 chars)"}), 400
        matches = Prospecto.query.filter(Prospecto.razon_social.ilike(f"%{nombre}%")).all()
        if not matches:
            return jsonify({"ok": True, "deleted": 0, "eliminados": [], "mensaje": "Ningun prospecto encontrado"})
        eliminados = []
        for p in matches:
            pid = p.id
            eliminados.append({"id": pid, "razon_social": p.razon_social, "email": p.email})
            AsignacionProspecto.query.filter_by(prospecto_id=pid).delete()
            ActividadProspecto.query.filter_by(prospecto_id=pid).delete()
            ProspectoEmail.query.filter_by(prospecto_id=pid).delete()
            SeguimientoProspecto.query.filter_by(prospecto_id=pid).delete()
            db.session.delete(p)
        db.session.commit()
        return jsonify({"ok": True, "deleted": len(eliminados), "eliminados": eliminados})


    if action == 'delete_bulk_email':
        # Elimina prospectos por lista de emails (hasta 300 por llamada)
        from app.models.prospecto import ActividadProspecto, AsignacionProspecto, ProspectoEmail, SeguimientoProspecto
        emails_input = [e.strip().lower() for e in data.get('emails', []) if e and e.strip()]
        if not emails_input:
            return jsonify({'ok': True, 'eliminados': 0})
        ids_raw = Prospecto.query.filter(
            db.func.lower(Prospecto.email).in_(emails_input)
        ).with_entities(Prospecto.id).all()
        id_list = [r[0] for r in ids_raw]
        if not id_list:
            return jsonify({'ok': True, 'eliminados': 0, 'encontrados': 0})
        SeguimientoProspecto.query.filter(SeguimientoProspecto.prospecto_id.in_(id_list)).delete(synchronize_session=False)
        ActividadProspecto.query.filter(ActividadProspecto.prospecto_id.in_(id_list)).delete(synchronize_session=False)
        AsignacionProspecto.query.filter(AsignacionProspecto.prospecto_id.in_(id_list)).delete(synchronize_session=False)
        ProspectoEmail.query.filter(ProspectoEmail.prospecto_id.in_(id_list)).delete(synchronize_session=False)
        Prospecto.query.filter(Prospecto.id.in_(id_list)).delete(synchronize_session=False)
        db.session.commit()
        return jsonify({'ok': True, 'eliminados': len(id_list)})

    if action == 'purge_sector_publico':
        from app.models.prospecto import ActividadProspecto, AsignacionProspecto, ProspectoEmail, SeguimientoProspecto
        from sqlalchemy import or_, func as _func

        PATRONES_RS = [
            '%ministerio%', '%municipalidad%', '%gobierno regional%', '%gobierno local%',
            '%gobierno distrit%', '%gobierno provinc%',
            '%essalud%', '%sunat%', '%sunarp%', '%sunass%', '%susalud%',
            '%indecopi%', '%osinergmin%', '%osiptel%', '%ositran%', '%oefa%', '%osce%',
            '%poder judicial%', '%ministerio publico%', '%ministerio público%',
            '%fiscalia%', '%fiscalía%', '%defensoria%', '%defensoría%',
            '%banco de la nacion%', '%banco de la nación%', '%banco central de reserva%',
            '%contraloria%', '%contraloría%',
            '%congreso de la republica%', '%congreso de la república%',
            '%provias%', '%cofopri%', '%proinversion%', '%proinversión%',
            '%devida%', '%concytec%', '%sineace%',
            '%ugel%', '%dirección regional%', '%direccion regional%',
            '%gerencia regional%', '%gerencia sub regional%',
            '%sedapal%', '%emapa%', '%eps %',
            '%proyecto especial%', '%autoridad nacional%', '%autoridad para%',
            '%tribunal%constitucional%', '%jurado nacional%',
            '%cuerpo general de bomberos%', '%compañia de bomberos%',
            '%policia nacional%', '%policía nacional%',
            '%ejercito del peru%', '%ejército del perú%',
            '%marina de guerra%', '%fuerza aerea%', '%fuerza aérea%',
            '%inpe%', '%migraciones%', '%senamhi%',
            '%foncodes%', '%pronied%', '%agrorural%',
            '%conadis%', '%seguro integral de salud%',
            '%promperu%', '%promperú%', '%sierra y selva exportadora%',
            '%senasa%', '%sernanp%', '%inia%', '%ana %', '% ana%',
            '%servicio nacional%', '%servicio de agua%',
            '%electro%oriente%', '%electro%centro%', '%electro%sur%', '%electro%norte%',
            '%electro%ucayali%', '%electro%puno%',
            '%luz del sur%sociedad%', '%hidrandina%', '%enosa%', '%electroperu%',
            '%petroperu%', '%perupetro%',
            '%enapu%', '%corpac%', '%aeropuerto%peru%',
            '%instituto peruano%', '%instituto nacional%',
            '%agencia peruana%', '%agencia de promocion%',
            '%autoridad portuaria%', '%autoridad de transporte%',
            '%programa nacional%', '%programa de desarrollo%',
            '%unidad ejecutora%', '%sede administrativa%',
            '%red de salud%', '%red asistencial%',
            '%hospital nacional%', '%hospital regional%',
            '%hospital de apoyo%', '%instituto especializado%',
            '%centro de salud%', '% puesto de salud%',
            '%universidad nacional%',
            '%superintendencia%',
        ]

        # Condiciones por email .gob.pe
        cond_email = or_(
            Prospecto.email.ilike('%.gob.pe'),
            Prospecto.email_alt.ilike('%.gob.pe'),
            Prospecto.email_3.ilike('%.gob.pe'),
            Prospecto.email_4.ilike('%.gob.pe'),
        )

        # Condiciones por razón social
        cond_rs = or_(*[Prospecto.razon_social.ilike(p) for p in PATRONES_RS])

        condicion_total = or_(cond_email, cond_rs)

        # Obtener IDs
        ids_raw = Prospecto.query.filter(condicion_total).with_entities(Prospecto.id).all()
        id_list = [r[0] for r in ids_raw]

        if not id_list:
            return jsonify({'ok': True, 'eliminados': 0, 'msg': 'No se encontraron registros públicos'})

        # Eliminar en lotes de 1000 para evitar timeout
        CHUNK = 1000
        eliminados = 0
        for i in range(0, len(id_list), CHUNK):
            chunk = id_list[i:i+CHUNK]
            SeguimientoProspecto.query.filter(SeguimientoProspecto.prospecto_id.in_(chunk)).delete(synchronize_session=False)
            ActividadProspecto.query.filter(ActividadProspecto.prospecto_id.in_(chunk)).delete(synchronize_session=False)
            AsignacionProspecto.query.filter(AsignacionProspecto.prospecto_id.in_(chunk)).delete(synchronize_session=False)
            ProspectoEmail.query.filter(ProspectoEmail.prospecto_id.in_(chunk)).delete(synchronize_session=False)
            Prospecto.query.filter(Prospecto.id.in_(chunk)).delete(synchronize_session=False)
            db.session.commit()
            eliminados += len(chunk)

        total_restante = Prospecto.query.count()
        return jsonify({'ok': True, 'eliminados': eliminados, 'total_restante': total_restante})

    registros = data.get('registros', [])
    if not registros:
        return jsonify({'ok': True, 'insertados': 0})

    objs = [Prospecto(**r) for r in registros]
    db.session.bulk_save_objects(objs)
    db.session.commit()
    return jsonify({'ok': True, 'insertados': len(objs)})


# ── API interna — validar y limpiar teléfonos de prospectos ───────
@crm_bp.route('/api/limpiar-telefonos', methods=['POST'])
@csrf.exempt
def api_limpiar_telefonos():
    """Valida los teléfonos de todos los prospectos.
    Conserva sólo celulares peruanos válidos (9 dígitos, comienzan con 9).
    Elimina fijos, internacionales y formatos inválidos.
    Protegido por CRM_API_KEY.
    """
    import re as _re

    api_key = request.headers.get('X-API-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.prospecto import Prospecto

    def _normalizar(raw):
        """Retorna 9 dígitos si es celular peruano válido, sino None."""
        if not raw:
            return None
        digits = _re.sub(r'\D', '', str(raw).strip())
        # Quitar código de país Perú si está presente
        if len(digits) == 12 and digits.startswith('519'):
            digits = digits[3:]
        elif len(digits) == 11 and digits.startswith('51'):
            digits = digits[2:]
        # Celular peruano: 9 dígitos comenzando con 9
        if len(digits) == 9 and digits.startswith('9'):
            return digits
        return None

    PHONE_FIELDS = ['telefono', 'telefono_alt', 'telefono_3', 'telefono_4', 'contacto_wa']
    stats = {f: {'revisados': 0, 'validos': 0, 'eliminados': 0} for f in PHONE_FIELDS}
    modificados = 0
    ejemplos_eliminados = []

    try:
        prospectos = Prospecto.query.all()
        total = len(prospectos)

        for p in prospectos:
            cambio = False
            for campo in PHONE_FIELDS:
                val = getattr(p, campo, None)
                if val:
                    stats[campo]['revisados'] += 1
                    cleaned = _normalizar(val)
                    if cleaned:
                        stats[campo]['validos'] += 1
                        if str(val).strip() != cleaned:
                            setattr(p, campo, cleaned)
                            cambio = True
                    else:
                        stats[campo]['eliminados'] += 1
                        if len(ejemplos_eliminados) < 20:
                            ejemplos_eliminados.append({
                                'id': p.id,
                                'campo': campo,
                                'valor': str(val).strip(),
                                'razon_social': p.razon_social or '',
                            })
                        setattr(p, campo, None)
                        cambio = True
            if cambio:
                modificados += 1

        db.session.commit()
        log.info(f'[CRM] limpiar-telefonos: {modificados} prospectos modificados de {total}')

        total_eliminados = sum(s['eliminados'] for s in stats.values())
        total_validos    = sum(s['validos']    for s in stats.values())
        total_revisados  = sum(s['revisados']  for s in stats.values())

        return jsonify({
            'ok': True,
            'total_prospectos': total,
            'prospectos_modificados': modificados,
            'telefonos_revisados': total_revisados,
            'telefonos_validos': total_validos,
            'telefonos_eliminados': total_eliminados,
            'detalle_por_campo': stats,
            'ejemplos_eliminados': ejemplos_eliminados,
        })

    except Exception as e:
        db.session.rollback()
        log.error(f'[CRM] limpiar-telefonos error: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── Expiración proactiva de cotizaciones vencidas ────────────────
@crm_bp.route('/api/bot/expirar-cotizaciones', methods=['POST'])
@csrf.exempt
def api_expirar_cotizaciones():
    """Llamado por scheduler/cron cada minuto. Envía aviso de vencimiento a sesiones expiradas."""
    api_key = request.headers.get('X-Api-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    try:
        from datetime import timedelta
        from app.models.wa_bot_session import WaBotSession
        from app.services.wa_bot import _flujo_cotiz_expirada, COTIZ_VALIDEZ_MIN
        from app.utils.formatters import now_peru
        cutoff = now_peru() - timedelta(minutes=COTIZ_VALIDEZ_MIN)
        expiradas = WaBotSession.query.filter_by(estado='viendo_cotizacion').filter(
            WaBotSession.updated_at < cutoff
        ).all()
        enviados = 0
        for s in expiradas:
            _flujo_cotiz_expirada(s.numero)
            s.estado = 'inicio'
            enviados += 1
        db.session.commit()
        log.info(f'[CRM Bot] {enviados} cotizaciones expiradas notificadas')
        return jsonify({'ok': True, 'expiradas': enviados})
    except Exception as e:
        log.error(f'[CRM Bot] Error expirando cotizaciones: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API — Expirar sesiones inactivas (cron cada minuto) ──────────
@crm_bp.route('/api/bot/expirar-sesiones', methods=['POST'])
@csrf.exempt
def api_expirar_sesiones():
    """Llamado por cron cada minuto. Envía aviso de inactividad y resetea sesiones."""
    api_key = request.headers.get('X-Api-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    try:
        from datetime import timedelta
        from app.models.wa_bot_session import WaBotSession
        from app.services.wa_bot import _flujo_sesion_expirada, _reset_sesion, SESSION_INACTIVIDAD_MIN
        from app.utils.formatters import now_peru

        # Ventana: entre 15 y 30 min de inactividad → notificar exactamente una vez
        ahora    = now_peru()
        cutoff_max = ahora - timedelta(minutes=SESSION_INACTIVIDAD_MIN)
        cutoff_min = ahora - timedelta(minutes=SESSION_INACTIVIDAD_MIN * 2)

        expiradas = WaBotSession.query.filter(
            WaBotSession.bot_pausado == False,
            WaBotSession.updated_at <= cutoff_max,
            WaBotSession.updated_at >= cutoff_min,
        ).all()

        enviados = 0
        for s in expiradas:
            try:
                _flujo_sesion_expirada(s.numero)
                _reset_sesion(s)
                enviados += 1
            except Exception as ex:
                log.warning(f'[CRM Bot] Error expirando sesión {s.numero}: {ex}')

        if enviados:
            db.session.commit()
        log.info(f'[CRM Bot] {enviados} sesiones expiradas por inactividad')
        return jsonify({'ok': True, 'expiradas': enviados})
    except Exception as e:
        log.error(f'[CRM Bot] Error expirando sesiones: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API — Toggle bot pausado por número ──────────────────────────
@crm_bp.route('/api/bot-toggle/<numero>', methods=['POST'])
@login_required
def api_bot_toggle(numero):
    """Pausa o reactiva el bot para un número de WhatsApp."""
    from app.models.wa_bot_session import WaBotSession
    try:
        bot_session = WaBotSession.query.filter_by(numero=numero).first()
        if not bot_session:
            # Crear sesión vacía si no existe para poder controlar el bot
            bot_session = WaBotSession(numero=numero, estado='inicio')
            db.session.add(bot_session)

        bot_session.bot_pausado = not bot_session.bot_pausado
        # Sincronizar estado_atencion con el toggle manual
        try:
            if bot_session.bot_pausado:
                bot_session.estado_atencion = 'esperando'
            else:
                bot_session.estado_atencion = 'bot'
        except Exception:
            pass
        db.session.commit()
        estado = 'pausado' if bot_session.bot_pausado else 'activo'
        log.info(f'[CRM] Bot {estado} para {numero} por {current_user.username}')
        return jsonify({'ok': True, 'bot_pausado': bot_session.bot_pausado, 'estado_atencion': bot_session.estado_atencion})
    except Exception as e:
        log.error(f'[CRM] Error toggling bot para {numero}: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API — Reset sesión bot por número ────────────────────────────
@crm_bp.route('/api/reset-sesion/<path:numero>', methods=['POST'])
@login_required
def api_reset_sesion(numero):
    """Resetea la sesión del bot para que el próximo mensaje muestre la bienvenida."""
    from app.models.wa_bot_session import WaBotSession
    from app.services.wa_bot import _reset_sesion
    s = WaBotSession.query.filter_by(numero=numero).first()
    if s:
        _reset_sesion(s)
        db.session.commit()
        log.info(f'[CRM] Sesión bot reseteada para {numero} por {current_user.username}')
    return jsonify({'ok': True})


# ── API — Marcar conversación como resuelta ──────────────────────
@crm_bp.route('/api/resolver/<path:numero>', methods=['POST'])
@login_required
@require_role('Master')
def api_resolver(numero):
    """Marca la conversación como resuelta y reactiva el bot."""
    from app.models.wa_bot_session import WaBotSession
    try:
        ses = WaBotSession.query.filter_by(numero=numero).with_for_update().first()
        if ses and ses.assigned_to not in (None, current_user.id):
            db.session.rollback()
            return jsonify(ok=False, error='Otro asesor está atendiendo este chat.'), 409
        if ses:
            ses.estado_atencion = 'resuelto'
            ses.bot_pausado     = False
            ses.assigned_to     = None
        db.session.commit()
        log.info(f'[CRM] Conversación {numero} marcada como resuelta por {current_user.username}')
        return jsonify({'ok': True, 'estado_atencion': 'resuelto'})
    except Exception as e:
        log.error(f'[CRM] Error resolviendo {numero}: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── API — Guardar nota interna ───────────────────────────────────
@crm_bp.route('/api/nota', methods=['POST'])
@login_required
@require_role('Master')
def api_nota():
    """Guarda una nota interna sobre la conversación (no se envía al cliente)."""
    data   = request.get_json() or {}
    numero = data.get('numero', '').strip()
    texto  = data.get('texto', data.get('nota', '')).strip()
    if not numero or not texto:
        return jsonify({'ok': False, 'error': 'Faltan datos'}), 400

    # Guardar como mensaje interno
    nota = WaMessage(
        numero    = numero,
        nombre    = current_user.username,
        mensaje   = texto,
        direccion = 'interna',
        leido     = True,
        tipo      = 'nota_interna',
        origen    = 'asesor',
    )
    db.session.add(nota)

    # Registrar en timeline de prospecto si existe
    try:
        import re as _re
        from app.models.prospecto import Prospecto, ActividadProspecto
        from sqlalchemy import or_ as _or
        digits = _re.sub(r'\D', '', numero)
        if digits.startswith('51') and len(digits) == 11:
            digits = digits[2:]
        if digits:
            p = Prospecto.query.filter(
                _or(
                    Prospecto.telefono     == digits,
                    Prospecto.telefono_alt == digits,
                    Prospecto.telefono_3   == digits,
                    Prospecto.telefono_4   == digits,
                    Prospecto.contacto_wa  == digits,
                )
            ).first()
            if p:
                act = ActividadProspecto(
                    prospecto_id=p.id,
                    user_id=current_user.id,
                    tipo='nota',
                    canal='whatsapp',
                    descripcion=f'Nota interna CRM: {texto[:200]}',
                    resultado='Nota guardada',
                )
                db.session.add(act)
    except Exception as _e:
        log.warning(f'[CRM] No se pudo vincular nota a prospecto: {_e}')

    db.session.commit()
    log.info(f'[CRM] Nota interna guardada en {numero} por {current_user.username}')
    return jsonify({'ok': True, 'nota': nota.to_dict()})


# ── API — Guardar contacto (nombre/empresa manual) ──────────────
@crm_bp.route('/api/guardar-contacto', methods=['POST'])
@login_required
@require_role('Master')
def api_guardar_contacto():
    """Guarda nombre y empresa asignados manualmente a un número."""
    from app.models.wa_bot_session import WaBotSession
    data    = request.get_json() or {}
    numero  = data.get('numero', '').strip()
    nombre  = data.get('nombre', '').strip()
    empresa = data.get('empresa', '').strip()
    if not numero:
        return jsonify({'ok': False, 'error': 'numero requerido'}), 400
    # Normalizar a E.164
    _dig = ''.join(c for c in numero if c.isdigit())
    if not _dig.startswith('51'): _dig = f'51{_dig}'
    numero = f'+{_dig}'
    try:
        ses = WaBotSession.query.filter_by(numero=numero).first()
        if not ses:
            ses = WaBotSession(numero=numero, estado='inicio')
            db.session.add(ses)
        ses.nombre_guardado  = nombre
        if 'empresa' in data:
            ses.empresa_guardada = empresa
        # Propagar a mensajes del historial si los existentes tienen nombre vacío
        if nombre:
            WaMessage.query.filter(
                WaMessage.numero == numero,
                (WaMessage.nombre == None) | (WaMessage.nombre == '')
            ).update({'nombre': nombre, 'empresa': empresa})
        db.session.commit()
        log.info(f'[CRM] Contacto guardado {numero} → {nombre} / {empresa} por {current_user.username}')
        return jsonify({'ok': True, 'nombre': nombre, 'empresa': empresa})
    except Exception as e:
        log.error(f'[CRM] Error guardando contacto {numero}: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── Limpieza historial WA anterior a julio 2026 ───────────────────
@crm_bp.route('/api/limpiar-wa-historial', methods=['POST'])
@login_required
@require_role('Master')
def api_limpiar_wa_historial():
    from datetime import date
    from app.models.wa_bot_session import WaBotSession
    cutoff = datetime(2026, 7, 1)
    msgs_del = WaMessage.query.filter(WaMessage.created_at < cutoff).delete()
    # Eliminar sesiones cuyos números no tengan mensajes después del cutoff
    numeros_activos = {r[0] for r in db.session.query(WaMessage.numero).distinct().all()}
    sesiones_del = WaBotSession.query.filter(
        ~WaBotSession.numero.in_(numeros_activos)
    ).delete(synchronize_session='fetch')
    db.session.commit()
    log.info(f'[CRM] Limpieza WA: {msgs_del} mensajes, {sesiones_del} sesiones eliminadas')
    return jsonify({'ok': True, 'mensajes_eliminados': msgs_del, 'sesiones_eliminadas': sesiones_del})


# ── API — Campaña de reactivación WA (clientes del chatbot) ──────

@crm_bp.route('/api/wa-campana-clientes')
@csrf.exempt
def api_wa_campana_clientes():
    """
    Retorna sesiones WaBotSession elegibles para la campaña de reactivación WA.

    Elegibilidad:
      - opt_out_wa   IS NULL OR FALSE       (no pidió baja)
      - campana_pausada IS NULL OR FALSE    (no está en pausa manual)
      - bot_pausado  = FALSE                (sin conversación humana activa)
      - estado_atencion != 'en_atencion'    (sin asesor atendiendo ahora)
      - campana_secuencia < 4              (secuencia no agotada)
      - Timing por secuencia:
          seq=0 → elegible siempre (primer contacto)
          seq=1 → campana_ultimo_envio >= 15 días
          seq=2 → campana_ultimo_envio >= 30 días (45d totales)
          seq=3 → campana_ultimo_envio >= 45 días (90d totales)
      - Sin mensaje ENTRANTE desde campana_ultimo_envio (ya respondieron → parar)

    Auth: X-API-Key header.
    """
    from app.models.wa_bot_session import WaBotSession

    api_key = request.headers.get('X-API-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    ahora = now_peru()

    # Días de espera mínima entre mensajes por posición en secuencia
    DIAS_ESPERA = {1: 15, 2: 30, 3: 45}

    sesiones = WaBotSession.query.filter(
        (WaBotSession.opt_out_wa.is_(None)   | (WaBotSession.opt_out_wa == False)),
        (WaBotSession.campana_pausada.is_(None) | (WaBotSession.campana_pausada == False)),
        WaBotSession.bot_pausado == False,
        WaBotSession.estado_atencion != 'en_atencion',
        (WaBotSession.campana_secuencia.is_(None) | (WaBotSession.campana_secuencia < 4)),
    ).all()

    # Números con mensaje entrante DESPUÉS de campana_ultimo_envio
    # (significa que el contacto respondió → no enviar más en esta secuencia)
    respondieron = set()
    for s in sesiones:
        if s.campana_ultimo_envio:
            tiene_respuesta = WaMessage.query.filter(
                WaMessage.numero == s.numero,
                WaMessage.direccion == 'entrante',
                WaMessage.created_at > s.campana_ultimo_envio,
            ).first()
            if tiene_respuesta:
                respondieron.add(s.numero)

    resultado = []
    for s in sesiones:
        if s.numero in respondieron:
            continue

        seq = s.campana_secuencia or 0
        ultimo = s.campana_ultimo_envio

        # Verificar timing
        if seq > 0:
            dias_min = DIAS_ESPERA.get(seq)
            if dias_min is None:
                continue  # seq >= 4, agotada
            if not ultimo:
                continue  # no debería pasar, pero seguro
            dias_transcurridos = (ahora - ultimo).days
            if dias_transcurridos < dias_min:
                continue

        nombre  = (s.nombre_guardado or s.nombre or '').strip() or 'Estimado/a'
        empresa = (s.empresa_guardada or '').strip()

        resultado.append({
            'id':                   s.id,
            'numero':               s.numero,
            'nombre':               nombre,
            'empresa':              empresa,
            'campana_secuencia':    seq,
            'campana_ultimo_envio': s.campana_ultimo_envio.isoformat() if s.campana_ultimo_envio else None,
        })

    return jsonify({'ok': True, 'total': len(resultado), 'contactos': resultado})


@crm_bp.route('/api/wa-campana-clientes/registrar', methods=['POST'])
@csrf.exempt
def api_wa_campana_clientes_registrar():
    """
    Registra un envío exitoso de campaña de reactivación WA.
    Actualiza campana_secuencia y campana_ultimo_envio en WaBotSession.
    Guarda el mensaje como WaMessage saliente (origen='campaña').

    Body JSON:
      numero   : str  — número E.164 (+51XXXXXXXXX) o 9 dígitos
      nombre   : str
      empresa  : str
      mensaje  : str  — texto del template enviado
      secuencia: int  — número de secuencia ENVIADO (1-4)
    """
    from app.models.wa_bot_session import WaBotSession

    api_key = request.headers.get('X-API-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data     = request.get_json(silent=True) or {}
    numero   = (data.get('numero') or '').strip()
    nombre   = (data.get('nombre') or '').strip()
    empresa  = (data.get('empresa') or '').strip()
    mensaje  = (data.get('mensaje') or '').strip()
    secuencia = int(data.get('secuencia', 1))

    if not numero or not mensaje:
        return jsonify({'ok': False, 'error': 'Faltan datos'}), 400

    # Normalizar a E.164
    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    numero_e164 = f'+{digits}'

    # Actualizar sesión
    sesion = WaBotSession.query.filter_by(numero=numero_e164).first()
    if sesion:
        sesion.campana_secuencia    = secuencia
        sesion.campana_ultimo_envio = now_peru()
        # Reiniciar estado a 'inicio' para que el timeout de 20 min no
        # dispare al responder el mensaje de campaña (conversación anterior ya es obsoleta)
        sesion.estado = 'inicio'

    # Guardar mensaje saliente
    db.session.add(WaMessage(
        numero    = numero_e164,
        nombre    = nombre,
        empresa   = empresa,
        mensaje   = mensaje,
        direccion = 'saliente',
        leido     = True,
        tipo      = 'mensaje',
        origen    = 'campaña',
    ))

    db.session.commit()
    log.info(f'[CRM-WA-CAMP] Registrado envío seq={secuencia} → {numero_e164} ({nombre})')
    return jsonify({'ok': True})


@crm_bp.route('/api/wa-campana-clientes/opt-out', methods=['POST'])
@csrf.exempt
def api_wa_campana_clientes_opt_out():
    """
    Marca un número como opt-out de la campaña de reactivación WA.
    Puede llamarse desde el script de campaña cuando el contacto responde
    con una palabra clave de baja (STOP, No me interesa, etc.).

    Body JSON: { "numero": str }
    """
    from app.models.wa_bot_session import WaBotSession

    api_key = request.headers.get('X-API-Key', '')
    if api_key != CRM_API_KEY:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data   = request.get_json(silent=True) or {}
    numero = (data.get('numero') or '').strip()
    if not numero:
        return jsonify({'ok': False, 'error': 'Falta numero'}), 400

    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    numero_e164 = f'+{digits}'

    sesion = WaBotSession.query.filter_by(numero=numero_e164).first()
    if not sesion:
        return jsonify({'ok': False, 'error': 'Sesión no encontrada'}), 404

    sesion.opt_out_wa = True
    db.session.commit()
    log.info(f'[CRM-WA-CAMP] Opt-out registrado → {numero_e164}')
    return jsonify({'ok': True})


@crm_bp.route('/api/wa-bloquear', methods=['POST'])
@csrf.exempt
@login_required
def api_wa_bloquear():
    """Toggle opt_out_wa para un número desde el CRM. Bloquea/desbloquea campañas."""
    from app.models.wa_bot_session import WaBotSession

    data   = request.get_json(silent=True) or {}
    numero = (data.get('numero') or '').strip()
    if not numero:
        return jsonify({'ok': False, 'error': 'Falta numero'}), 400

    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    numero_e164 = f'+{digits}'

    sesion = WaBotSession.query.filter_by(numero=numero_e164).first()
    if not sesion:
        return jsonify({'ok': False, 'error': 'Sesión no encontrada'}), 404

    nuevo_estado      = not bool(sesion.opt_out_wa)
    sesion.opt_out_wa = nuevo_estado
    # Propagar a WaProspectoBase (fuente autoritativa para el scheduler automático)
    _num9 = normalize_phone_9d(numero_e164) or numero_e164[-9:]
    try:
        from app.models.wa_prospecto_base import WaProspectoBase
        _base = WaProspectoBase.query.filter_by(numero=_num9).first()
        if _base:
            _base.opt_out_wa = nuevo_estado
            _base.opt_out_at = now_peru() if nuevo_estado else _base.opt_out_at
            _base.actualizado_en = now_peru()
    except Exception as _pe:
        log.warning('[CRM] No se pudo propagar opt_out_wa a WaProspectoBase: %s', _pe)
    db.session.commit()
    accion = 'bloqueado' if nuevo_estado else 'desbloqueado'
    log.info('[CRM] Número %s → %s por %s', accion, 'REDACTED', current_user.username)
    return jsonify({'ok': True, 'opt_out_wa': nuevo_estado})


# ── Panel de monitoreo — Campaña WA ──────────────────────────────

@crm_bp.route('/campana-wa')
@login_required
def campana_wa_panel():
    if current_user.role != 'Master':
        abort(403)
    return render_template('crm/campana_wa.html')


@crm_bp.route('/api/wa-campana-stats')
@csrf.exempt
@login_required
def api_wa_campana_stats():
    """Retorna estadísticas de la campaña de reactivación WA para el panel."""
    import traceback
    from app.models.wa_bot_session import WaBotSession
    from sqlalchemy import or_
    try:
        ahora     = now_peru()
        hoy_start = ahora.replace(hour=0, minute=0, second=0, microsecond=0)

        # Totales por secuencia (excluye opt-outs)
        por_seq = {}
        for seq in range(5):
            n = WaBotSession.query.filter(
                WaBotSession.campana_secuencia == seq,
                or_(WaBotSession.opt_out_wa.is_(None), WaBotSession.opt_out_wa == False),
            ).count()
            por_seq[str(seq)] = n

        total_opt_out  = WaBotSession.query.filter(WaBotSession.opt_out_wa == True).count()
        total_pausados = WaBotSession.query.filter(WaBotSession.campana_pausada == True).count()

        # Envíos de campaña del día (últimos 200)
        enviados_hoy = WaMessage.query.filter(
            WaMessage.origen == 'campaña',
            WaMessage.created_at >= hoy_start,
        ).order_by(WaMessage.created_at.desc()).limit(200).all()

        enviados_hoy_list = [
            {
                'numero':  m.numero,
                'nombre':  m.nombre or '',
                'empresa': m.empresa or '',
                'mensaje': m.mensaje[:100] if m.mensaje else '',
                'hora':    m.created_at.strftime('%H:%M') if m.created_at else '',
            }
            for m in enviados_hoy
        ]

        # Sesiones en pausa manual
        pausadas = WaBotSession.query.filter(
            WaBotSession.campana_pausada == True,
        ).order_by(WaBotSession.updated_at.desc()).limit(100).all()

        pausadas_list = [
            {
                'id':      s.id,
                'numero':  s.numero,
                'nombre':  (s.nombre_guardado or s.nombre or '').strip() or '—',
                'empresa': (s.empresa_guardada or '').strip() or '—',
                'seq':     s.campana_secuencia or 0,
            }
            for s in pausadas
        ]

        return jsonify({
            'ok':             True,
            'por_secuencia':  por_seq,
            'total_opt_out':  total_opt_out,
            'total_pausados': total_pausados,
            'enviados_hoy':   enviados_hoy_list,
            'pausadas':       pausadas_list,
        })
    except Exception as e:
        tb = traceback.format_exc()
        log.error(f'[CRM-WA-STATS] Error: {tb}')
        return jsonify({'ok': False, 'error': str(e), 'traceback': tb}), 500


@crm_bp.route('/api/wa-campana-pausar', methods=['POST'])
@csrf.exempt
@login_required
def api_wa_campana_pausar():
    """
    Pausa o reanuda la campaña WA para un número específico.
    Body JSON: { "numero": str, "pausar": bool }
    """
    if current_user.role != 'Master':
        return jsonify({'ok': False, 'error': 'Forbidden'}), 403

    from app.models.wa_bot_session import WaBotSession

    data   = request.get_json(silent=True) or {}
    numero = (data.get('numero') or '').strip()
    pausar = bool(data.get('pausar', True))

    if not numero:
        return jsonify({'ok': False, 'error': 'Falta numero'}), 400

    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    numero_e164 = f'+{digits}'

    sesion = WaBotSession.query.filter_by(numero=numero_e164).first()
    if not sesion:
        return jsonify({'ok': False, 'error': 'Sesión no encontrada'}), 404

    sesion.campana_pausada = pausar
    db.session.commit()
    accion = 'pausada' if pausar else 'reanudada'
    log.info(f'[CRM-WA-CAMP] Campaña {accion} para {numero_e164} por {current_user.username}')
    return jsonify({'ok': True, 'pausada': pausar})


# ── Lanzar campaña WA desde el CRM ──────────────────────────────────────────

CAMPANA_TEMPLATE_NAME  = 'qoricash_clientes_reactivacion'
CAMPANA_TEMPLATE_LANG  = 'es'
CAMPANA_BANNER_URL     = 'https://app.qoricash.pe/static/images/campana_banner.png'
CAMPANA_PAUSA_SEG      = 4   # segundos entre mensajes

def _normalizar_telefono(num):
    """Retorna últimos 9 dígitos del número para comparación normalizada."""
    return ''.join(filter(str.isdigit, str(num or '')))[-9:]


def _build_numeros_clientes():
    """
    Construye un set exhaustivo con los últimos 9 dígitos de todos los teléfonos
    de clientes registrados. Revisa el campo phone (puede contener múltiples
    números separados por ';'). Retorna (set_numeros, total_encontrados).
    """
    from app.models.client import Client
    numeros = set()
    total_raw = 0
    for c in Client.query.with_entities(Client.phone).all():
        if not c.phone:
            continue
        for parte in c.phone.split(';'):
            parte = parte.strip()
            if not parte:
                continue
            total_raw += 1
            n = _normalizar_telefono(parte)
            if len(n) >= 7:          # al menos 7 dígitos para ser válido
                numeros.add(n)
    return numeros, total_raw


def _ejecutar_campana_wa(job_id, compra, venta, dry_run, limite):
    """Función que corre en background thread. Envía mensajes de campaña WA."""
    from app.models.wa_bot_session import WaBotSession
    from sqlalchemy import or_

    job = _campana_jobs[job_id]

    def _log(msg):
        job['log'].append(msg)
        log.info(f'[CAMP-WA {job_id}] {msg}')

    def _cancelado():
        return job.get('cancelado', False)

    try:
        ahora = now_peru()
        DIAS_ESPERA = {1: 15, 2: 30, 3: 45}

        # ── Construir lista exhaustiva de teléfonos de clientes registrados ──
        numeros_clientes, raw_count = _build_numeros_clientes()
        _log(f'Clientes registrados: {raw_count} teléfonos → {len(numeros_clientes)} normalizados')

        sesiones = WaBotSession.query.filter(
            or_(WaBotSession.opt_out_wa.is_(None),      WaBotSession.opt_out_wa == False),
            or_(WaBotSession.campana_pausada.is_(None), WaBotSession.campana_pausada == False),
            or_(WaBotSession.bot_pausado.is_(None),     WaBotSession.bot_pausado == False),
            WaBotSession.estado_atencion != 'en_atencion',
            or_(WaBotSession.campana_secuencia.is_(None), WaBotSession.campana_secuencia < 4),
        ).all()

        # Excluir quienes respondieron tras último envío
        respondieron = set()
        for s in sesiones:
            if s.campana_ultimo_envio:
                resp = WaMessage.query.filter(
                    WaMessage.numero == s.numero,
                    WaMessage.direccion == 'entrante',
                    WaMessage.created_at > s.campana_ultimo_envio,
                ).first()
                if resp:
                    respondieron.add(s.numero)

        elegibles = []
        excluidos_cliente = 0
        for s in sesiones:
            if s.numero in respondieron:
                continue
            # ── Validar contra clientes registrados (pre y por número dudoso) ──
            norm = _normalizar_telefono(s.numero)
            if len(norm) < 7:
                # Número no determinable — marcar para revisión, excluir
                _log(f'  DUDOSO (número corto): {s.numero} — excluido por precaución')
                excluidos_cliente += 1
                continue
            if norm in numeros_clientes:
                excluidos_cliente += 1
                continue
            seq = s.campana_secuencia or 0
            if seq > 0:
                dias_min = DIAS_ESPERA.get(seq)
                if dias_min is None:
                    continue
                if not s.campana_ultimo_envio:
                    continue
                if (ahora - s.campana_ultimo_envio).days < dias_min:
                    continue
            nombre  = (s.nombre_guardado or s.nombre or '').strip() or 'Estimado/a'
            empresa = (s.empresa_guardada or '').strip()
            elegibles.append({'sesion': s, 'nombre': nombre, 'empresa': empresa, 'seq': seq})

        _log(f'Excluidos clientes registrados: {excluidos_cliente}')
        job['excluidos_clientes'] = excluidos_cliente

        elegibles = elegibles[:limite]
        job['total'] = len(elegibles)
        _log(f'Elegibles finales: {len(elegibles)} | dry_run={dry_run} | compra={compra} venta={venta}')

        if not elegibles:
            job['estado'] = 'completado'
            return

        wa_token  = os.environ.get('WA_ACCESS_TOKEN', '')
        wa_phone  = os.environ.get('WA_PHONE_NUMBER_ID', '')
        wa_url    = get_messages_url(wa_phone)
        headers   = {'Authorization': f'Bearer {wa_token}', 'Content-Type': 'application/json'}

        for idx, item in enumerate(elegibles, 1):
            # ── Verificar STOP antes de cada mensaje ──────────────────────────
            if _cancelado():
                _log(f'⛔ DETENIDA por el operador en mensaje {idx}/{len(elegibles)}. '
                     f'Ya enviados: {job["enviados"]}. '
                     f'Los mensajes entregados a Meta no pueden retirarse.')
                job['estado'] = 'detenida'
                return

            s         = item['sesion']
            nombre    = item['nombre']
            empresa   = item['empresa']
            seq       = item['seq']
            seq_nuevo = seq + 1
            numero_dest = s.numero.lstrip('+')

            # ── Revalidar contra clientes justo antes de enviar ──────────────
            if _normalizar_telefono(s.numero) in numeros_clientes:
                _log(f'  [SKIP] {s.numero} — identificado como cliente registrado en validación final')
                job['progreso'] = idx
                continue

            _log(f'[{idx}/{len(elegibles)}] {s.numero} ({nombre}) seq {seq}→{seq_nuevo}')

            if dry_run:
                job['enviados'] += 1
                job['progreso'] = idx
                continue

            payload = {
                'messaging_product': 'whatsapp',
                'to': numero_dest,
                'type': 'template',
                'template': {
                    'name': CAMPANA_TEMPLATE_NAME,
                    'language': {'code': CAMPANA_TEMPLATE_LANG},
                    'components': [
                        {
                            'type': 'header',
                            'parameters': [{'type': 'image', 'image': {'link': CAMPANA_BANNER_URL}}],
                        },
                        {
                            'type': 'body',
                            'parameters': [
                                {'type': 'text', 'text': nombre},
                                {'type': 'text', 'text': compra},
                                {'type': 'text', 'text': venta},
                            ],
                        },
                    ],
                },
            }

            try:
                r = http_req.post(wa_url, json=payload, headers=headers, timeout=15)
                resp = r.json()
                if r.ok and resp.get('messages'):
                    s.campana_secuencia    = seq_nuevo
                    s.campana_ultimo_envio = now_peru()
                    texto = (f'[Campaña WA Seq {seq_nuevo}] '
                             f'Plantilla {CAMPANA_TEMPLATE_NAME}: compra={compra} venta={venta}')
                    msg = WaMessage(
                        numero=s.numero, nombre=nombre, empresa=empresa,
                        mensaje=texto, direccion='saliente', origen='campaña',
                    )
                    db.session.add(msg)
                    db.session.commit()
                    job['enviados'] += 1
                    _log(f'  OK wa_id={resp["messages"][0].get("id","")}')
                else:
                    err = resp.get('error', {}).get('message', str(resp))
                    job['errores'] += 1
                    _log(f'  ERROR Meta: {err}')
            except Exception as e:
                db.session.rollback()
                job['errores'] += 1
                _log(f'  EXCEPCIÓN: {e}')

            job['progreso'] = idx
            if idx < len(elegibles) and not _cancelado():
                time.sleep(CAMPANA_PAUSA_SEG)

        if not _cancelado():
            job['estado'] = 'completado'
            _log(f'Resumen final: enviados={job["enviados"]} errores={job["errores"]} excluidos_clientes={job["excluidos_clientes"]}')

    except Exception as e:
        import traceback
        job['estado'] = 'error'
        job['error']  = str(e)
        log.error(f'[CAMP-WA {job_id}] Error fatal: {traceback.format_exc()}')


@crm_bp.route('/api/wa-campana-lanzar', methods=['POST'])
@csrf.exempt
@login_required
def api_wa_campana_lanzar():
    """Lanza la campaña WA en background. Body: {compra, venta, dry_run, limite}."""
    if current_user.role != 'Master':
        return jsonify({'ok': False, 'error': 'Forbidden'}), 403

    data    = request.get_json(silent=True) or {}
    compra  = str(data.get('compra', '')).strip()
    venta   = str(data.get('venta', '')).strip()
    dry_run = bool(data.get('dry_run', False))
    limite  = int(data.get('limite', 300))

    if not compra or not venta:
        return jsonify({'ok': False, 'error': 'Faltan compra y/o venta'}), 400

    # Solo un job activo a la vez
    for j in _campana_jobs.values():
        if j.get('estado') == 'corriendo':
            return jsonify({'ok': False, 'error': 'Ya hay una campaña en curso'}), 409

    job_id = str(uuid.uuid4())[:8]
    _campana_jobs[job_id] = {
        'estado': 'corriendo', 'total': 0, 'enviados': 0, 'errores': 0,
        'progreso': 0, 'compra': compra, 'venta': venta,
        'dry_run': dry_run, 'log': [], 'cancelado': False,
        'excluidos_clientes': 0,
    }

    app_obj = current_app._get_current_object()

    def run():
        with app_obj.app_context():
            _ejecutar_campana_wa(job_id, compra, venta, dry_run, limite)

    threading.Thread(target=run, daemon=True).start()
    log.info(f'[CRM] Campaña WA lanzada job_id={job_id} por {current_user.username}')
    return jsonify({'ok': True, 'job_id': job_id})


@crm_bp.route('/api/wa-campana-job/<job_id>')
@csrf.exempt
@login_required
def api_wa_campana_job(job_id):
    """Retorna el estado de un job de campaña WA."""
    job = _campana_jobs.get(job_id)
    if not job:
        return jsonify({'ok': False, 'error': 'Job no encontrado'}), 404
    return jsonify({'ok': True, **{k: v for k, v in job.items() if k != 'sesion'}})


@crm_bp.route('/api/wa-campana-stop', methods=['POST'])
@csrf.exempt
@login_required
def api_wa_campana_stop():
    """Detiene el job de campaña WA activo. Body: {job_id}."""
    if current_user.role != 'Master':
        return jsonify({'ok': False, 'error': 'Forbidden'}), 403
    data   = request.get_json(silent=True) or {}
    job_id = data.get('job_id', '').strip()
    job    = _campana_jobs.get(job_id)
    if not job:
        return jsonify({'ok': False, 'error': 'Job no encontrado'}), 404
    if job.get('estado') != 'corriendo':
        return jsonify({'ok': False, 'error': f'El job ya está en estado: {job["estado"]}'}), 400
    job['cancelado'] = True
    job['estado']    = 'detenida'
    log.info(f'[CRM] Campaña WA job_id={job_id} DETENIDA por {current_user.username}')
    return jsonify({'ok': True, 'msg': 'Señal de stop enviada. El proceso se detendrá antes del próximo envío.'})


# ── Panel Prospectos ─────────────────────────────────────────────
@crm_bp.route('/prospectos')
@login_required
@require_role('Master')
def prospectos_panel():
    return render_template('crm/prospectos.html')


@crm_bp.route('/api/prospectos-panel')
@login_required
@require_role('Master')
def api_prospectos_panel():
    """Panel unificado: semáforo de contactos + pestañas por nivel de seguimiento."""
    import re as _re
    from sqlalchemy import or_ as _or2
    from app.models.wa_prospecto_base import WaProspectoBase
    from app.models.wa_campana_prospecto import WaCampanaProspecto

    tab    = request.args.get('tab',  'todos').strip()
    page   = max(int(request.args.get('page', 1)), 1)
    per_pg = 100
    q      = request.args.get('q', '').strip()

    # ── Todos los envíos exitosos, agrupados por número ───────────────────────
    _EXITO = ('enviado', 'entregado', 'leido')
    camps_all = db.session.query(WaCampanaProspecto).filter(
        WaCampanaProspecto.estado.in_(_EXITO)
    ).order_by(WaCampanaProspecto.numero, WaCampanaProspecto.fecha_envio).all()

    camps_map = {}   # num9 → [camp1, camp2, ...]  cronológico
    for c in camps_all:
        d = _re.sub(r'\D', '', c.numero)
        if d.startswith('51') and len(d) == 11:
            d = d[2:]
        num9 = d[-9:] if len(d) >= 9 else d
        camps_map.setdefault(num9, []).append(c)

    # ── Base de prospectos del Sheet ──────────────────────────────────────────
    bq = WaProspectoBase.query
    if q:
        bq = bq.filter(_or2(
            WaProspectoBase.empresa.ilike(f'%{q}%'),
            WaProspectoBase.nombre.ilike(f'%{q}%'),
            WaProspectoBase.numero.ilike(f'%{q}%'),
            WaProspectoBase.ruc.ilike(f'%{q}%'),
        ))
    # Mostrar todos — col N (fecha_email) ahora es opcional
    # Los prospectos se seleccionan diariamente por seleccionar_wa_diario.py
    all_base = bq.order_by(WaProspectoBase.fecha_wa.desc().nullslast(), WaProspectoBase.fecha_email.desc().nullslast()).all()

    # ── Conteos por tab ───────────────────────────────────────────────────────
    _c = {0: 0, 1: 0, 2: 0, 3: 0}
    for p in all_base:
        n = min(len(camps_map.get(p.numero, [])), 3)
        _c[n] += 1

    # ── Construir filas filtradas ─────────────────────────────────────────────
    _SEM = {0: 'none', 1: 'verde', 2: 'ambar', 3: 'rojo'}

    rows_all = []
    for p in all_base:
        plist = camps_map.get(p.numero, [])
        n     = len(plist)
        nbucket = min(n, 3)

        if tab == 'disponibles' and n != 0: continue
        if tab == 'c1'          and n != 1: continue
        if tab == 'c2'          and n != 2: continue
        if tab == 'c3'          and n < 3:  continue

        def _cinfo(c):
            return {
                'campana':   c.campana or '',
                'fecha':     c.fecha_envio.strftime('%d/%m/%Y') if c.fecha_envio else '',
                'estado':    c.estado or '',
                'respondio': c.respondio_en.strftime('%d/%m/%Y') if c.respondio_en else '',
            }

        contactos = [_cinfo(c) for c in plist[:3]]

        rows_all.append({
            'id':           p.id,
            'numero':       p.numero,
            'numero_e164':  f'+51{p.numero}',
            'nombre':       p.nombre   or '',
            'empresa':      p.empresa  or '',
            'rubro':        p.rubro    or '',
            'cargo':        p.cargo    or '',
            'email':        p.email    or '',
            'ruc':          p.ruc      or '',
            'resultado':    (p.resultado or '').upper(),
            'wa_validado':  p.wa_validado or 'sin_historial',
            'fecha_email':  p.fecha_email.strftime('%d/%m/%Y') if p.fecha_email else '',
            'num_contactos': n,
            'semaforo':     _SEM.get(nbucket, 'rojo'),
            'contactos':    contactos,
        })

    total = len(rows_all)
    paged = rows_all[(page - 1) * per_pg: page * per_pg]

    return jsonify({
        'ok':     True,
        'tabs':   {
            'todos':       len(all_base),
            'disponibles': _c[0],
            'c1':          _c[1],
            'c2':          _c[2],
            'c3':          _c[3],
        },
        'total':    total,
        'page':     page,
        'per_page': per_pg,
        'rows':     paged,
    })


# ── API — Resumen Operativo ──────────────────────────────────────
@crm_bp.route('/api/resumen-operativo')
@login_required
@require_role('Master')
def api_resumen_operativo():
    """Dashboard: métricas clave del panel WA para el empty state."""
    from sqlalchemy import func as _f
    from datetime import date as _date
    from app.models.wa_bot_session import WaBotSession
    from app.models.wa_campana_prospecto import WaCampanaProspecto
    from app.models.wa_tarea import WaTarea

    try:
        hoy       = _date.today()
        hoy_dt_s  = now_peru().replace(hour=0, minute=0, second=0, microsecond=0)

        # Chats sin respuesta de nuestra parte hoy
        # = números donde el último mensaje (excluyendo notas internas) es ENTRANTE
        sub = (
            db.session.query(
                WaMessage.numero,
                _f.max(WaMessage.id).label('last_id')
            )
            .filter(WaMessage.direccion != 'interna')
            .group_by(WaMessage.numero)
            .subquery()
        )
        sin_respuesta = (
            db.session.query(_f.count())
            .select_from(WaMessage)
            .join(sub, WaMessage.id == sub.c.last_id)
            .filter(WaMessage.direccion == 'entrante')
            .scalar() or 0
        )

        # No leídos (entrante, leido=False)
        no_leidos = WaMessage.query.filter(
            WaMessage.direccion == 'entrante',
            WaMessage.leido == False,
        ).with_entities(_f.count(WaMessage.id.distinct())).scalar() or 0

        # Seguimientos de hoy
        seguimientos_hoy = WaTarea.query.filter(
            WaTarea.fecha_prog == hoy,
            WaTarea.completado == False,
        ).count()

        # Tareas vencidas (fecha pasada, no completadas)
        from datetime import date as _d2
        vencidas = WaTarea.query.filter(
            WaTarea.fecha_prog < hoy,
            WaTarea.completado == False,
        ).count()

        # Última campaña WA
        ultima_camp = None
        ultima = db.session.query(WaCampanaProspecto.campana).order_by(
            WaCampanaProspecto.id.desc()
        ).limit(1).scalar()
        if ultima:
            stats = db.session.query(
                _f.count(WaCampanaProspecto.id),
                _f.sum(db.case((WaCampanaProspecto.estado == 'enviado',   1), else_=0)),
                _f.sum(db.case((WaCampanaProspecto.estado == 'entregado', 1), else_=0)),
                _f.sum(db.case((WaCampanaProspecto.estado == 'leido',     1), else_=0)),
                _f.sum(db.case((WaCampanaProspecto.respondio_en != None,  1), else_=0)),
            ).filter(WaCampanaProspecto.campana == ultima).first()
            total, enviados, entregados, leidos, respondieron = (stats or (0,0,0,0,0))
            ultima_camp = {
                'campana':     ultima,
                'total':       total or 0,
                'enviados':    (enviados or 0) + (entregados or 0) + (leidos or 0),
                'entregados':  (entregados or 0) + (leidos or 0),
                'leidos':      leidos or 0,
                'respondieron': respondieron or 0,
            }

        return jsonify({
            'ok':               True,
            'sin_respuesta':    sin_respuesta,
            'no_leidos':        no_leidos,
            'seguimientos_hoy': seguimientos_hoy,
            'vencidas':         vencidas,
            'ultima_campana':   ultima_camp,
        })
    except Exception as e:
        log.error(f'[CRM] api_resumen_operativo: {e}')
        return jsonify({'ok': False, 'sin_respuesta': 0, 'no_leidos': 0,
                        'seguimientos_hoy': 0, 'vencidas': 0, 'ultima_campana': None})


# ── API — Asignar asesor a conversación ──────────────────────────
@crm_bp.route('/api/asignar', methods=['POST'])
@login_required
@require_role('Master')
def api_asignar():
    """Asigna o desasigna un asesor a una conversación WA."""
    from app.models.wa_bot_session import WaBotSession
    from app.models.user import User
    data        = request.get_json(silent=True) or {}
    numero      = data.get('numero', '').strip()
    asesor_id   = data.get('asesor_id')   # int o None para desasignar

    if not numero:
        return jsonify({'ok': False, 'error': 'Falta numero'}), 400

    accion = data.get('accion')
    if accion is not None and accion not in ('tomar', 'devolver'):
        return jsonify(ok=False, error='Acción no válida'), 400
    session = WaBotSession.query.filter_by(numero=numero).with_for_update().first()
    if not session:
        return jsonify(ok=False, error='Sesión no encontrada'), 404
    if accion:
        if session.assigned_to is not None and session.assigned_to != current_user.id:
            db.session.rollback()
            return jsonify(ok=False, error='Otro asesor está atendiendo este chat.'), 409
        asesor_id = current_user.id if accion == 'tomar' else None

    if asesor_id:
        u = User.query.get(int(asesor_id))
        if not u:
            return jsonify({'ok': False, 'error': 'Asesor no encontrado'}), 404
        session.assigned_to     = u.id
        session.estado_atencion = 'en_atencion'
        session.bot_pausado     = True
        nombre_asesor = u.username
    else:
        session.assigned_to     = None
        session.estado_atencion = 'bot'
        session.bot_pausado     = False
        nombre_asesor = None

    db.session.commit()
    return jsonify({'ok': True, 'asesor': nombre_asesor})


# ── API — Listar asesores disponibles ───────────────────────────
@crm_bp.route('/api/asesores')
@login_required
@require_role('Master')
def api_asesores():
    """Lista de usuarios con rol Master (posibles asesores)."""
    from app.models.user import User
    users = User.query.filter(User.is_active == True).order_by(User.username).all()
    return jsonify({'ok': True, 'asesores': [
        {'id': u.id, 'username': u.username} for u in users
    ]})


# ── API — Tareas WA (WaTarea) ────────────────────────────────────
@crm_bp.route('/api/tarea-wa', methods=['POST'])
@login_required
@require_role('Master')
def api_crear_tarea_wa():
    """Crea una WaTarea ligada a un número."""
    from app.models.wa_tarea import WaTarea
    from datetime import date as _date
    data       = request.get_json(silent=True) or {}
    numero     = data.get('numero', '').strip()
    descripcion = data.get('descripcion', '').strip() or data.get('texto', '').strip()
    fecha_str  = data.get('fecha', '').strip()

    if not numero or not descripcion:
        return jsonify({'ok': False, 'error': 'Faltan datos'}), 400

    # Normalizar número a E.164
    digits = ''.join(c for c in numero if c.isdigit())
    if not digits.startswith('51'):
        digits = f'51{digits}'
    numero_db = f'+{digits}'

    fecha_prog = None
    if fecha_str:
        try:
            from datetime import datetime as _dt
            fecha_prog = _dt.strptime(fecha_str, '%Y-%m-%d').date()
        except ValueError:
            pass

    tarea = WaTarea(
        numero      = numero_db,
        descripcion = descripcion,
        fecha_prog  = fecha_prog,
        creado_por  = current_user.id,
    )
    db.session.add(tarea)
    db.session.commit()
    return jsonify({'ok': True, 'tarea': tarea.to_dict()})


@crm_bp.route('/api/tareas-wa/<path:numero>')
@login_required
@require_role('Master')
def api_tareas_wa(numero):
    """Lista de WaTareas para un número."""
    from app.models.wa_tarea import WaTarea
    import re as _re
    raw = _re.sub(r'\D', '', numero)
    if raw.startswith('51') and len(raw) == 11:
        num9 = raw[2:]
    elif len(raw) == 9:
        num9 = raw
    else:
        num9 = raw
    num_e164 = f'+51{num9}'

    tareas = WaTarea.query.filter(
        WaTarea.numero.in_([numero, num_e164, num9])
    ).order_by(WaTarea.completado, WaTarea.fecha_prog, WaTarea.id.desc()).all()
    return jsonify({'ok': True, 'tareas': [t.to_dict() for t in tareas]})


@crm_bp.route('/api/tarea-wa/<int:tarea_id>/completar', methods=['POST'])
@login_required
@require_role('Master')
def api_completar_tarea_wa(tarea_id):
    """Marca una WaTarea como completada."""
    from app.models.wa_tarea import WaTarea
    tarea = WaTarea.query.get_or_404(tarea_id)
    tarea.completado    = True
    tarea.completado_en = now_peru()
    db.session.commit()
    return jsonify({'ok': True})


# ── Vista + API — Detalle de campaña WA prospectos ───────────────
@crm_bp.route('/campana-detalle/<path:campana>')
@login_required
@require_role('Master')
def campana_detalle(campana):
    return render_template('crm/campana_detalle.html', campana=campana)


@crm_bp.route('/api/campana-detalle-prosp/<path:campana>')
@login_required
@require_role('Master')
def api_campana_detalle_prosp(campana):
    """Detalle por destinatario de una campaña WA de prospectos."""
    from app.models.wa_campana_prospecto import WaCampanaProspecto
    estado_filtro = request.args.get('estado', '').strip()
    page          = max(int(request.args.get('page', 1)), 1)
    per_page      = 100

    q = WaCampanaProspecto.query.filter_by(campana=campana)
    if estado_filtro:
        q = q.filter(WaCampanaProspecto.estado == estado_filtro)
    q = q.order_by(WaCampanaProspecto.id)

    total  = q.count()
    rows   = q.offset((page - 1) * per_page).limit(per_page).all()

    return jsonify({
        'ok':       True,
        'campana':  campana,
        'total':    total,
        'page':     page,
        'per_page': per_page,
        'rows':     [r.to_dict() for r in rows],
    })


# ── Migración one-shot columnas campaña WA ───────────────────────

@crm_bp.route('/api/wa-campana-migrate')
@csrf.exempt
@login_required
def api_wa_campana_migrate():
    """Crea las columnas de campaña WA en PostgreSQL si no existen. Llamar una vez."""
    if current_user.role != 'Master':
        return jsonify({'ok': False, 'error': 'Forbidden'}), 403
    try:
        db.session.execute(db.text(
            "ALTER TABLE wa_bot_sessions ADD COLUMN IF NOT EXISTS opt_out_wa          BOOLEAN DEFAULT FALSE"
        ))
        db.session.execute(db.text(
            "ALTER TABLE wa_bot_sessions ADD COLUMN IF NOT EXISTS campana_secuencia    INTEGER DEFAULT 0"
        ))
        db.session.execute(db.text(
            "ALTER TABLE wa_bot_sessions ADD COLUMN IF NOT EXISTS campana_ultimo_envio TIMESTAMP WITHOUT TIME ZONE"
        ))
        db.session.execute(db.text(
            "ALTER TABLE wa_bot_sessions ADD COLUMN IF NOT EXISTS campana_pausada      BOOLEAN DEFAULT FALSE"
        ))
        db.session.execute(db.text(
            "ALTER TABLE wa_bot_sessions ADD COLUMN IF NOT EXISTS cotiz_mod_token      VARCHAR(64)"
        ))
        db.session.execute(db.text(
            "ALTER TABLE wa_bot_sessions ADD COLUMN IF NOT EXISTS cotiz_nuevo_importe  NUMERIC(14,2)"
        ))
        db.session.commit()
        log.info('[CRM] Migración columnas campaña WA ejecutada OK')
        return jsonify({'ok': True, 'msg': 'Columnas creadas correctamente'})
    except Exception as e:
        db.session.rollback()
        log.error(f'[CRM] Error migración campaña WA: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── Sync WA Prospectos desde Google Sheets (script local Mac) ─────────────────

def _check_sync_key():
    """Valida X-Sync-Key header contra SYNC_API_KEY env var."""
    expected = os.environ.get('SYNC_API_KEY', '').strip()
    if not expected:
        return False, 'SYNC_API_KEY no configurada en servidor'
    provided = request.headers.get('X-Sync-Key', '').strip()
    if not provided or provided != expected:
        return False, 'Clave inválida'
    return True, ''


@crm_bp.route('/api/sync-wa-prospectos', methods=['POST'])
@csrf.exempt
def api_sync_wa_prospectos():
    """
    Recibe prospectos desde script local (sync_wa_prospectos.py) y hace upsert
    en wa_prospectos_base. Autenticado con X-Sync-Key header.

    Body JSON: { "prospectos": [ { numero, nombre, empresa, rubro, bandeja_email,
                                    fecha_email, ruc, email, cargo } ] }
    """
    ok, err = _check_sync_key()
    if not ok:
        log.warning(f'[sync-wa] Auth fallida: {err}')
        return jsonify({'ok': False, 'error': err}), 401

    from app.models.wa_prospecto_base import WaProspectoBase
    import re as _re

    data = request.get_json(silent=True) or {}

    # Acción especial: listar o limpiar la tabla
    prospectos = data.get('prospectos', [])
    if not prospectos:
        return jsonify({'ok': True, 'upserted': 0, 'msg': 'Sin registros'})

    def _norm9(val):
        if not val:
            return None
        d = _re.sub(r'\D', '', str(val))
        if d.startswith('51') and len(d) == 11:
            d = d[2:]
        return d if len(d) == 9 and d[0] == '9' else None

    def _parse_dt(s):
        if not s:
            return None
        s = str(s).strip()
        for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                pass
        return None

    def _trunc(val, maxlen):
        if not val:
            return val
        s = str(val)
        return s[:maxlen] if len(s) > maxlen else s

    inserted = updated = skipped = 0
    now = now_peru()

    for p in prospectos:
        num9 = _norm9(p.get('numero'))
        if not num9:
            skipped += 1
            continue

        existing = WaProspectoBase.query.filter_by(numero=num9).first()
        fecha_dt = _parse_dt(p.get('fecha_email'))

        if existing:
            # Actualiza campos de Sheet, conserva wa_validado y actualizado_en
            existing.nombre       = _trunc(p.get('nombre') or existing.nombre, 200)
            existing.empresa      = _trunc(p.get('empresa') or existing.empresa, 300)
            existing.rubro        = _trunc(p.get('rubro')   or existing.rubro,  100)
            existing.bandeja_email = _trunc(p.get('bandeja_email') or existing.bandeja_email, 20)
            existing.ruc          = _trunc(p.get('ruc')     or existing.ruc, 15)
            existing.email        = _trunc(p.get('email')   or existing.email, 200)
            existing.cargo        = _trunc(p.get('cargo')   or existing.cargo, 150)
            if fecha_dt and (not existing.fecha_email or fecha_dt > existing.fecha_email):
                existing.fecha_email = fecha_dt
            existing.actualizado_en = now
            updated += 1
        else:
            row = WaProspectoBase(
                numero        = num9,
                nombre        = _trunc(p.get('nombre', ''),        200),
                empresa       = _trunc(p.get('empresa', ''),       300),
                rubro         = _trunc(p.get('rubro', ''),         100),
                bandeja_email = _trunc(p.get('bandeja_email', ''), 20),
                fecha_email   = fecha_dt,
                wa_validado   = 'sin_historial',
                ruc           = _trunc(p.get('ruc'),  15),
                email         = _trunc(p.get('email'), 200),
                cargo         = _trunc(p.get('cargo'), 150),
                actualizado_en = now,
            )
            db.session.add(row)
            inserted += 1

        if (inserted + updated) % 200 == 0:
            db.session.flush()

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error(f'[sync-wa] Error commit: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500

    log.info(f'[sync-wa] inserted={inserted} updated={updated} skipped={skipped}')
    return jsonify({'ok': True, 'inserted': inserted, 'updated': updated, 'skipped': skipped})
