"""
wa_prospectos.py — Campañas WA a prospectos de la Fuente de Datos

Blueprint: /wa-prospectos/

Rutas:
  GET  /                          Panel principal
  GET  /api/elegibles             Prospectos elegibles (email previo + teléfono válido)
  GET  /api/plantillas            Plantillas activas desde config_whatsapp.json
  POST /api/enviar                Envío masivo a lista seleccionada
  GET  /api/campanas              Historial de campañas enviadas
  GET  /api/campanas/<campana>    Detalle de una campaña

Validación WA:
  Meta Cloud API no tiene endpoint de validación gratuito.
  La validación ocurre en el primer intento de envío:
    - 200 OK con messages[] → con_wa
    - Error 131026 / 131030  → sin_wa
    - Otro error             → error (reintentable)
"""
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests
from flask import Blueprint, jsonify, render_template, request, current_app
from flask_login import login_required, current_user
from sqlalchemy import func, or_

from app.extensions import db, csrf
from app.models.wa_campana_prospecto import WaCampanaProspecto
from app.models.wa_bot_session import WaBotSession
from app.models.wa_prospecto_base import WaProspectoBase
from app.models.wa_message import WaMessage
from app.utils.formatters import now_peru
from app.services.meta_wa_config import (
    get_messages_url, get_phone_id, classify_error, build_error_msg,
    CODES_SIN_WA, CODES_OPT_OUT_META, META_BASE_URL, normalize_phone_9d,
)
from app.services.wa_pilot_mode import numero_autorizado_piloto

log = logging.getLogger(__name__)

wa_prospectos_bp = Blueprint('wa_prospectos', __name__, url_prefix='/wa-prospectos')

# ── Config WhatsApp ───────────────────────────────────────────────────────────
_BASE_DIR = Path(__file__).parent.parent.parent  # raíz del proyecto
_CFG_PATH = _BASE_DIR / 'config_whatsapp.json'  # local dev; Render usa env vars

def _get_wa_config():
    """Carga config WA: env vars (producción) o config_whatsapp.json (dev local)."""
    token    = os.environ.get('WA_ACCESS_TOKEN', '')
    phone_id = get_phone_id()  # from meta_wa_config — empty string if unset
    if not token:
        # Dev local: leer desde config_whatsapp.json en la raíz del repo Prospeccion
        _env_cfg = os.environ.get('WA_CONFIG_PATH', '').strip()
        for cfg_path in [
            _CFG_PATH,
            Path(_env_cfg) if _env_cfg else None,
            Path.home() / 'Desktop' / 'Prospeccion' / 'config_whatsapp.json',
        ]:
            if cfg_path and cfg_path.is_file():
                with open(cfg_path) as f:
                    cfg = json.load(f)
                token    = token    or cfg.get('access_token', '')
                phone_id = phone_id or cfg.get('phone_number_id', phone_id)
                break
    return token, phone_id

HEADER_IMAGE = 'https://app.qoricash.pe/static/images/fert.png'

# Plantillas conocidas (se pueden extender desde config)
_PLANTILLAS_DEFAULT = [
    {
        'nombre':  'qoricash_precio_dia',
        'label':   'Precio del día (nuevo)',
        'idioma':  'es',
        'vars':    ['nombre', 'compra', 'venta'],
        'tiene_header_imagen': True,
    },
    {
        'nombre':  'qoricash_clientes_reactivacion',
        'label':   'Reactivación clientes',
        'idioma':  'es',
        'vars':    ['nombre', 'compra', 'venta'],
        'tiene_header_imagen': False,
    },
]

# Errores Meta que indican "número sin WhatsApp"
# _ERRORES_SIN_WA superseded by CODES_SIN_WA from meta_wa_config (imported above)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _valid_mobile(val):
    """Retorna número 9 dígitos o None."""
    if not val:
        return None
    d = re.sub(r'\D', '', str(val))
    if d.startswith('51') and len(d) == 11:
        d = d[2:]
    if len(d) == 9 and d[0] == '9':
        return d
    return None

def _primer_numero(prospecto):
    """Extrae el primer número de celular válido de un Prospecto."""
    for campo in (prospecto.contacto_wa, prospecto.telefono,
                  prospecto.telefono_alt, prospecto.telefono_3, prospecto.telefono_4):
        n = _valid_mobile(campo)
        if n:
            return n
    return None

def _primer_nombre(full_name):
    if not full_name:
        return 'Estimado/a'
    words = full_name.strip().split()
    if not words:
        return 'Estimado/a'
    return words[0].capitalize()


def _enviar_wa_meta(numero_9d, nombre, compra, venta, plantilla_cfg):
    """
    Envía plantilla WA a +51{numero_9d}.
    Retorna (ok: bool, wa_id: str, error_code: int, error_msg: str)
    """
    token, phone_id = _get_wa_config()
    if not token or not phone_id:
        return False, '', -1, 'Config WA no disponible (token/phone_id)'

    destino = f'51{numero_9d}'
    components = []

    if plantilla_cfg.get('tiene_header_imagen'):
        components.append({
            'type': 'header',
            'parameters': [{'type': 'image', 'image': {'link': HEADER_IMAGE}}],
        })

    components.append({
        'type': 'body',
        'parameters': [
            {'type': 'text', 'parameter_name': 'compra', 'text': compra},
            {'type': 'text', 'parameter_name': 'venta',  'text': venta},
        ],
    })

    payload = {
        'messaging_product': 'whatsapp',
        'to': destino,
        'type': 'template',
        'template': {
            'name':     plantilla_cfg['nombre'],
            'language': {'code': plantilla_cfg['idioma']},
            'components': components,
        },
    }

    try:
        r = requests.post(
            get_messages_url(phone_id),
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
            json=payload,
            timeout=15,
        )
        resp = r.json()
        if r.ok and resp.get('messages'):
            wa_id = resp['messages'][0].get('id', '')
            return True, wa_id, 0, ''
        err   = resp.get('error', {})
        return False, '', err.get('code', 0), err.get('message', str(resp))[:300]
    except Exception as e:
        return False, '', -1, str(e)[:300]


# ── Rutas ─────────────────────────────────────────────────────────────────────

@wa_prospectos_bp.route('/')
@login_required
def index():
    """Centro de Campañas WA — Fase 3."""
    _ROLES_PERMITIDOS = {
        'Master', 'Presidente de Negocios', 'Trader', 'Operador', 'Middle Office',
    }
    if current_user.role not in _ROLES_PERMITIDOS:
        from flask import abort
        abort(403)
    import os
    marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'true').lower() != 'false'
    _MESES_ES = [
        '', 'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
        'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
    ]
    _hoy = now_peru()
    hoy_str = f'{_hoy.day} de {_MESES_ES[_hoy.month]} de {_hoy.year}'
    return render_template(
        'wa_prospectos/centro.html',
        wa_marketing_on=marketing_on,
        wa_fecha_hoy=hoy_str,
    )


@wa_prospectos_bp.route('/api/plantillas')
@login_required
def api_plantillas():
    """Retorna plantillas disponibles."""
    return jsonify({'ok': True, 'plantillas': _PLANTILLAS_DEFAULT})


@wa_prospectos_bp.route('/api/elegibles')
@login_required
def api_elegibles():
    """
    Retorna prospectos elegibles desde WaProspectoBase (sincronizado del Sheet).

    Fuente: wa_prospectos_base — contactos que ya recibieron email (Fecha de Envío no vacía)
    Prioridad: bot_session > con_wa > sin_historial
    Excluidos: sin_wa (no tienen WA) y ya enviados en esta campaña
    """
    campana     = request.args.get('campana', '').strip()
    solo_con_wa = request.args.get('solo_con_wa', 'false').lower() == 'true'
    limit       = min(int(request.args.get('limit', 500)), 2000)
    dias_recency = int(request.args.get('dias_recency', 7))  # excluir contactados en los últimos N días

    # ── 1. Números con sesión real en el bot ──────────────────────────────────
    bot_rows = db.session.query(WaBotSession.numero).all()
    numeros_bot = set()
    for (n,) in bot_rows:
        d = re.sub(r'\D', '', str(n))
        if d.startswith('51') and len(d) == 11:
            d = d[2:]
        if len(d) == 9:
            numeros_bot.add(d)

    # ── 2. Confirmados / rechazados por campañas anteriores ───────────────────
    campana_rows = db.session.query(
        WaCampanaProspecto.numero, WaCampanaProspecto.wa_validado,
    ).all()
    confirmados_wa = set()
    rechazados_wa  = set()
    for (num, estado) in campana_rows:
        d = re.sub(r'\D', '', str(num))
        if d.startswith('51') and len(d) == 11:
            d = d[2:]
        if len(d) == 9:
            if estado == 'con_wa':
                confirmados_wa.add(d)
            elif estado == 'sin_wa':
                rechazados_wa.add(d)

    # ── 3. Ya enviados en esta campaña (dedup) ────────────────────────────────
    enviados_campana = set()
    if campana:
        rows = db.session.query(WaCampanaProspecto.numero).filter(
            WaCampanaProspecto.campana == campana
        ).all()
        for (num,) in rows:
            d = re.sub(r'\D', '', str(num))
            if d.startswith('51') and len(d) == 11:
                d = d[2:]
            enviados_campana.add(d)

    # ── 4. Base de prospectos sincronizados del Sheet ─────────────────────────
    base = WaProspectoBase.query.order_by(
        WaProspectoBase.fecha_email.desc().nullslast()
    ).all()

    if not base:
        return jsonify({
            'ok': True, 'total': 0, 'prospectos': [],
            'aviso': 'Base vacía — ejecuta sync_wa_prospectos.py para cargar contactos del Sheet',
        })

    # ── 5. Construir lista priorizada ─────────────────────────────────────────
    _PRIO = {'bot_session': 0, 'con_wa': 1, 'sin_historial': 2}
    candidatos = []

    for p in base:
        num = p.numero  # ya 9 dígitos (guardado por sync)
        if num in enviados_campana:
            continue
        if num in rechazados_wa:
            continue

        if num in numeros_bot:
            wa_estado = 'bot_session'
        elif num in confirmados_wa:
            wa_estado = 'con_wa'
        else:
            wa_estado = p.wa_validado or 'sin_historial'

        if solo_con_wa and wa_estado == 'sin_historial':
            continue

        # Excluir si ya fue contactado por WA recientemente
        if p.fecha_wa and dias_recency > 0:
            from datetime import timezone
            fw = p.fecha_wa
            if fw.tzinfo is None:
                fw = fw.replace(tzinfo=timezone.utc)
            dias_desde_wa = (datetime.now(timezone.utc) - fw).days
            if dias_desde_wa < dias_recency:
                continue

        candidatos.append({
            'prospecto_id':   None,
            'numero':         f'+51{num}',
            'numero_display': num,
            'nombre':         p.nombre or '',
            'empresa':        p.empresa or '',
            'rubro':          p.rubro or '',
            'bandeja_email':  p.bandeja_email or '',
            'fecha_email':    p.fecha_email.strftime('%d/%m/%Y') if p.fecha_email else '',
            'fecha_wa':       p.fecha_wa.strftime('%d/%m/%Y') if p.fecha_wa else '',
            'wa_validado':    wa_estado,
            '_prio':          _PRIO.get(wa_estado, 9),
        })

    candidatos.sort(key=lambda x: x['_prio'])
    for c in candidatos:
        del c['_prio']

    resultado = candidatos[:limit]
    return jsonify({'ok': True, 'total': len(resultado), 'prospectos': resultado})


@wa_prospectos_bp.route('/api/sync-base', methods=['POST'])
@csrf.exempt
def api_sync_base():
    """
    Recibe contactos del Sheet (desde sync_wa_prospectos.py) y los persiste en WaProspectoBase.
    Autenticación: X-API-Key header.
    Body: {contacts: [{numero, nombre, empresa, rubro, bandeja_email, fecha_email}]}
    """
    api_key = request.headers.get('X-API-Key', '')
    expected = os.environ.get('CRM_API_KEY', 'qoricash_crm_2026')
    if api_key != expected:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data     = request.get_json(silent=True) or {}
    contacts = data.get('contacts', [])
    if not contacts:
        return jsonify({'ok': False, 'error': 'No contacts provided'}), 400

    # Cargar números confirmados bot (para actualizar wa_validado)
    bot_rows = db.session.query(WaBotSession.numero).all()
    numeros_bot = set()
    for (n,) in bot_rows:
        d = re.sub(r'\D', '', str(n))
        if d.startswith('51') and len(d) == 11:
            d = d[2:]
        if len(d) == 9:
            numeros_bot.add(d)

    # Cargar rechazados (sin_wa) de campañas previas
    rechazados = set()
    rows = db.session.query(WaCampanaProspecto.numero).filter(
        WaCampanaProspecto.wa_validado == 'sin_wa'
    ).all()
    for (num,) in rows:
        d = re.sub(r'\D', '', str(num))
        if d.startswith('51') and len(d) == 11:
            d = d[2:]
        if len(d) == 9:
            rechazados.add(d)

    nuevos = actualizados = omitidos = 0
    ahora  = now_peru()

    for c in contacts:
        try:
            num = re.sub(r'\D', '', str(c.get('numero', '')))
            if num.startswith('51') and len(num) == 11:
                num = num[2:]
            if len(num) != 9 or num[0] != '9':
                omitidos += 1
                continue

            # Determinar wa_validado
            if num in numeros_bot:
                wa_v = 'bot_session'
            elif num in rechazados:
                wa_v = 'sin_wa'
            else:
                wa_v = 'sin_historial'

            # Parsear fecha (sin truncar el string)
            fecha_str = str(c.get('fecha_email', '') or '').strip()
            fecha_dt  = None
            if fecha_str:
                for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d',
                            '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M', '%d/%m/%Y'):
                    try:
                        fecha_dt = datetime.strptime(fecha_str[:19], fmt)
                        break
                    except Exception:
                        try:
                            fecha_dt = datetime.strptime(fecha_str, fmt)
                            break
                        except Exception:
                            continue

            # Nuevos campos del Sheet
            ruc_v       = (str(c.get('ruc') or '').strip() or None)
            resultado_v = (str(c.get('resultado') or '').strip() or None)
            email_v     = (str(c.get('email') or '').strip() or None)
            cargo_v     = (str(c.get('cargo') or '').strip() or None)

            existing = WaProspectoBase.query.filter_by(numero=num).first()
            if existing:
                existing.nombre        = (c.get('nombre') or existing.nombre or '')[:200]
                existing.empresa       = (c.get('empresa') or existing.empresa or '')[:300]
                existing.rubro         = (c.get('rubro') or existing.rubro or '')[:100]
                existing.bandeja_email = (c.get('bandeja_email') or existing.bandeja_email or '')[:20]
                if fecha_dt:
                    existing.fecha_email = fecha_dt
                if wa_v in ('bot_session', 'con_wa') or existing.wa_validado == 'sin_historial':
                    existing.wa_validado = wa_v
                # Siempre actualizar campos del Sheet (source of truth)
                if ruc_v:
                    existing.ruc = ruc_v[:15]
                if resultado_v:
                    existing.resultado = resultado_v[:100]
                if email_v:
                    existing.email = email_v[:200]
                if cargo_v:
                    existing.cargo = cargo_v[:150]
                existing.actualizado_en = ahora
                actualizados += 1
            else:
                db.session.add(WaProspectoBase(
                    numero=num,
                    nombre=(c.get('nombre') or '')[:200],
                    empresa=(c.get('empresa') or '')[:300],
                    rubro=(c.get('rubro') or '')[:100],
                    bandeja_email=(c.get('bandeja_email') or '')[:20],
                    fecha_email=fecha_dt,
                    wa_validado=wa_v,
                    ruc=ruc_v[:15] if ruc_v else None,
                    resultado=resultado_v[:100] if resultado_v else None,
                    email=email_v[:200] if email_v else None,
                    cargo=cargo_v[:150] if cargo_v else None,
                    actualizado_en=ahora,
                ))
                nuevos += 1
        except Exception as e:
            log.error(f'[sync-base] error procesando contacto {c.get("numero")}: {e}')
            omitidos += 1
            continue

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error(f'[sync-base] commit error: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500

    log.info(f'[sync-base] nuevos={nuevos} actualizados={actualizados} omitidos={omitidos}')
    return jsonify({
        'ok': True,
        'nuevos': nuevos,
        'actualizados': actualizados,
        'omitidos': omitidos,
        'total_base': WaProspectoBase.query.count(),
    })


@wa_prospectos_bp.route('/api/enviar', methods=['POST'])
@login_required
def api_enviar():
    """
    Envía plantilla WA a lista seleccionada de prospectos.

    Body JSON:
    {
      "campana":    "Nov2026",
      "plantilla":  "qoricash_precio_dia",
      "compra":     "3.377",
      "venta":      "3.381",
      "prospectos": [
        {"prospecto_id": 1, "numero": "+51912345678", "nombre": "Carlos", "empresa": "Importex SAC"},
        ...
      ]
    }
    """
    if current_user.role not in ('Master', 'Presidente de Negocios'):
        return jsonify({'ok': False, 'error': 'Acceso denegado'}), 403

    # Kill switch global de marketing — verificar antes de cualquier procesamiento
    import os as _os
    if _os.environ.get('WA_MARKETING_ENABLED', 'true').lower() == 'false':
        return jsonify({'ok': False, 'error': 'Envíos WA deshabilitados (WA_MARKETING_ENABLED=false)'}), 503

    data = request.get_json(silent=True) or {}

    campana   = (data.get('campana') or '').strip()
    plantilla_nombre = (data.get('plantilla') or '').strip()
    compra    = (data.get('compra') or '').strip()
    venta     = (data.get('venta') or '').strip()
    lista     = data.get('prospectos', [])
    pausa_seg = float(data.get('pausa_seg', 2))

    if not campana:
        return jsonify({'ok': False, 'error': 'campana requerida'}), 400
    if not plantilla_nombre:
        return jsonify({'ok': False, 'error': 'plantilla requerida'}), 400
    if not compra or not venta:
        return jsonify({'ok': False, 'error': 'compra y venta requeridos'}), 400
    if not lista:
        return jsonify({'ok': False, 'error': 'lista de prospectos vacía'}), 400

    # Buscar config de plantilla
    plantilla_cfg = next(
        (p for p in _PLANTILLAS_DEFAULT if p['nombre'] == plantilla_nombre),
        None
    )
    if not plantilla_cfg:
        # Usar defaults si es una plantilla nueva no listada
        plantilla_cfg = {
            'nombre': plantilla_nombre, 'idioma': 'es',
            'vars': ['nombre', 'compra', 'venta'], 'tiene_header_imagen': False,
        }

    ahora = now_peru()
    resultados = []
    ok_cnt = fallido_cnt = sin_wa_cnt = duplicado_cnt = piloto_bloq_cnt = 0

    for item in lista:
        pid     = item.get('prospecto_id')
        numero  = (item.get('numero') or '').strip()
        nombre  = (item.get('nombre') or 'Estimado/a').strip()
        empresa = (item.get('empresa') or '').strip()

        if not numero:
            continue

        # Pilot mode: bloquear si número no está en lista autorizada
        if not numero_autorizado_piloto(numero):
            resultados.append({
                'numero': numero, 'nombre': nombre, 'empresa': empresa,
                'estado': 'piloto_bloqueado', 'error': 'Número no autorizado en modo piloto',
            })
            piloto_bloq_cnt += 1
            continue

        # Normalizar nombre
        primer_n = _primer_nombre(nombre) if nombre else 'Estimado/a'

        # Verificar bajas de marketing antes de enviar
        _num9_check = normalize_phone_9d(numero) or numero[-9:]
        _base_check = WaProspectoBase.query.filter_by(numero=_num9_check).first()
        if _base_check:
            if _base_check.opt_out_wa:
                resultados.append({
                    'numero': numero, 'nombre': nombre, 'empresa': empresa,
                    'estado': 'baja_wa', 'error': 'opt_out_wa activo',
                })
                continue
            if _base_check.no_contactar:
                resultados.append({
                    'numero': numero, 'nombre': nombre, 'empresa': empresa,
                    'estado': 'baja_global', 'error': 'no_contactar activo',
                })
                continue
        # Verificar baja en WaBotSession
        _num_e164 = f'+51{_num9_check}' if len(_num9_check) == 9 else numero
        _bot_check = WaBotSession.query.filter_by(numero=_num_e164).first()
        if _bot_check and _bot_check.opt_out_wa:
            resultados.append({
                'numero': numero, 'nombre': nombre, 'empresa': empresa,
                'estado': 'baja_wa', 'error': 'opt_out_wa en sesión bot',
            })
            continue

        # Verificar dedup por campana
        existente = WaCampanaProspecto.query.filter_by(
            numero=numero, campana=campana
        ).first()
        if existente:
            duplicado_cnt += 1
            resultados.append({
                'numero': numero, 'nombre': nombre, 'empresa': empresa,
                'estado': 'duplicado', 'error': f'Ya enviado a {numero} en campaña {campana}',
            })
            continue

        # Enviar
        exito, wa_id, err_code, err_msg = _enviar_wa_meta(
            normalize_phone_9d(numero) or numero[-9:],
            primer_n, compra, venta, plantilla_cfg
        )

        # Determinar estado WA
        if exito:
            estado      = 'enviado'
            wa_validado = 'con_wa'
            ok_cnt += 1
        elif err_code in CODES_SIN_WA:
            estado      = 'sin_wa'
            wa_validado = 'sin_wa'
            sin_wa_cnt += 1
        else:
            estado      = 'fallido'
            wa_validado = 'sin_validar'  # error técnico, no sabemos si tiene WA
            fallido_cnt += 1

        # Registrar en DB
        _cat, _retry = classify_error(err_code) if err_code and err_code > 0 else ('', None)
        registro = WaCampanaProspecto(
            prospecto_id     = pid,
            numero           = numero,
            nombre           = nombre,
            empresa          = empresa,
            wa_validado      = wa_validado,
            fecha_validacion = ahora,
            campana          = campana,
            plantilla        = plantilla_nombre,
            compra           = compra,
            venta            = venta,
            wa_id            = wa_id or None,
            estado           = estado,
            error_msg        = build_error_msg(err_code, err_msg) if err_code and err_code > 0 else (err_msg or None),
            meta_error_code  = err_code if err_code and err_code > 0 else None,
            retry_eligible   = _retry,
            fecha_envio      = ahora if exito else None,
            enviado_por      = current_user.id,
            creado_en        = ahora,
            actualizado_en   = ahora,
        )
        db.session.add(registro)

        # Actualizar fecha_wa en WaProspectoBase
        if exito:
            num9 = normalize_phone_9d(numero) or numero[-9:]
            base_rec = WaProspectoBase.query.filter_by(numero=num9).first()
            if base_rec:
                base_rec.fecha_wa      = ahora
                base_rec.wa_validado   = 'con_wa'
                base_rec.actualizado_en = ahora

        # Si el envío fue exitoso: crear sesión en chat + registrar mensaje saliente
        if exito:
            try:
                num9 = normalize_phone_9d(numero) or numero[-9:]
                num_full = f'+51{num9}'
                # Upsert WaBotSession para que aparezca en /crm/whatsapp
                sesion = WaBotSession.query.filter_by(numero=num_full).first()
                if not sesion:
                    sesion = WaBotSession(
                        numero          = num_full,
                        nombre          = nombre,
                        nombre_guardado = nombre,
                        empresa_guardada= empresa,
                        estado          = 'prospecto',
                        bot_pausado     = True,
                        estado_atencion = 'esperando',
                    )
                    db.session.add(sesion)
                else:
                    if not sesion.nombre_guardado:
                        sesion.nombre_guardado  = nombre
                    if not sesion.empresa_guardada:
                        sesion.empresa_guardada = empresa
                    sesion.estado_atencion = 'esperando'

                # Registrar el mensaje saliente en el historial del chat
                texto_msg = f'[Campaña] Plantilla: {plantilla_nombre} · Compra S/{compra} · Venta S/{venta}'
                db.session.add(WaMessage(
                    numero    = num_full,
                    nombre    = nombre,
                    empresa   = empresa,
                    mensaje   = texto_msg,
                    direccion = 'saliente',
                    wa_id     = wa_id or '',
                    origen    = 'campaña',
                    created_at= ahora,
                ))
            except Exception as e:
                log.warning(f'[WA Prospectos] No se pudo crear sesión/mensaje para {numero}: {e}')

        # Registrar en ActividadProspecto si hay prospecto_id
        if pid and exito:
            try:
                from app.models.prospecto import ActividadProspecto as AP
                actividad = AP(
                    prospecto_id = pid,
                    user_id      = current_user.id,
                    tipo         = 'whatsapp',
                    canal        = 'whatsapp',
                    descripcion  = f'[WA Campaña {campana}] Plantilla {plantilla_nombre} — TC Compra {compra} / Venta {venta}',
                    resultado    = 'enviado',
                    creado_en    = ahora,
                )
                db.session.add(actividad)
            except Exception as e:
                log.warning(f'[WA Prospectos] No se pudo registrar actividad para {pid}: {e}')

        resultados.append({
            'numero':  numero,
            'nombre':  nombre,
            'empresa': empresa,
            'estado':  estado,
            'wa_id':   wa_id or '',
            'error':   err_msg or '',
        })

        try:
            db.session.flush()
        except Exception as e:
            db.session.rollback()
            log.error(f'[WA Prospectos] Error flush para {numero}: {e}')

        if pausa_seg > 0 and len(lista) > 1:
            time.sleep(pausa_seg)

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error(f'[WA Prospectos] Error commit: {e}')
        return jsonify({'ok': False, 'error': f'Error guardando resultados: {e}'}), 500

    log.info(
        f'[WA Prospectos] Campaña {campana!r} — '
        f'OK:{ok_cnt} SinWA:{sin_wa_cnt} Fallidos:{fallido_cnt} Duplicados:{duplicado_cnt} '
        f'PilotoBloq:{piloto_bloq_cnt}'
    )

    return jsonify({
        'ok':         True,
        'campana':    campana,
        'resumen': {
            'total':          len(lista),
            'enviados':       ok_cnt,
            'sin_wa':         sin_wa_cnt,
            'fallidos':       fallido_cnt,
            'duplicados':     duplicado_cnt,
            'piloto_bloqueados': piloto_bloq_cnt,
        },
        'resultados': resultados,
    })


@wa_prospectos_bp.route('/api/campanas')
@login_required
def api_campanas():
    """Historial de campañas enviadas (agrupado por nombre de campaña)."""
    rows = db.session.query(
        WaCampanaProspecto.campana,
        WaCampanaProspecto.plantilla,
        func.count(WaCampanaProspecto.id).label('total'),
        func.sum(db.case((WaCampanaProspecto.estado == 'enviado',   1), else_=0)).label('enviados'),
        func.sum(db.case((WaCampanaProspecto.estado == 'entregado', 1), else_=0)).label('entregados'),
        func.sum(db.case((WaCampanaProspecto.estado == 'leido',     1), else_=0)).label('leidos'),
        func.sum(db.case((WaCampanaProspecto.estado == 'fallido',   1), else_=0)).label('fallidos'),
        func.sum(db.case((WaCampanaProspecto.estado == 'sin_wa',    1), else_=0)).label('sin_wa'),
        func.min(WaCampanaProspecto.fecha_envio).label('inicio'),
        func.max(WaCampanaProspecto.fecha_envio).label('fin'),
        WaCampanaProspecto.compra,
        WaCampanaProspecto.venta,
    ).group_by(
        WaCampanaProspecto.campana,
        WaCampanaProspecto.plantilla,
        WaCampanaProspecto.compra,
        WaCampanaProspecto.venta,
    ).order_by(func.max(WaCampanaProspecto.fecha_envio).desc()).all()

    campanas = []
    for r in rows:
        total = r.total or 0
        env   = (r.enviados or 0) + (r.entregados or 0) + (r.leidos or 0)
        campanas.append({
            'campana':    r.campana,
            'plantilla':  r.plantilla,
            'compra':     r.compra or '',
            'venta':      r.venta or '',
            'total':      total,
            'enviados':   env,
            'entregados': r.entregados or 0,
            'leidos':     r.leidos or 0,
            'fallidos':   r.fallidos or 0,
            'sin_wa':     r.sin_wa or 0,
            'tasa_entrega': round((r.entregados or 0) / env * 100, 1) if env > 0 else 0,
            'tasa_lectura': round((r.leidos or 0) / env * 100, 1) if env > 0 else 0,
            'inicio':     r.inicio.strftime('%d/%m/%Y %H:%M') if r.inicio else '',
            'fin':        r.fin.strftime('%d/%m/%Y %H:%M') if r.fin else '',
        })

    return jsonify({'ok': True, 'campanas': campanas})


@wa_prospectos_bp.route('/api/campanas/<campana_nombre>')
@login_required
def api_campana_detalle(campana_nombre):
    """Detalle de todos los envíos de una campaña específica."""
    page  = int(request.args.get('page', 1))
    limit = int(request.args.get('limit', 100))

    total = WaCampanaProspecto.query.filter_by(campana=campana_nombre).count()
    rows  = (WaCampanaProspecto.query
             .filter_by(campana=campana_nombre)
             .order_by(WaCampanaProspecto.fecha_envio.desc())
             .offset((page - 1) * limit)
             .limit(limit)
             .all())

    return jsonify({
        'ok':      True,
        'campana': campana_nombre,
        'total':   total,
        'page':    page,
        'items':   [r.to_dict() for r in rows],
    })


# ══════════════════════════════════════════════════════════════════════════════
# Endpoints internos para scheduler_wa_diario.py (autenticación por API key)
# ══════════════════════════════════════════════════════════════════════════════

def _check_wa_key():
    """Valida X-WA-Key contra SYNC_API_KEY o CRM_API_KEY (Render usa SYNC_API_KEY)."""
    key = request.headers.get('X-WA-Key', '')
    expected = (os.environ.get('SYNC_API_KEY') or
                os.environ.get('CRM_API_KEY') or
                'qoricash_crm_2026')
    return key == expected


@wa_prospectos_bp.route('/api/auto/marketing-impact')
@login_required
def api_wa_marketing_impact():
    """
    GET /wa-prospectos/api/auto/marketing-impact
    Simulación de impacto de marketing: cuenta prospectos por categoría de elegibilidad.
    No retorna datos personales — solo conteos agregados.
    Útil para: revisar cuántos opt-outs hay, cuántos clientes serían excluidos, etc.
    """
    from sqlalchemy import func
    from app.models.wa_bot_session import WaBotSession as _WBS

    total_base    = WaProspectoBase.query.count()
    # Conteos por categoría (pueden superponerse entre sí)
    sin_wa_cnt       = WaProspectoBase.query.filter(WaProspectoBase.wa_validado == 'sin_wa').count()
    opt_out_wa_cnt   = WaProspectoBase.query.filter(WaProspectoBase.opt_out_wa == True).count()
    no_contactar_cnt = WaProspectoBase.query.filter(WaProspectoBase.no_contactar == True).count()
    sin_email_cnt    = WaProspectoBase.query.filter(WaProspectoBase.fecha_email.is_(None)).count()

    # Bot sessions con opt-out (que pueden no estar en WaProspectoBase o diferir)
    bot_opt_out = db.session.query(func.count()).select_from(_WBS).filter(
        _WBS.opt_out_wa == True
    ).scalar() or 0

    # Conteo de elegibles con los mismos filtros SQL que api_auto_elegibles
    # (incluye recency=7d por defecto; excluye bot_session y clientes — ver advertencia)
    from datetime import timezone as _tz_sim, timedelta as _td_sim
    _dias_recency_sim = 7
    _cutoff_sim = (datetime.now(_tz_sim.utc) - _td_sim(days=_dias_recency_sim)).replace(tzinfo=None)
    elegibles_base = WaProspectoBase.query.filter(
        WaProspectoBase.wa_validado != 'sin_wa',
        WaProspectoBase.fecha_email.isnot(None),
        WaProspectoBase.opt_out_wa  != True,
        WaProspectoBase.no_contactar != True,
        db.or_(
            WaProspectoBase.fecha_wa.is_(None),
            WaProspectoBase.fecha_wa < _cutoff_sim,
        ),
    ).count()

    # Exclusión de clientes — conteo sobre la base elegible (evita double-count)
    excluidos_cliente = None
    excluidos_cliente_error = None
    try:
        from app.models.client import Client
        clientes_q = db.session.query(Client.phone, Client.dni).filter(
            db.or_(Client.phone.isnot(None), Client.dni.isnot(None))
        ).all()
        nums_clientes = set()
        rucs_clientes = set()
        for phone, dni in clientes_q:
            if phone:
                # Split solo en separadores explícitos (;,) — NO en espacios.
                # Teléfonos con espacios internos (+51 987 654 321) se normalizan
                # correctamente en normalize_phone_9d después del split.
                for tok in re.split(r'[;,]+', str(phone)):
                    n9 = normalize_phone_9d(tok.strip())
                    if n9:
                        nums_clientes.add(n9)
            if dni:
                ruc_clean = re.sub(r'\D', '', str(dni))
                if len(ruc_clean) in (8, 11):
                    rucs_clientes.add(ruc_clean)
        # Contar prospectos elegibles (ya filtrados) que son clientes
        elegibles_rows = db.session.query(
            WaProspectoBase.numero, WaProspectoBase.ruc
        ).filter(
            WaProspectoBase.wa_validado != 'sin_wa',
            WaProspectoBase.fecha_email.isnot(None),
            WaProspectoBase.opt_out_wa  != True,
            WaProspectoBase.no_contactar != True,
        ).all()
        excluidos_cliente = sum(
            1 for num, ruc in elegibles_rows
            if num in nums_clientes or (ruc and re.sub(r'\D', '', str(ruc)) in rucs_clientes)
        )
    except Exception as e:
        log.warning(f'[marketing-impact] client exclusion count failed: {e}')
        excluidos_cliente_error = str(e)[:100]

    elegibles_estimados = None
    if excluidos_cliente is not None:
        elegibles_estimados = max(0, elegibles_base - excluidos_cliente)

    marketing_enabled = os.environ.get('WA_MARKETING_ENABLED', 'true').lower() != 'false'

    return jsonify({
        'ok':                 True,
        'marketing_enabled':  marketing_enabled,
        'totales': {
            'base_total':         total_base,
            # Conteos por categoría — pueden superponerse
            'sin_wa':             sin_wa_cnt,
            'opt_out_wa':         opt_out_wa_cnt,
            'no_contactar':       no_contactar_cnt,
            'sin_email':          sin_email_cnt,
            'bot_opt_out':        bot_opt_out,
            # Elegibles reales (mismos filtros que api_auto_elegibles, sin recency)
            'elegibles_base':     elegibles_base,
            # Clientes excluidos dentro del universo elegible
            'excluidos_cliente':  excluidos_cliente,
            'excluidos_cliente_error': excluidos_cliente_error,
            # Estimado final después de excluir clientes
            'elegibles_estimados': elegibles_estimados,
        },
        'advertencia': (
            'ESTIMACIÓN. elegibles_base aplica filtros SQL: sin_wa, fecha_email, '
            'opt_out_wa, no_contactar, recency 7d. '
            'No descuenta: bajas exclusivas de WaBotSession (bot_opt_out), '
            'clientes registrados (ver elegibles_estimados), ni campañas activas del día. '
            'El conteo real puede ser menor.'
        ),
    })


@wa_prospectos_bp.route('/api/auto/elegible')
@csrf.exempt
def api_verificar_elegible():
    """
    GET /wa-prospectos/api/auto/elegible?numero=51XXXXXXXXX
    Autenticación: X-WA-Key

    Pre-send check: verifica si un número SIGUE siendo elegible para marketing.
    Protege contra race conditions entre la selección (api_auto_elegibles) y el
    envío efectivo a Meta cuando hay delay entre ambos (lotes con múltiples números).

    Retorna:
        {ok: true, elegible: true/false, motivo: null | "baja_wa" | "no_contactar" |
         "baja_bot" | "cliente" | "marketing_desactivado"}

    Ante cualquier error interno, retorna elegible=false (fail-closed).
    """
    # FAIL-CLOSED auth: SYNC_API_KEY vacío → siempre denegado
    sync_key = os.environ.get('SYNC_API_KEY', '').strip()
    if not sync_key or request.headers.get('X-WA-Key', '') != sync_key:
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    if os.environ.get('WA_MARKETING_ENABLED', 'true').lower() == 'false':
        return jsonify({'ok': True, 'elegible': False, 'motivo': 'marketing_desactivado'})

    numero_raw = request.args.get('numero', '').strip()
    modo = request.args.get('modo', 'fase1').lower()
    if not numero_raw:
        return jsonify({'ok': False, 'error': 'numero requerido'}), 400

    num9 = normalize_phone_9d(numero_raw)
    if not num9:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400

    # ── Verificar WaProspectoBase (opt_out_wa, no_contactar) ──────────────────
    base = WaProspectoBase.query.filter_by(numero=num9).first()
    if base:
        if base.opt_out_wa:
            return jsonify({'ok': True, 'elegible': False, 'motivo': 'baja_wa'})
        if base.no_contactar:
            return jsonify({'ok': True, 'elegible': False, 'motivo': 'no_contactar'})

    # ── Verificar WaBotSession (opt_out del chatbot) ───────────────────────────
    num_e164 = f'+51{num9}' if not numero_raw.startswith('+') else numero_raw
    bot = WaBotSession.query.filter_by(numero=num_e164).first()
    if not bot:
        bot = WaBotSession.query.filter_by(numero=f'51{num9}').first()
    if bot and bot.opt_out_wa:
        return jsonify({'ok': True, 'elegible': False, 'motivo': 'baja_bot'})

    # ── Verificar consentimiento Fase 2 ───────────────────────────────────────
    # En modo fase2: consentimiento marketing_wa debe estar autorizado.
    # Si se revocó después de la selección inicial, el envío se bloquea aquí.
    if modo == 'fase2':
        try:
            from app.models.wa_consent import WaConsent
            consent = WaConsent.query.filter_by(
                numero=num9, finalidad='marketing_wa'
            ).first()
            if not consent or consent.estado != 'autorizado':
                motivo_c = 'sin_consentimiento' if not consent else f'consent_{consent.estado}'
                return jsonify({'ok': True, 'elegible': False, 'motivo': motivo_c})
        except Exception as _cc:
            log.error('[verificar_elegible] consent check error (fail-closed): %s', _cc)
            return jsonify({'ok': True, 'elegible': False, 'motivo': 'error_consent_check'})

    # ── Verificar clientes registrados (FAIL-CLOSED en modo fase2) ────────────
    try:
        from app.models.client import Client
        clientes_q = db.session.query(Client.phone, Client.dni).filter(
            db.or_(Client.phone.isnot(None), Client.dni.isnot(None))
        ).all()
        for phone, dni in clientes_q:
            if phone:
                for tok in re.split(r'[;,]+', str(phone)):
                    if normalize_phone_9d(tok.strip()) == num9:
                        return jsonify({'ok': True, 'elegible': False, 'motivo': 'cliente'})
            if dni and base and base.ruc:
                ruc_clean = re.sub(r'\D', '', str(dni))
                if ruc_clean and ruc_clean == re.sub(r'\D', '', str(base.ruc)):
                    return jsonify({'ok': True, 'elegible': False, 'motivo': 'cliente'})
    except Exception as _ce:
        if modo == 'fase2':
            log.error('[verificar_elegible] client check FAILED (fail-closed fase2): %s', _ce)
            return jsonify({'ok': True, 'elegible': False, 'motivo': 'error_client_check'})
        log.warning('[verificar_elegible] client check failed (fail-open fase1): %s', _ce)

    return jsonify({'ok': True, 'elegible': True, 'motivo': None})


@wa_prospectos_bp.route('/api/auto/elegibles')
@csrf.exempt
def api_auto_elegibles():
    """
    GET /wa-prospectos/api/auto/elegibles?limite=50&dias_recency=7[&modo=fase2&grupo=A]
    Autenticación: X-WA-Key
    Retorna prospectos elegibles para marketing WA automático.

    Modos:
      modo=fase1 (default): gate fecha_email IS NOT NULL (compatibilidad Fase 1)
      modo=fase2:           gate WaConsent.estado='autorizado', sin fecha_email obligatorio
                            Requiere además: grupo=<A|B|C|D|E> (grupo del día)

    Criterios comunes (ambos modos):
      - wa_validado = 'sin_wa'   → número confirmado sin WhatsApp
      - opt_out_wa = True        → baja canal WA
      - no_contactar = True      → baja global todos los canales
      - fecha_wa reciente        → recency
      - bot opt-out              → WaBotSession
      - cliente registrado       → Client.phone/dni

    Criterios adicionales Fase 1:
      - fecha_email IS NULL      → gate comercial legacy

    Criterios adicionales Fase 2:
      - WaConsent.estado != 'autorizado' → sin consentimiento explícito
      - grupo != grupo del día           → no corresponde a hoy
      - en_descanso_hasta futuro         → periodo de descanso activo

    WA_MARKETING_ENABLED=false bloquea todo marketing automático sin
    afectar el chatbot, webhooks, mensajes transaccionales ni email.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    # ── Kill switch de marketing WA ───────────────────────────────────────────
    if os.environ.get('WA_MARKETING_ENABLED', 'true').lower() == 'false':
        log.info('[auto/elegibles] WA_MARKETING_ENABLED=false — retornando lista vacía')
        return jsonify({'ok': True, 'total': 0, 'prospectos': [],
                        'motivo': 'WA_MARKETING_ENABLED=false'})

    limite_cap   = 300 if request.args.get('modo', 'fase1').lower() == 'fase2' else 200
    limite       = min(int(request.args.get('limite', 50)), limite_cap)
    dias_recency = int(request.args.get('dias_recency', 7))
    modo         = request.args.get('modo', 'fase1').lower()
    grupo        = request.args.get('grupo', '').upper().strip()

    # ── Fase 2: delegar al motor comercial ────────────────────────────────────
    if modo == 'fase2':
        if not grupo or grupo not in 'ABCDE' or len(grupo) != 1:
            return jsonify({'ok': False, 'error': 'modo=fase2 requiere grupo=A|B|C|D|E'}), 400
        try:
            from app.services.wa_commercial_engine import elegibles_fase2
            resultado = elegibles_fase2(grupo=grupo, limite=limite, dias_recency=dias_recency)
            return jsonify({'ok': True, 'total': len(resultado), 'prospectos': resultado,
                            'modo': 'fase2', 'grupo': grupo})
        except Exception as _e2:
            log.error('[auto/elegibles] Error modo fase2: %s', _e2)
            return jsonify({'ok': False, 'error': 'error interno modo fase2'}), 500

    from datetime import timezone as _tz
    ahora_utc    = datetime.now(_tz.utc)
    cutoff_naive = (ahora_utc - timedelta(days=dias_recency)).replace(tzinfo=None)

    # ── Consulta base (modo fase1 — mantiene fecha_email gate para compatibilidad) ──
    rows_q = (WaProspectoBase.query
              .filter(WaProspectoBase.wa_validado != 'sin_wa')
              .filter(WaProspectoBase.fecha_email.isnot(None))
              .filter(WaProspectoBase.opt_out_wa != True)
              .filter(WaProspectoBase.no_contactar != True)
              .filter(
                  db.or_(
                      WaProspectoBase.fecha_wa.is_(None),
                      WaProspectoBase.fecha_wa < cutoff_naive,
                  )
              )
              # NOTE: bot_optout_nums filtrado en Python (ver abajo)
              .order_by(
                  WaProspectoBase.wa_validado.desc(),
                  WaProspectoBase.fecha_email.desc(),
              )
              .limit(None)   # sin límite en DB — se pagina en Python
              .yield_per(200))  # streaming para evitar cargar todo en RAM

    # ── Cargar listas de exclusión antes del loop ─────────────────────────────
    # Bot opt-out
    _bot_optout_nums = set()
    for (_bnum,) in db.session.query(WaBotSession.numero).filter(
        WaBotSession.opt_out_wa == True
    ).all():
        _bd = normalize_phone_9d(str(_bnum))
        if _bd:
            _bot_optout_nums.add(_bd)

    # Clientes registrados (teléfono normalizado + RUC)
    try:
        from app.models.client import Client
        clientes_q = db.session.query(Client.phone, Client.dni).filter(
            db.or_(Client.phone.isnot(None), Client.dni.isnot(None))
        ).all()
        nums_clientes = set()
        rucs_clientes = set()
        for phone, dni in clientes_q:
            if phone:
                for tok in re.split(r'[;,]+', str(phone)):
                    n9 = normalize_phone_9d(tok.strip())
                    if n9:
                        nums_clientes.add(n9)
            if dni:
                ruc_clean = re.sub(r'\D', '', str(dni))
                if len(ruc_clean) in (8, 11):
                    rucs_clientes.add(ruc_clean)
    except Exception as _ce:
        log.error('[auto/elegibles] No se pudo verificar exclusión de clientes — '
                  'selección de marketing detenida: %s', _ce)
        return jsonify({
            'ok': False,
            'error': 'No se pudo verificar exclusión de clientes. '
                     'Selección detenida por seguridad.',
        }), 500

    # ── Iterar streaming hasta completar limite elegibles ─────────────────────
    elegibles = []
    for r in rows_q:
        if r.numero in _bot_optout_nums:
            continue
        if r.numero in nums_clientes:
            continue
        if r.ruc and r.ruc in rucs_clientes:
            continue
        elegibles.append(r)
        if len(elegibles) >= limite:
            break

    return jsonify({
        'ok': True,
        'total': len(elegibles),
        'prospectos': [
            {
                'numero':  f'51{r.numero}',   # formato E.164 sin +
                'empresa': r.empresa or '',
                'nombre':  r.nombre or '',
            }
            for r in elegibles
        ],
    })


@wa_prospectos_bp.route('/api/auto/marcar-enviado', methods=['POST'])
@csrf.exempt
def api_auto_marcar_enviado():
    """
    POST /wa-prospectos/api/auto/marcar-enviado
    Autenticación: X-WA-Key
    Body: {numero: '51912345678', wa_id: '...', campana: 'Nov2026-auto'}
    Registra el envío exitoso y actualiza fecha_wa en WaProspectoBase.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data    = request.get_json(silent=True) or {}
    numero  = str(data.get('numero', '')).strip()   # '51912345678'
    wa_id   = str(data.get('wa_id', '')).strip()
    campana = str(data.get('campana', 'auto')).strip()
    compra  = str(data.get('compra', '')).strip()
    venta   = str(data.get('venta', '')).strip()

    if not numero:
        return jsonify({'ok': False, 'error': 'numero requerido'}), 400

    num9 = numero[-9:] if len(numero) >= 9 else numero
    ahora = now_peru()

    # Actualizar WaProspectoBase
    base = WaProspectoBase.query.filter_by(numero=num9).first()
    if base:
        base.fecha_wa      = ahora
        base.wa_validado   = 'con_wa'
        base.actualizado_en = ahora

    # Registrar en WaCampanaProspecto
    nombre  = base.nombre  if base else ''
    empresa = base.empresa if base else ''

    existing = WaCampanaProspecto.query.filter_by(numero=f'+51{num9}', campana=campana).first()
    if not existing:
        db.session.add(WaCampanaProspecto(
            numero           = f'+51{num9}',
            nombre           = nombre,
            empresa          = empresa,
            wa_validado      = 'con_wa',
            fecha_validacion = ahora,
            campana          = campana,
            plantilla        = 'qoricash_precio_dia',
            compra           = compra,
            venta            = venta,
            wa_id            = wa_id or None,
            estado           = 'enviado',
            fecha_envio      = ahora,
            enviado_por      = None,
            creado_en        = ahora,
            actualizado_en   = ahora,
        ))
    else:
        existing.estado      = 'enviado'
        existing.fecha_envio = ahora
        existing.wa_id       = wa_id or existing.wa_id
        existing.actualizado_en = ahora

    # Upsert WaBotSession + WaMessage para que el chat aparezca en /crm/whatsapp
    num_full = f'+51{num9}'
    try:
        sesion = WaBotSession.query.filter_by(numero=num_full).first()
        if not sesion:
            sesion = WaBotSession(
                numero           = num_full,
                nombre           = nombre,
                nombre_guardado  = nombre,
                empresa_guardada = empresa,
                estado           = 'prospecto',
                bot_pausado      = False,
                estado_atencion  = 'resuelto',
            )
            db.session.add(sesion)
        else:
            if not sesion.nombre_guardado:
                sesion.nombre_guardado  = nombre
            if not sesion.empresa_guardada:
                sesion.empresa_guardada = empresa
            # No tocar estado_atencion ni bot_pausado en sesiones existentes

        texto_msg = f'[Auto] Plantilla: qoricash_precio_dia · Compra S/{compra} · Venta S/{venta}'
        db.session.add(WaMessage(
            numero    = num_full,
            nombre    = nombre,
            empresa   = empresa,
            mensaje   = texto_msg,
            direccion = 'saliente',
            wa_id     = wa_id or '',
            origen    = 'campaña',
            created_at= ahora,
        ))
    except Exception as e:
        log.warning(f'[auto/marcar-enviado] No se pudo crear sesión/mensaje para {num_full}: {e}')

    # Upsert Prospecto para que el contacto WA aparezca en /crm/prospectos
    try:
        from app.models.prospecto import Prospecto
        ahora_str = ahora.strftime('%Y-%m-%d %H:%M')
        prospecto = Prospecto.query.filter(
            or_(
                Prospecto.telefono.contains(num9),
                Prospecto.telefono_alt.contains(num9),
                Prospecto.contacto_wa.contains(num9),
            )
        ).first()
        if prospecto:
            # Ya existe — actualizar campos de contacto
            if not prospecto.fecha_primer_contacto:
                prospecto.fecha_primer_contacto = ahora_str
            prospecto.fecha_ultimo_contacto = ahora_str
            prospecto.tipo_ultimo_envio     = 'whatsapp'
            prospecto.num_contactos         = (prospecto.num_contactos or 0) + 1
            if not prospecto.contacto_wa:
                prospecto.contacto_wa = num9
            log.info(f'[auto/marcar-enviado] Prospecto {prospecto.id} actualizado (num_contactos={prospecto.num_contactos})')
        else:
            # No existe en Prospecto — crear desde WaProspectoBase
            prospecto = Prospecto(
                razon_social          = base.empresa if base else empresa,
                ruc                   = base.ruc     if base else None,
                rubro                 = base.rubro   if base else None,
                nombre_contacto       = base.nombre  if base else nombre,
                cargo                 = base.cargo   if base else None,
                email                 = base.email   if base else None,
                telefono              = num9,
                contacto_wa           = num9,
                canal                 = 'whatsapp',
                fuente                = 'wa_prospectos',
                tipo_ultimo_envio     = 'whatsapp',
                fecha_primer_contacto = ahora_str,
                fecha_ultimo_contacto = ahora_str,
                num_contactos         = 1,
            )
            db.session.add(prospecto)
            log.info(f'[auto/marcar-enviado] Prospecto creado para {num9} ({base.empresa if base else empresa})')
    except Exception as e:
        log.warning(f'[auto/marcar-enviado] No se pudo upsert Prospecto para {num9}: {e}')

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error(f'[auto/marcar-enviado] commit error: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500

    return jsonify({'ok': True, 'num9': num9})


@wa_prospectos_bp.route('/api/auto/backfill-primer-contacto', methods=['POST'])
@csrf.exempt
def api_backfill_primer_contacto():
    """
    POST /wa-prospectos/api/auto/backfill-primer-contacto
    Autenticación: X-WA-Key

    Backfill de Prospecto.fecha_primer_contacto para:
      1. Prospectos que respondieron (WaMessage.direccion='entrante')
      2. Prospectos que ya fueron contactados (WaCampanaProspecto.estado='enviado')
    Solo actualiza registros con fecha_primer_contacto vacío.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.prospecto import Prospecto
    ahora = now_peru()
    actualizados = 0
    no_encontrados = 0

    # Recopilar todos los números únicos con actividad WA
    # Fuente 1: mensajes entrantes (clientes que respondieron)
    entrantes = db.session.query(
        WaMessage.numero, db.func.min(WaMessage.created_at).label('primera_vez')
    ).filter(
        WaMessage.direccion == 'entrante'
    ).group_by(WaMessage.numero).all()

    # Fuente 2: campañas enviadas
    enviados = db.session.query(
        WaCampanaProspecto.numero, db.func.min(WaCampanaProspecto.fecha_envio).label('primera_vez')
    ).filter(
        WaCampanaProspecto.estado == 'enviado',
        WaCampanaProspecto.fecha_envio.isnot(None),
    ).group_by(WaCampanaProspecto.numero).all()

    # Merge: por número, usar la fecha más temprana entre ambas fuentes
    fecha_por_num = {}
    for num, fecha in entrantes:
        n = re.sub(r'\D', '', str(num))
        if n.startswith('51') and len(n) == 11:
            n = n[2:]
        if len(n) == 9 and fecha:
            if n not in fecha_por_num or fecha < fecha_por_num[n]:
                fecha_por_num[n] = fecha

    for num, fecha in enviados:
        n = re.sub(r'\D', '', str(num))
        if n.startswith('51') and len(n) == 11:
            n = n[2:]
        if len(n) == 9 and fecha:
            if n not in fecha_por_num or fecha < fecha_por_num[n]:
                fecha_por_num[n] = fecha

    log.info(f'[backfill] {len(fecha_por_num)} números únicos con actividad WA')

    # Pre-cargar índice WaProspectoBase para los números sin Prospecto
    base_index = {b.numero: b for b in WaProspectoBase.query.all()}

    creados = 0
    for num9, fecha_wa in fecha_por_num.items():
        ts = fecha_wa.strftime('%Y-%m-%d %H:%M') if hasattr(fecha_wa, 'strftime') else str(fecha_wa)[:16]

        prospecto = Prospecto.query.filter(
            or_(
                Prospecto.telefono.contains(num9),
                Prospecto.telefono_alt.contains(num9),
                Prospecto.contacto_wa.contains(num9),
            )
        ).first()

        if prospecto:
            if not prospecto.fecha_primer_contacto:
                prospecto.fecha_primer_contacto = ts
                prospecto.tipo_ultimo_envio     = 'whatsapp'
                prospecto.num_contactos         = max(prospecto.num_contactos or 0, 1)
                if not prospecto.contacto_wa:
                    prospecto.contacto_wa = num9
                actualizados += 1
        else:
            # Crear Prospecto desde WaProspectoBase
            base = base_index.get(num9)
            db.session.add(Prospecto(
                razon_social          = base.empresa       if base else '',
                ruc                   = base.ruc           if base else None,
                rubro                 = base.rubro         if base else None,
                nombre_contacto       = base.nombre        if base else '',
                cargo                 = base.cargo         if base else None,
                email                 = base.email         if base else None,
                telefono              = num9,
                contacto_wa           = num9,
                canal                 = 'whatsapp',
                fuente                = 'wa_prospectos',
                tipo_ultimo_envio     = 'whatsapp',
                fecha_primer_contacto = ts,
                fecha_ultimo_contacto = ts,
                num_contactos         = 1,
            ))
            creados += 1

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error(f'[backfill] commit error: {e}')
        return jsonify({'ok': False, 'error': str(e)}), 500

    log.info(f'[backfill] actualizados={actualizados} creados={creados} no_encontrados={no_encontrados}')
    return jsonify({
        'ok': True,
        'numeros_unicos': len(fecha_por_num),
        'actualizados':   actualizados,
        'creados':        creados,
        'no_encontrados': no_encontrados,
    })


# ══════════════════════════════════════════════════════════════════════════════
#  ELEGIBLES SUSCRIPTORES FASE 3B — Para consumo del Worker
# ══════════════════════════════════════════════════════════════════════════════

@wa_prospectos_bp.route('/api/auto/elegibles-suscriptores')
@csrf.exempt
def api_auto_elegibles_suscriptores():
    """
    GET /wa-prospectos/api/auto/elegibles-suscriptores
    Autenticación: X-WA-Key

    Retorna suscriptores activos+verificados para el Worker Fase 3B.
    Estos suscriptores son INDEPENDIENTES de grupos A-E, frecuencia_min_dias
    y max_contactos_sin_respuesta del motor de prospectos.

    El Worker es responsable de:
    - Respetar sus.frecuencia_dias entre envíos (via campo 'frecuencia_dias')
    - Deduplicar con la lista de prospectos (eliminar del prospecto si ya es suscriptor)
    - Mantener presupuesto compartido (via /api/comercial/presupuesto/reservar)
    - Verificar ventana horaria y feriados
    - Respetar WA_MARKETING_ENABLED=false (kill switch)

    Respuesta:
      {ok, total, suscriptores: [{id, numero, nombre, frecuencia, frecuencia_dias,
                                  ultimo_envio, total_enviados, ciclo_actual}]}
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    # Kill switch de marketing — suscriptores también respetan este interruptor
    if os.environ.get('WA_MARKETING_ENABLED', 'true').lower() == 'false':
        return jsonify({'ok': True, 'total': 0, 'suscriptores': [],
                        'motivo': 'WA_MARKETING_ENABLED=false'})

    try:
        from app.services.wa_suscriptor_service import elegibles_suscriptores
        elegibles = elegibles_suscriptores()
        payload = []
        for s in elegibles:
            payload.append({
                'id':             s.id,
                'numero':         s.numero,
                'nombre':         s.nombre,
                'frecuencia':     s.frecuencia,
                'frecuencia_dias': s.frecuencia_dias,
                'ultimo_envio':   s.ultimo_envio.isoformat() if s.ultimo_envio else None,
                'total_enviados': s.total_enviados,
                'ciclo_actual':   s.ciclo_actual,
            })
        return jsonify({'ok': True, 'total': len(payload), 'suscriptores': payload})
    except Exception as _exc:
        log.error('[elegibles-suscriptores] Error: %s', _exc)
        return jsonify({'ok': False, 'error': 'error interno'}), 500
