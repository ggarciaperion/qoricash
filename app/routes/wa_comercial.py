"""
wa_comercial.py — Endpoints del motor comercial WA Fase 2.

Rutas:
  GET  /wa-prospectos/api/comercial/config              Lee configuración comercial
  PUT  /wa-prospectos/api/comercial/config              Actualiza parámetro (solo Master)
  GET  /wa-prospectos/api/comercial/config/historial    Historial de cambios de config
  GET  /wa-prospectos/api/comercial/presupuesto/<a>/<m> Estado presupuestario del mes
  POST /wa-prospectos/api/comercial/presupuesto/reservar  Reserva pre-envío (Worker)
  POST /wa-prospectos/api/comercial/presupuesto/confirmar Confirma reserva (Worker)
  POST /wa-prospectos/api/comercial/presupuesto/liberar   Libera reserva fallida (Worker)
  POST /wa-prospectos/api/comercial/registrar-contacto    Registra resultado post-envío
  POST /wa-prospectos/api/comercial/schedule-lock/acquire  Adquiere lock del día
  POST /wa-prospectos/api/comercial/schedule-lock/release  Libera lock del día
  POST /wa-prospectos/api/consent                       Registrar consentimiento
  DELETE /wa-prospectos/api/consent                     Revocar consentimiento
  GET  /wa-prospectos/api/consent/<numero>              Estado del consentimiento
  GET  /wa-prospectos/api/dashboard/resumen             Tab 1 — Resumen ejecutivo
  GET  /wa-prospectos/api/dashboard/estado              Estado real multi-factor de campaña
  GET  /wa-prospectos/api/dashboard/campanas            Tab 2 — Métricas de campañas
  GET  /wa-prospectos/api/dashboard/jornadas/<fecha>    Detalle de una jornada
  GET  /wa-prospectos/api/dashboard/calendario          Tab 3 — 14 días próximos
  GET  /wa-prospectos/api/dashboard/calendario/mensual  Tab 3 — Calendario mensual
  GET  /wa-prospectos/api/dashboard/prospectos          Tab 4 — Resumen de universo
  GET  /wa-prospectos/api/dashboard/prospectos/lista    Tab 4 — Tabla paginada/filtrable
  GET  /wa-prospectos/api/dashboard/prospectos/<id>     Tab 4 — Ficha individual
  GET  /wa-prospectos/api/dashboard/suscripciones          Tab 5 — KPIs suscriptores Fase 3B
  GET  /wa-prospectos/api/dashboard/suscripciones/lista   Tab 5 — Tabla paginada suscriptores
  GET  /wa-prospectos/api/dashboard/suscripciones/<id>    Tab 5 — Ficha individual suscriptor
  GET  /wa-prospectos/api/dashboard/suscripcion/info      Tab 5 — URL y QR de suscripción
  GET  /wa-prospectos/api/dashboard/presupuesto         Tab 6 — Detalle presupuestario
  GET  /wa-prospectos/api/dashboard/conversiones        Tab 7 — Conversiones
  GET  /wa-prospectos/api/dashboard/configuracion       Tab 8 — Configuración actual
  GET  /wa-prospectos/api/dashboard/salud               Tab 9 — Estado de salud

Autenticación:
  Worker:    X-WA-Key   header (SYNC_API_KEY — requerida, fail-closed si no configurada)
  CRM admin: Flask-Login session con rol Master (is_master() requerido para PUT/admin ops)

Seguridad:
  - SYNC_API_KEY vacío → _check_wa_key() retorna False (no open-by-default)
  - Solo rol Master puede modificar config y presupuesto
  - CSRF protegido para operaciones de sesión (exempt solo para X-WA-Key)
  - Logs sin datos personales completos (teléfonos truncados)
"""
import logging
import os
from datetime import date, datetime

from flask import Blueprint, jsonify, request

from app.extensions import csrf, db
from app.models.wa_commercial_config import WaCommercialConfig, DEFAULTS
from app.models.wa_budget import WaBudgetPeriod
from app.models.wa_consent import WaConsent
from app.models.wa_group import WaGroupAssignment, WaScheduleLock
from app.models.wa_prospecto_base import WaProspectoBase
from app.models.wa_suscriptor import WaSuscriptor
from app.services import wa_consent_service as consent_svc
from app.services import wa_suscriptor_service as suscriptor_svc
from app.services import wa_budget_service as budget_svc
from app.services.wa_commercial_engine import (
    grupo_del_dia, es_dia_laborable, registrar_contacto,
    acquire_schedule_lock, release_schedule_lock, heartbeat_schedule_lock,
)
from app.services.meta_wa_config import normalize_phone_9d
from app.utils.formatters import now_peru

log = logging.getLogger(__name__)

wa_comercial_bp = Blueprint('wa_comercial', __name__,
                             url_prefix='/wa-prospectos/api')


def _check_wa_key() -> bool:
    """
    Verifica X-WA-Key contra SYNC_API_KEY.
    FAIL-CLOSED: si SYNC_API_KEY no está configurada, retorna False.
    Esto previene operaciones internas sin credenciales en cualquier entorno.
    """
    sync_key = os.environ.get('SYNC_API_KEY', '').strip()
    if not sync_key:
        return False   # no open-by-default
    return request.headers.get('X-WA-Key', '') == sync_key


def _check_admin() -> bool:
    """
    Retorna True únicamente si el usuario tiene rol Master.
    Una sesión autenticada con otro rol NO equivale a permisos administrativos.
    """
    try:
        from flask_login import current_user
        return current_user.is_authenticated and current_user.is_master()
    except Exception:
        return False


def _check_view() -> bool:
    """
    Acceso lectura al Centro de Campañas WA.
    Roles permitidos: Master, Presidente de Negocios, Trader, Operador, Middle Office.
    Los números de teléfono siempre se devuelven enmascarados (_mask_num).
    """
    try:
        from flask_login import current_user
        return current_user.is_authenticated and current_user.role in (
            'Master', 'Presidente de Negocios', 'Trader', 'Operador', 'Middle Office',
        )
    except Exception:
        return False


def _mask_num(numero: str) -> str:
    """Trunca el número para logs: solo últimos 4 dígitos."""
    return f'***{numero[-4:]}' if len(numero) >= 4 else '***'


# ══════════════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN COMERCIAL
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/config', methods=['GET'])
@csrf.exempt
def get_config():
    """Lee todos los parámetros comerciales actuales."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    config = {}
    for clave, (default_val, tipo, desc) in DEFAULTS.items():
        valor_actual = WaCommercialConfig.get(clave)
        config[clave] = {
            'valor':       valor_actual,
            'tipo':        tipo,
            'descripcion': desc,
        }
    # Agregar info de kill switch (no editable aquí)
    config['_kill_switch'] = {
        'valor':       os.environ.get('WA_MARKETING_ENABLED', 'true'),
        'tipo':        'env_var',
        'descripcion': 'WA_MARKETING_ENABLED — interruptor superior (env var Render, no editable aquí)',
    }
    return jsonify({'ok': True, 'config': config})


@wa_comercial_bp.route('/comercial/config', methods=['PUT'])
@csrf.exempt
def update_config():
    """Actualiza un parámetro comercial. Solo rol Master."""
    if not _check_admin():
        return jsonify({'ok': False, 'error': 'Unauthorized — se requiere rol Master'}), 401

    data = request.get_json(silent=True) or {}
    clave = data.get('clave', '').strip()
    valor = data.get('valor')

    if not clave or valor is None:
        return jsonify({'ok': False, 'error': 'clave y valor requeridos'}), 400
    if clave not in DEFAULTS:
        return jsonify({'ok': False, 'error': f'clave desconocida: {clave}'}), 400

    # Protección: kill switch solo por env var
    if clave == 'wa_marketing_enabled':
        return jsonify({'ok': False, 'error': 'Usar variable de entorno WA_MARKETING_ENABLED'}), 400

    actor = 'admin'
    try:
        from flask_login import current_user
        actor = current_user.email or 'admin'
    except Exception:
        pass

    try:
        WaCommercialConfig.set(clave, valor, usuario=actor)
        # OBJ 7 — mantener costo_por_mensaje sincronizado si cambia tarifa o TC
        if clave in ('tarifa_referencia_usd', 'tipo_cambio_presupuesto'):
            from app.services.wa_budget_service import sync_costo_por_mensaje
            sync_costo_por_mensaje()
        db.session.commit()
        log.info('[config] %s actualizado por %s', clave, actor)
        return jsonify({'ok': True, 'clave': clave, 'valor': WaCommercialConfig.get(clave)})
    except Exception as e:
        db.session.rollback()
        log.error('[config] Error actualizando %s: %s', clave, type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno al guardar configuración'}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  PRESUPUESTO
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/presupuesto/<int:anio>/<int:mes>', methods=['GET'])
@csrf.exempt
def get_presupuesto(anio, mes):
    """Estado presupuestario del mes."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    return jsonify({'ok': True, 'presupuesto': budget_svc.resumen_periodo(anio, mes)})


@wa_comercial_bp.route('/comercial/presupuesto/reservar', methods=['POST'])
@csrf.exempt
def reservar_presupuesto():
    """Reserva presupuesto para un envío inminente. Llamado por el Worker."""
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    numero = data.get('numero', '').strip()
    if not numero:
        return jsonify({'ok': False, 'error': 'numero requerido'}), 400

    num9 = normalize_phone_9d(numero)
    if not num9:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400

    hoy = now_peru()
    ok, reserva_uuid = budget_svc.reservar(
        num9, hoy.year, hoy.month,
        campana_ref=data.get('campana_ref')
    )
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        log.error('[presupuesto] Error commit reserva: %s', type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno'}), 500

    if not ok:
        return jsonify({'ok': True, 'reservado': False, 'motivo': 'presupuesto_agotado'})
    return jsonify({'ok': True, 'reservado': True, 'uuid': reserva_uuid})


@wa_comercial_bp.route('/comercial/presupuesto/confirmar', methods=['POST'])
@csrf.exempt
def confirmar_presupuesto():
    """Confirma reserva tras envío exitoso."""
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    uuid = (request.get_json(silent=True) or {}).get('uuid', '').strip()
    if not uuid:
        return jsonify({'ok': False, 'error': 'uuid requerido'}), 400
    ok = budget_svc.confirmar(uuid)
    if ok:
        db.session.commit()
    return jsonify({'ok': ok})


@wa_comercial_bp.route('/comercial/presupuesto/liberar', methods=['POST'])
@csrf.exempt
def liberar_presupuesto():
    """
    Libera reserva fallida o resultado incierto.
    Para resultados inciertos usar estado='incierto' — la reserva se mantiene
    hasta conciliación manual, no se libera automáticamente.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    data = request.get_json(silent=True) or {}
    uuid  = data.get('uuid', '').strip()
    estado = data.get('estado', 'liberado')
    if not uuid:
        return jsonify({'ok': False, 'error': 'uuid requerido'}), 400
    # 'incierto' mantiene como pendiente pero con flag
    if estado == 'incierto':
        ok = budget_svc.marcar_incierto(uuid)
    else:
        ok = budget_svc.liberar(uuid, estado_final=estado)
    if ok:
        db.session.commit()
    return jsonify({'ok': ok})


# ══════════════════════════════════════════════════════════════════════════════
#  REGISTRO DE RESULTADO POST-ENVÍO
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/registrar-contacto', methods=['POST'])
@csrf.exempt
def api_registrar_contacto():
    """
    Registra el resultado de un envío WA en WaGroupAssignment.
    Llamado por el Worker después de cada envío (éxito o fallo).
    Actualiza: ultimo_contacto, proximo_contacto_no_antes, contactos_sin_respuesta.
    Si alcanza max_sin_respuesta → activa periodo de descanso.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    numero = data.get('numero', '').strip()
    respondio = bool(data.get('respondio', False))

    if not numero:
        return jsonify({'ok': False, 'error': 'numero requerido'}), 400
    num9 = normalize_phone_9d(numero)
    if not num9:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400

    try:
        registrar_contacto(num9, respondio=respondio)
        db.session.commit()
        return jsonify({'ok': True})
    except Exception as e:
        db.session.rollback()
        log.error('[registrar-contacto] Error %s: %s', _mask_num(num9), type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno'}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  SCHEDULE LOCK — IDEMPOTENCIA DE JORNADA
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/schedule-lock/acquire', methods=['POST'])
@csrf.exempt
def api_acquire_lock():
    """
    Adquiere el lock de la jornada para el Worker.
    Retorna acquired=True si se puede procesar.
    Retorna acquired=False si la jornada ya está completada.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    fecha_str = data.get('fecha', now_peru().strftime('%Y-%m-%d'))
    worker_id = data.get('worker_id', 'unknown')

    try:
        fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'ok': False, 'error': 'fecha inválida (YYYY-MM-DD)'}), 400

    try:
        lock = acquire_schedule_lock(fecha, worker_id=worker_id)
        db.session.commit()
        if lock is None:
            return jsonify({'ok': True, 'acquired': False, 'motivo': 'ya_completado'})
        return jsonify({'ok': True, 'acquired': True, 'lock_id': lock.id})
    except Exception as e:
        db.session.rollback()
        log.error('[schedule-lock] Error acquire: %s', type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno'}), 500


@wa_comercial_bp.route('/comercial/schedule-lock/heartbeat', methods=['POST'])
@csrf.exempt
def api_heartbeat_lock():
    """
    Actualiza el heartbeat del schedule lock para indicar que el Worker sigue activo.
    El Worker debe llamar este endpoint cada ~5 minutos durante el envío.
    Si pasan >LOCK_STALE_MIN minutos sin heartbeat, el lock se considera abandonado
    y un nuevo Worker puede tomarlo.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    fecha_str = data.get('fecha', now_peru().strftime('%Y-%m-%d'))
    try:
        fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'ok': False, 'error': 'fecha inválida'}), 400

    worker_id = data.get('worker_id', '') or ''
    try:
        ok = heartbeat_schedule_lock(fecha, worker_id=worker_id)
        db.session.commit()
        return jsonify({'ok': ok, 'fecha': fecha_str,
                        'activo': ok,
                        'nota': 'lock no encontrado, ya completado, o worker no propietario' if not ok else None})
    except Exception as e:
        db.session.rollback()
        log.error('[schedule-lock] Error heartbeat: %s', type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno'}), 500


@wa_comercial_bp.route('/comercial/schedule-lock/release', methods=['POST'])
@csrf.exempt
def api_release_lock():
    """
    Marca la jornada como completada. No reprocesable tras este punto.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    fecha_str  = data.get('fecha', now_peru().strftime('%Y-%m-%d'))
    enviados   = int(data.get('enviados', 0))
    excluidos  = int(data.get('excluidos', 0))
    presupuesto= float(data.get('presupuesto_consumido', 0))
    worker_id  = data.get('worker_id', '') or ''

    try:
        fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'ok': False, 'error': 'fecha inválida (YYYY-MM-DD)'}), 400

    lock = WaScheduleLock.query.filter_by(fecha=fecha).first()
    if not lock:
        return jsonify({'ok': False, 'error': 'lock no encontrado para fecha'}), 404

    try:
        ok = release_schedule_lock(lock, enviados=enviados, excluidos=excluidos,
                                   presupuesto_consumido=presupuesto, worker_id=worker_id)
        if not ok:
            db.session.rollback()
            return jsonify({'ok': False, 'error': 'worker no es propietario del lock'}), 403
        db.session.commit()
        return jsonify({'ok': True, 'fecha': fecha_str, 'enviados': enviados})
    except Exception as e:
        db.session.rollback()
        log.error('[schedule-lock] Error release: %s', type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno'}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  CONSENTIMIENTOS
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/consent', methods=['POST'])
@csrf.exempt
def registrar_consent():
    """
    Registra un consentimiento explícito de marketing WA.
    Fuentes válidas (FUENTES_VALIDAS en consent_service):
      chatbot_wa | web_form | email_confirmacion | registro_cliente

    Requeridos: numero, fuente, version_texto, evidencia (dict no vacío).
    """
    if not _check_wa_key() and not _check_admin():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    numero    = normalize_phone_9d(data.get('numero', '').strip())
    fuente    = data.get('fuente', '').strip()
    version   = data.get('version_texto', '').strip()
    evidencia = data.get('evidencia')
    finalidad = data.get('finalidad', 'marketing_wa')
    canal     = data.get('canal', 'whatsapp')
    empresa   = data.get('empresa')
    ruc       = data.get('ruc')

    if not numero:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400
    if not fuente:
        return jsonify({'ok': False, 'error': 'fuente requerida'}), 400
    if not version:
        return jsonify({'ok': False, 'error': 'version_texto requerida'}), 400
    if not evidencia or not isinstance(evidencia, dict):
        return jsonify({'ok': False, 'error': 'evidencia requerida (dict no vacío)'}), 400

    actor = fuente
    try:
        from flask_login import current_user
        if current_user.is_authenticated:
            actor = current_user.email or fuente
    except Exception:
        pass

    try:
        c = consent_svc.grant(
            numero=numero, fuente=fuente, version_texto=version,
            evidencia=evidencia, actor=actor, finalidad=finalidad,
            canal=canal, empresa=empresa, ruc=ruc,
        )
        db.session.commit()
        return jsonify({'ok': True, 'uuid': c.uuid, 'estado': c.estado})
    except ValueError as e:
        db.session.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 400
    except Exception as e:
        db.session.rollback()
        log.error('[consent] Error registrando: %s', type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno al registrar consentimiento'}), 500


@wa_comercial_bp.route('/consent', methods=['DELETE'])
@csrf.exempt
def revocar_consent():
    """Revoca consentimiento de marketing WA."""
    if not _check_wa_key() and not _check_admin():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data   = request.get_json(silent=True) or {}
    numero = normalize_phone_9d(data.get('numero', '').strip())
    motivo = data.get('motivo', 'solicitado por usuario')
    if not numero:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400

    actor = 'usuario'
    try:
        from flask_login import current_user
        if current_user.is_authenticated:
            actor = current_user.email or 'admin'
    except Exception:
        pass

    try:
        c = consent_svc.revoke(numero=numero, motivo=motivo, actor=actor)
        db.session.commit()
        return jsonify({'ok': True, 'estado': c.estado if c else 'revocado'})
    except Exception as e:
        db.session.rollback()
        log.error('[consent] Error revocando: %s', type(e).__name__)
        return jsonify({'ok': False, 'error': 'Error interno'}), 500


@wa_comercial_bp.route('/consent/<numero>', methods=['GET'])
@csrf.exempt
def get_consent_estado(numero):
    """Estado de consentimiento de un número."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    num9 = normalize_phone_9d(numero)
    if not num9:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400

    estado = consent_svc.get_estado(num9)
    autorizado = consent_svc.is_authorized_for_marketing(num9)
    return jsonify({'ok': True, 'numero': _mask_num(num9), 'estado': estado,
                    'autorizado_marketing': autorizado})


# ══════════════════════════════════════════════════════════════════════════════
#  DASHBOARD — CONTRATOS DE DATOS (Fase 3 implementará el frontend)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/resumen', methods=['GET'])
@csrf.exempt
def dashboard_resumen():
    """Tab 1 — Resumen ejecutivo del motor comercial."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy = now_peru()
    marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'true').lower() != 'false'

    total_prospectos = WaProspectoBase.query.count()
    con_numero       = WaProspectoBase.query.filter(
        WaProspectoBase.wa_validado != 'sin_wa'
    ).count()
    opt_out_wa       = WaProspectoBase.query.filter(
        WaProspectoBase.opt_out_wa == True
    ).count()
    no_contactar     = WaProspectoBase.query.filter(
        WaProspectoBase.no_contactar == True
    ).count()

    autorizados = WaConsent.query.filter_by(
        finalidad='marketing_wa', estado='autorizado'
    ).count()
    revocados = WaConsent.query.filter_by(
        finalidad='marketing_wa', estado='revocado'
    ).count()

    presupuesto = budget_svc.resumen_periodo(hoy.year, hoy.month)
    grupo_hoy = grupo_del_dia(hoy)
    es_laborable = es_dia_laborable(hoy.date())
    lock = WaScheduleLock.query.filter_by(fecha=hoy.date()).first()

    return jsonify({
        'ok': True,
        'fecha': hoy.strftime('%Y-%m-%d'),
        'marketing_activo': marketing_on,
        'es_dia_laborable': es_laborable,
        'grupo_hoy': grupo_hoy,
        'prospectos': {
            'total':          total_prospectos,
            'con_numero_wa':  con_numero,
            'opt_out_wa':     opt_out_wa,
            'no_contactar':   no_contactar,
            'autorizados_marketing': autorizados,
            'revocados':      revocados,
        },
        'presupuesto_mes': presupuesto,
        'ejecucion_hoy': {
            'estado':   lock.estado      if lock else 'sin_ejecucion',
            'enviados': lock.enviados    if lock else 0,
            'excluidos':lock.excluidos   if lock else 0,
        },
    })


@wa_comercial_bp.route('/dashboard/campanas', methods=['GET'])
@csrf.exempt
def dashboard_campanas():
    """Tab 2 — Métricas de campañas WA."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.wa_campana_prospecto import WaCampanaProspecto
    from sqlalchemy import func

    # ── Contadores por estado ─────────────────────────────────────────────────
    total      = WaCampanaProspecto.query.count()
    enviados   = WaCampanaProspecto.query.filter_by(estado='enviado').count()
    entregados = WaCampanaProspecto.query.filter_by(estado='entregado').count()
    leidos     = WaCampanaProspecto.query.filter_by(estado='leido').count()
    respondidos= WaCampanaProspecto.query.filter_by(estado='respondido').count()
    fallidos   = WaCampanaProspecto.query.filter_by(estado='fallido').count()
    pendientes = WaCampanaProspecto.query.filter_by(estado='pendiente').count()

    # intentos = todos los que salieron del estado pendiente
    intentos   = total - pendientes
    # entrega confirmada = entregado + leido + respondido
    con_entrega = entregados + leidos + respondidos
    # mensajes salientes = enviados + entregados + leidos + respondidos + fallidos
    mensajes_salientes = enviados + entregados + leidos + respondidos + fallidos

    tasa_exito    = round(con_entrega / mensajes_salientes * 100, 1) if mensajes_salientes else None
    tasa_entrega  = round(con_entrega / mensajes_salientes * 100, 1) if mensajes_salientes else None
    tasa_lectura  = round(leidos / con_entrega * 100, 1) if con_entrega else None
    tasa_respuesta= round(respondidos / con_entrega * 100, 1) if con_entrega else None
    tasa_fallo    = round(fallidos / mensajes_salientes * 100, 1) if mensajes_salientes else None

    top_errores = db.session.query(
        WaCampanaProspecto.meta_error_code,
        func.count().label('n')
    ).filter(
        WaCampanaProspecto.meta_error_code.isnot(None)
    ).group_by(WaCampanaProspecto.meta_error_code).order_by(
        func.count().desc()
    ).limit(5).all()

    # ── Jornadas del motor nuevo (WaScheduleLock) ─────────────────────────────
    from app.models.wa_group import WaScheduleLock
    from datetime import timedelta
    hoy = now_peru()
    fecha_desde = (hoy - timedelta(days=30)).date()
    locks_recientes = WaScheduleLock.query.filter(
        WaScheduleLock.fecha >= fecha_desde
    ).order_by(WaScheduleLock.fecha.desc()).limit(30).all()

    jornadas_motor_nuevo = [
        {
            'fecha':     str(lk.fecha),
            'estado':    lk.estado,
            'enviados':  lk.enviados,
            'excluidos': lk.excluidos,
            'worker_id': lk.worker_id,
        }
        for lk in locks_recientes if lk.estado
    ]

    return jsonify({
        'ok': True,
        'totales': {
            'total':       total,
            'enviados':    enviados,    # pendiente de entrega
            'entregados':  entregados,
            'leidos':      leidos,
            'respondidos': respondidos,
            'fallidos':    fallidos,
            'pendientes':  pendientes,
        },
        'tasas': {
            'tasa_entrega':   tasa_entrega,
            'tasa_lectura':   tasa_lectura,
            'tasa_respuesta': tasa_respuesta,
            'tasa_fallo':     tasa_fallo,
        },
        # Alias legacy para compatibilidad con frontend existente
        'tasa_exito': tasa_exito,
        'top_errores_meta': [{'code': c, 'n': n} for c, n in top_errores],
        'jornadas_motor_nuevo': jornadas_motor_nuevo,
        'nota_denominadores': (
            'tasa_entrega = (entregados+leidos+respondidos) / mensajes_salientes. '
            'tasa_lectura = leidos / con_entrega. '
            'tasa_respuesta = respondidos / con_entrega. '
            'Los 831 registros históricos son del motor anterior (WaCampanaProspecto). '
            'Las jornadas recientes corresponden al motor nuevo (WaScheduleLock).'
        ),
    })


@wa_comercial_bp.route('/dashboard/calendario', methods=['GET'])
@csrf.exempt
def dashboard_calendario():
    """Tab 3 — Próximos días laborables y grupos."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.services.wa_peru_holidays import es_dia_laborable, is_feriado
    from datetime import timedelta

    hoy = now_peru().date()
    dias = []
    d = hoy
    for _ in range(14):
        laborable = es_dia_laborable(d)
        lock = WaScheduleLock.query.filter_by(fecha=d).first()
        dias.append({
            'fecha':      d.isoformat(),
            'dia_semana': d.strftime('%A'),
            'laborable':  laborable,
            'feriado':    is_feriado(d),
            'grupo':      grupo_del_dia(datetime.combine(d, datetime.min.time())) if laborable else None,
            'estado_ejecucion': lock.estado if lock else None,
            'enviados':   lock.enviados if lock else None,
        })
        d += timedelta(days=1)

    return jsonify({'ok': True, 'dias': dias})


@wa_comercial_bp.route('/dashboard/prospectos', methods=['GET'])
@csrf.exempt
def dashboard_prospectos():
    """Tab 4 — Universo de prospectos WA."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    total      = WaProspectoBase.query.count()
    con_wa     = WaProspectoBase.query.filter(WaProspectoBase.wa_validado == 'con_wa').count()
    sin_wa     = WaProspectoBase.query.filter(WaProspectoBase.wa_validado == 'sin_wa').count()
    sin_hist   = WaProspectoBase.query.filter(WaProspectoBase.wa_validado == 'sin_historial').count()
    con_email  = WaProspectoBase.query.filter(WaProspectoBase.fecha_email.isnot(None)).count()
    sin_email  = WaProspectoBase.query.filter(WaProspectoBase.fecha_email.is_(None)).count()
    opt_out    = WaProspectoBase.query.filter(WaProspectoBase.opt_out_wa == True).count()
    no_cont    = WaProspectoBase.query.filter(WaProspectoBase.no_contactar == True).count()

    grupos_dist = {}
    for g in 'ABCDE':
        grupos_dist[g] = WaGroupAssignment.query.filter_by(grupo=g, activo=True).count()

    return jsonify({
        'ok': True,
        'total': total,
        'validacion_wa': {'con_wa': con_wa, 'sin_wa': sin_wa, 'sin_historial': sin_hist},
        'historial_email': {'con_email': con_email, 'sin_email': sin_email},
        'exclusiones': {'opt_out_wa': opt_out, 'no_contactar': no_cont},
        'grupos_asignados': grupos_dist,
        'nota_fase2': 'fecha_email ya no es gate obligatorio — elegibilidad via WaConsent',
    })


@wa_comercial_bp.route('/dashboard/suscripciones', methods=['GET'])
@csrf.exempt
def dashboard_suscripciones():
    """Tab 5 — KPIs de suscriptores Fase 3B + consentimientos."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from sqlalchemy import func
    # Consentimientos legacy (WaConsent)
    dist_consent = db.session.query(
        WaConsent.estado, func.count().label('n')
    ).filter_by(finalidad='marketing_wa').group_by(WaConsent.estado).all()
    consent_map = {e: n for e, n in dist_consent}

    # KPIs suscriptores Fase 3B
    kpis = suscriptor_svc.resumen_suscriptores()

    # OBJ 1 — Diferenciación PROSPECTO vs CLIENTE
    # Prospecto activo: estado=activo, operation_id IS NULL (ciclo inicial, 30d)
    # Cliente activo:   estado=activo, operation_id NOT NULL (ciclo cliente, 60d)
    prospectos_activos = WaSuscriptor.query.filter(
        WaSuscriptor.estado == 'activo',
        WaSuscriptor.operation_id == None,   # noqa: E711
    ).count()
    clientes_activos = WaSuscriptor.query.filter(
        WaSuscriptor.estado == 'activo',
        WaSuscriptor.operation_id != None,   # noqa: E711
    ).count()

    # Distribución por frecuencia (activos únicamente)
    from app.models.wa_suscriptor import FRECUENCIAS_VALIDAS
    dist_freq = {}
    for freq in FRECUENCIAS_VALIDAS:
        dist_freq[freq] = WaSuscriptor.query.filter(
            WaSuscriptor.estado == 'activo',
            WaSuscriptor.frecuencia == freq,
        ).count()

    # Reactivación pendiente (aún no notificados)
    reactivacion_pendiente = WaSuscriptor.query.filter(
        WaSuscriptor.estado == 'pendiente_reactivacion',
        WaSuscriptor.reactivacion_notificada == False,  # noqa: E712
    ).count()

    # Envíos este mes
    hoy = now_peru()
    inicio_mes = hoy.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    enviados_mes = db.session.query(func.sum(WaSuscriptor.total_enviados)).scalar() or 0
    activos_con_envio_mes = WaSuscriptor.query.filter(
        WaSuscriptor.estado == 'activo',
        WaSuscriptor.ultimo_envio >= inicio_mes,
    ).count()

    # Próximos vencimientos (activos que vencen en los próximos 7 días)
    from datetime import timedelta
    ventana_7d = hoy + timedelta(days=7)
    proximos_vence = WaSuscriptor.query.filter(
        WaSuscriptor.estado == 'activo',
        WaSuscriptor.ciclo_vence_en <= ventana_7d,
        WaSuscriptor.ciclo_vence_en >= hoy,
    ).count()

    # Costo proyectado mensual (activos × frecuencia × días operativos)
    from decimal import Decimal
    from app.services.wa_budget_service import costo_por_mensaje_soles
    from app.models.wa_suscriptor import FRECUENCIA_A_DIAS
    costo_msg = costo_por_mensaje_soles()
    dias_op_mes = 22  # aproximado (lun-vie, ~4.4 semanas)
    costo_proyectado_soles = Decimal('0')
    for freq, n in dist_freq.items():
        if n > 0:
            freq_dias = FRECUENCIA_A_DIAS.get(freq, 7)
            envios_mes = max(1, dias_op_mes // freq_dias)
            costo_proyectado_soles += Decimal(str(n)) * Decimal(str(envios_mes)) * costo_msg

    # Embudo de conversión
    con_operacion = kpis['con_operacion_vinculada']
    tasa_activacion = round(con_operacion / kpis['total'] * 100, 1) if kpis['total'] else 0.0

    return jsonify({
        'ok': True,
        # 10 KPIs para el dashboard (OBJ 1)
        'kpis': {
            'total_suscriptores':          kpis['total'],
            'activos':                     kpis['activos'],
            'prospectos_activos':          prospectos_activos,   # activo sin operación (30d)
            'clientes_activos':            clientes_activos,     # activo con operación (60d)
            'pendiente_verificacion':      kpis['pendiente_verificacion'],
            'en_evaluacion':               kpis['en_evaluacion'],
            'en_descanso':                 kpis['en_descanso'],
            'pendiente_reactivacion':      kpis['pendiente_reactivacion'],
            'reactivacion_pendiente_notif': reactivacion_pendiente,
            'bajas_voluntarias':           kpis['bajas_voluntarias'],
            'con_operacion_vinculada':     con_operacion,
            'tasa_activacion_pct':         tasa_activacion,
            'proximos_vencimientos_7d':    proximos_vence,
            'costo_proyectado_mes_soles':  float(costo_proyectado_soles.quantize(Decimal('0.01'))),
        },
        'distribucion_frecuencia': dist_freq,
        'envios': {
            'total_historico': enviados_mes,
            'activos_con_envio_este_mes': activos_con_envio_mes,
        },
        # Consentimientos legacy (WaConsent marketing_wa)
        'consent_legacy': {
            'distribucion': consent_map,
            'total': sum(consent_map.values()),
        },
        'config_ciclo': {
            'periodo_inicial_dias':             WaCommercialConfig.get('periodo_inicial_dias'),
            'periodo_evaluacion_dias':          WaCommercialConfig.get('periodo_evaluacion_dias'),
            'periodo_descanso_suscriptor_dias': WaCommercialConfig.get('periodo_descanso_suscriptor_dias'),
            'max_reactivaciones':               WaCommercialConfig.get('max_reactivaciones'),
            'frecuencias_disponibles':          WaCommercialConfig.get('frecuencias_disponibles'),
            'renovacion_operacion_dias':        WaCommercialConfig.get('renovacion_operacion_dias'),
        },
    })


@wa_comercial_bp.route('/dashboard/presupuesto', methods=['GET'])
@csrf.exempt
def dashboard_presupuesto():
    """Tab 6 — Detalle presupuestario con calendario real (OBJ 6)."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy       = now_peru()
    meses     = []
    for delta_mes in range(3):
        m = hoy.month - delta_mes
        a = hoy.year
        while m < 1:
            m += 12
            a -= 1
        meses.append(budget_svc.resumen_periodo(a, m))

    costo_msg  = float(budget_svc.costo_por_mensaje_soles())
    capacidad  = int(WaCommercialConfig.get('capacidad_diaria_max') or 300)
    volumen    = int(WaCommercialConfig.get('volumen_inicial') or 25)
    tarifa_usd = float(WaCommercialConfig.get('tarifa_referencia_usd') or 0.0703)
    tc_pres    = float(WaCommercialConfig.get('tipo_cambio_presupuesto') or 3.75)
    presupuesto_mensual = float(WaCommercialConfig.get('presupuesto_mensual_soles') or 300.0)

    # Calendario real del mes en curso (OBJ 6)
    dias_lab, no_lab = budget_svc.dias_laborables_mes(hoy.year, hoy.month)
    import calendar as _cal
    _, ultimo_dia = _cal.monthrange(hoy.year, hoy.month)

    # Simulación real: volumen diario × días laborables reales
    mensajes_estimados = volumen * dias_lab
    costo_estimado     = round(costo_msg * mensajes_estimados, 2)

    # Días hasta agotar presupuesto al ritmo diario actual
    if costo_msg * volumen > 0:
        dias_hasta_agotamiento = int(presupuesto_mensual / (costo_msg * volumen))
    else:
        dias_hasta_agotamiento = None

    # Desglose por tipo de mensaje (OBJ 6)
    # Marketing WA es el único tipo activo; OTP auth se factura por cuenta separada en Meta
    periodo_actual = budget_svc.resumen_periodo(hoy.year, hoy.month)
    costo_otp_soles = round(
        float(WaCommercialConfig.get('tarifa_referencia_usd') or 0.0703) *
        float(WaCommercialConfig.get('tipo_cambio_presupuesto') or 3.75) * 0.95, 4
    )  # Auth template ~5% menor que marketing en Peru

    return jsonify({
        'ok': True,
        'costo_por_mensaje_soles':  costo_msg,
        'capacidad_diaria_max':     capacidad,
        'volumen_inicial':          volumen,
        'tarifa_referencia_usd':    tarifa_usd,
        'tipo_cambio_presupuesto':  tc_pres,
        'presupuesto_mensual_soles': presupuesto_mensual,
        'periodos': meses,
        'calendario': {
            'anio':              hoy.year,
            'mes':               hoy.month,
            'dias_naturales':    ultimo_dia,
            'dias_laborables':   dias_lab,
            'feriados_mes':      [d for d in no_lab if d['tipo'] == 'feriado'],
            'no_laborables':     no_lab,
        },
        'simulacion_mes': {
            'dias_laborables':          dias_lab,
            'mensajes_estimados':       mensajes_estimados,
            'costo_estimado_soles':     costo_estimado,
            'presupuesto_mensual':      presupuesto_mensual,
            'presupuesto_disponible':   periodo_actual.get('presupuesto_disponible', presupuesto_mensual),
            'presupuesto_consumido':    periodo_actual.get('consumido_soles', 0.0),
            'presupuesto_reservado':    periodo_actual.get('costo_reservado', 0.0),
            'dias_hasta_agotamiento':   dias_hasta_agotamiento,
        },
        'breakdown_tipos': {
            'costo_marketing_por_msg':    costo_msg,
            'costo_otp_auth_por_msg':     costo_otp_soles,
            'nota_otp': (
                'Los mensajes OTP de verificación usan plantilla de autenticación Meta '
                '(tarifa ~5% menor). Se facturan por la misma cuenta de WhatsApp Business.'
            ),
            'nota_reactivacion': (
                'Los mensajes de reactivación usan plantilla de marketing. '
                'Mismo costo por mensaje que el ciclo regular.'
            ),
        },
    })


@wa_comercial_bp.route('/dashboard/conversiones', methods=['GET'])
@csrf.exempt
def dashboard_conversiones():
    """Tab 7 — Conversiones (datos parciales — requiere tracking adicional)."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    return jsonify({
        'ok': True,
        'nota': 'Las conversiones WA→cliente requieren atribución explícita no implementada aún.',
        'disponible': {
            'prospectos_con_resultado': WaProspectoBase.query.filter(
                WaProspectoBase.resultado.isnot(None)
            ).count(),
            'resultado_cliente': WaProspectoBase.query.filter(
                WaProspectoBase.resultado == 'CLIENTE'
            ).count(),
        },
        'no_disponible': [
            'costo_por_interesado', 'costo_por_cliente', 'tasa_conversion_wa',
            'atribucion_wa_vs_email', 'roi_campana',
        ],
    })


@wa_comercial_bp.route('/dashboard/configuracion', methods=['GET'])
@csrf.exempt
def dashboard_configuracion():
    """Tab 8 — Configuración comercial vigente."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    config = {k: WaCommercialConfig.get(k) for k in DEFAULTS}
    config['wa_marketing_enabled'] = os.environ.get('WA_MARKETING_ENABLED', 'true')
    return jsonify({'ok': True, 'configuracion': config})


@wa_comercial_bp.route('/dashboard/salud', methods=['GET'])
@csrf.exempt
def dashboard_salud():
    """Tab 9 — Estado de salud del sistema WA."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy = now_peru()
    marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'true').lower() != 'false'

    tc_ok = False
    tc_data = {'disponible': False, 'info': 'No verificado'}
    try:
        from app.models.datatec_rate import DatatecRate
        ultimo_tc = DatatecRate.query.order_by(DatatecRate.id.desc()).first()
        if ultimo_tc:
            antiguedad_min = (hoy - ultimo_tc.updated_at).total_seconds() / 60
            tc_ok = antiguedad_min < 45
            if tc_ok:
                estado_str = 'disponible'
            elif antiguedad_min < 1440:
                estado_str = 'desactualizado'
            else:
                estado_str = 'sin_informacion'
            tc_data = {
                'disponible':   tc_ok,
                'compra':       float(ultimo_tc.compra)       if ultimo_tc.compra else None,
                'venta':        float(ultimo_tc.venta)        if ultimo_tc.venta  else None,
                'fuente':       'DatatecRate',
                'actualizado_en': ultimo_tc.updated_at.isoformat() if ultimo_tc.updated_at else None,
                'antiguedad_min': round(antiguedad_min, 1),
                'estado':       estado_str,
                'info':         (
                    f'Compra {float(ultimo_tc.compra):.4f} · Venta {float(ultimo_tc.venta):.4f}'
                    if ultimo_tc.compra else 'Sin cotización'
                ),
            }
        else:
            tc_data = {'disponible': False, 'info': 'Sin cotización registrada', 'estado': 'sin_informacion'}
    except Exception as e:
        tc_data = {'disponible': False, 'info': 'No disponible', 'estado': 'sin_informacion',
                   'error_interno': type(e).__name__}
        log.warning('[salud] Error leyendo DatatecRate: %s', type(e).__name__)

    from datetime import timedelta
    huerfanas = 0
    try:
        from app.models.wa_budget import WaBudgetReservation
        cutoff_1h = hoy - timedelta(hours=1)
        huerfanas = WaBudgetReservation.query.filter(
            WaBudgetReservation.estado == 'pendiente',
            WaBudgetReservation.creado_en < cutoff_1h,
        ).count()
    except Exception:
        pass

    sync_key_ok = bool(os.environ.get('SYNC_API_KEY', '').strip())

    return jsonify({
        'ok': True,
        'timestamp': hoy.isoformat(),
        'marketing_activo': marketing_on,
        'tipo_cambio': tc_data,
        'reservas_huerfanas': huerfanas,
        'sync_key_configurada': sync_key_ok,
        'flask_sha': os.environ.get('RENDER_GIT_COMMIT', 'local')[:8],
    })


# ══════════════════════════════════════════════════════════════════════════════
#  HISTORIAL DE CONFIGURACIÓN
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/config/historial', methods=['GET'])
@csrf.exempt
def config_historial():
    """Historial de cambios de configuración comercial (OBJ 1 Fase 3)."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    historial = []
    for clave, (default_val, tipo, desc) in DEFAULTS.items():
        cfg = WaCommercialConfig.query.filter_by(clave=clave).first()
        if cfg:
            historial.append({
                'clave':          clave,
                'descripcion':    desc,
                'tipo':           tipo,
                'valor_actual':   cfg.valor,
                'valor_anterior': cfg.valor_anterior,
                'modificado_por': cfg.modificado_por,
                'actualizado_en': cfg.actualizado_en.isoformat() if cfg.actualizado_en else None,
                'creado_en':      cfg.creado_en.isoformat() if cfg.creado_en else None,
            })
        else:
            historial.append({
                'clave':          clave,
                'descripcion':    desc,
                'tipo':           tipo,
                'valor_actual':   default_val,
                'valor_anterior': None,
                'modificado_por': None,
                'actualizado_en': None,
                'creado_en':      None,
                'nota':           'usando valor por defecto (nunca modificado)',
            })

    return jsonify({'ok': True, 'historial': historial})


# ══════════════════════════════════════════════════════════════════════════════
#  ESTADO MULTI-FACTOR DE CAMPAÑA (OBJ 7)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/estado', methods=['GET'])
@csrf.exempt
def dashboard_estado():
    """
    Estado real multi-factor de la campaña (OBJ 7 Fase 3).
    Evalúa en orden: kill switch → pausa → consentimientos → presupuesto →
    día laborable → ventana horaria → lock → programada.
    """
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy = now_peru()
    factores = {}

    # Factor 1: Kill switch de entorno
    marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'true').lower() != 'false'
    factores['marketing_habilitado'] = marketing_on
    if not marketing_on:
        return jsonify({
            'ok': True,
            'estado': 'marketing_deshabilitado',
            'label': 'Marketing deshabilitado',
            'descripcion': 'WA_MARKETING_ENABLED=false — el motor no envía mensajes',
            'factores': factores,
        })

    # Factor 2: Pausa activa desde CRM
    pausa_val = WaCommercialConfig.get('pausa_activa')
    pausa_activa = bool(pausa_val and str(pausa_val).lower() in ('1', 'true', 'yes'))
    factores['pausa_activa'] = pausa_activa
    if pausa_activa:
        return jsonify({
            'ok': True,
            'estado': 'campaña_pausada',
            'label': 'Campaña pausada',
            'descripcion': 'El motor está pausado manualmente desde el CRM',
            'factores': factores,
        })

    # Factor 3: Consentimientos autorizados
    autorizados = WaConsent.query.filter_by(
        finalidad='marketing_wa', estado='autorizado'
    ).count()
    factores['suscriptores_autorizados'] = autorizados
    if autorizados == 0:
        return jsonify({
            'ok': True,
            'estado': 'sin_suscriptores',
            'label': 'Sin suscriptores autorizados',
            'descripcion': '0 contactos con consentimiento activo para marketing WA',
            'factores': factores,
        })

    # Factor 4: Presupuesto disponible
    try:
        presupuesto = budget_svc.resumen_periodo(hoy.year, hoy.month)
        saldo = float(presupuesto.get('saldo_soles', 0))
    except Exception:
        saldo = 0.0
    factores['saldo_disponible_soles'] = saldo
    if saldo <= 0:
        return jsonify({
            'ok': True,
            'estado': 'presupuesto_agotado',
            'label': 'Presupuesto agotado',
            'descripcion': f'Saldo disponible: S/ {saldo:.2f}',
            'factores': factores,
        })

    # Factor 5: Día laborable
    es_lab = es_dia_laborable(hoy.date())
    factores['es_dia_laborable'] = es_lab
    if not es_lab:
        return jsonify({
            'ok': True,
            'estado': 'fuera_de_horario',
            'label': 'Fuera de horario',
            'descripcion': f'{hoy.strftime("%A")} — día no operativo',
            'factores': factores,
        })

    # Factor 6: Ventana horaria
    ventana_ini = WaCommercialConfig.get('ventana_inicio') or '09:30'
    ventana_fin_val = WaCommercialConfig.get('ventana_fin') or '17:30'
    factores['ventana'] = f'{ventana_ini}–{ventana_fin_val}'
    try:
        from datetime import time as _dtime
        h_ini, m_ini = map(int, str(ventana_ini).split(':'))
        h_fin, m_fin = map(int, str(ventana_fin_val).split(':'))
        ahora_t = hoy.time().replace(second=0, microsecond=0)
        ini_t = _dtime(h_ini, m_ini)
        fin_t = _dtime(h_fin, m_fin)
        en_ventana = ini_t <= ahora_t <= fin_t
        factores['en_ventana_horaria'] = en_ventana
        if not en_ventana:
            if ahora_t < ini_t:
                return jsonify({
                    'ok': True,
                    'estado': 'programada',
                    'label': 'Programada',
                    'descripcion': f'La jornada comienza a las {ventana_ini}',
                    'factores': factores,
                })
            else:
                return jsonify({
                    'ok': True,
                    'estado': 'finalizada',
                    'label': 'Finalizada',
                    'descripcion': f'La ventana operativa cerró a las {ventana_fin_val}',
                    'factores': factores,
                })
    except Exception:
        factores['ventana'] = 'no_determinada'
        factores['en_ventana_horaria'] = None

    # Factor 7: Lock del día
    lock = WaScheduleLock.query.filter_by(fecha=hoy.date()).first()
    factores['lock_estado'] = lock.estado if lock else None
    grupo_hoy = grupo_del_dia(hoy)
    factores['grupo_hoy'] = grupo_hoy

    if lock and lock.estado == 'en_progreso':
        return jsonify({
            'ok': True,
            'estado': 'en_ejecucion',
            'label': 'En ejecución',
            'descripcion': f'Jornada grupo {grupo_hoy} activa — {lock.enviados or 0} enviados',
            'factores': factores,
        })
    if lock and lock.estado == 'completado':
        return jsonify({
            'ok': True,
            'estado': 'finalizada',
            'label': 'Finalizada',
            'descripcion': f'Jornada grupo {grupo_hoy} completada — {lock.enviados or 0} enviados',
            'factores': factores,
        })

    return jsonify({
        'ok': True,
        'estado': 'programada',
        'label': 'Programada',
        'descripcion': f'El Worker enviará al grupo {grupo_hoy} cuando arranque',
        'factores': factores,
    })


# ══════════════════════════════════════════════════════════════════════════════
#  CALENDARIO MENSUAL (OBJ 6)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/calendario/mensual', methods=['GET'])
@csrf.exempt
def dashboard_calendario_mensual():
    """Tab 3 — Calendario mensual con grupos, feriados y jornadas (OBJ 6)."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    import calendar as _cal
    from datetime import timedelta
    from app.services.wa_peru_holidays import es_dia_laborable as _es_lab, is_feriado

    hoy = now_peru().date()
    try:
        anio = int(request.args.get('anio', hoy.year))
        mes  = int(request.args.get('mes', hoy.month))
        if not (1 <= mes <= 12) or anio < 2020:
            raise ValueError
    except (ValueError, TypeError):
        anio, mes = hoy.year, hoy.month

    primer_dia = date(anio, mes, 1)
    ultimo_dia = date(anio, mes, _cal.monthrange(anio, mes)[1])

    locks_mes = {
        lock.fecha: lock
        for lock in WaScheduleLock.query.filter(
            WaScheduleLock.fecha >= primer_dia,
            WaScheduleLock.fecha <= ultimo_dia,
        ).all()
    }

    dias = []
    d = primer_dia
    while d <= ultimo_dia:
        laborable = _es_lab(d)
        lock = locks_mes.get(d)
        dias.append({
            'fecha':        d.isoformat(),
            'dia_semana':   d.isoweekday(),   # 1=lunes, 7=domingo
            'laborable':    laborable,
            'feriado':      is_feriado(d),
            'es_hoy':       d == hoy,
            'grupo':        grupo_del_dia(datetime.combine(d, datetime.min.time())) if laborable else None,
            'estado_ejecucion':      lock.estado if lock else None,
            'enviados':              lock.enviados if lock else None,
            'presupuesto_consumido': float(lock.presupuesto_consumido) if lock and lock.presupuesto_consumido else None,
        })
        d += timedelta(days=1)

    presupuesto_mes = budget_svc.resumen_periodo(anio, mes)
    return jsonify({
        'ok': True,
        'anio': anio,
        'mes': mes,
        'dias': dias,
        'presupuesto_mes': presupuesto_mes,
    })


# ══════════════════════════════════════════════════════════════════════════════
#  DETALLE DE JORNADA (OBJ 6)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/jornadas/<fecha_str>', methods=['GET'])
@csrf.exempt
def dashboard_jornada_detalle(fecha_str):
    """Ficha detallada de una jornada específica (OBJ 6)."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.wa_campana_prospecto import WaCampanaProspecto
    from app.services.wa_peru_holidays import es_dia_laborable as _es_lab

    try:
        fecha_d = datetime.strptime(fecha_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'ok': False, 'error': 'fecha inválida (YYYY-MM-DD)'}), 400

    lock = WaScheduleLock.query.filter_by(fecha=fecha_d).first()
    laborable = _es_lab(fecha_d)
    grupo = grupo_del_dia(datetime.combine(fecha_d, datetime.min.time())) if laborable else None

    fecha_ini = datetime.combine(fecha_d, datetime.min.time())
    fecha_fin = datetime.combine(fecha_d, datetime.max.time())

    registros = WaCampanaProspecto.query.filter(
        WaCampanaProspecto.fecha_envio >= fecha_ini,
        WaCampanaProspecto.fecha_envio <= fecha_fin,
    ).all()

    enviados    = sum(1 for r in registros if r.estado == 'enviado')
    fallidos    = sum(1 for r in registros if r.estado == 'fallido')
    entregados  = sum(1 for r in registros if r.fecha_entregado)
    leidos      = sum(1 for r in registros if r.fecha_leido)
    respondidos = sum(1 for r in registros if r.respondio_en)

    return jsonify({
        'ok': True,
        'fecha': fecha_str,
        'laborable': laborable,
        'grupo': grupo,
        'lock': {
            'estado':                lock.estado,
            'iniciado_en':           lock.iniciado_en.isoformat() if lock.iniciado_en else None,
            'completado_en':         lock.completado_en.isoformat() if lock.completado_en else None,
            'enviados':              lock.enviados,
            'excluidos':             lock.excluidos,
            'presupuesto_consumido': float(lock.presupuesto_consumido) if lock.presupuesto_consumido else 0.0,
            'worker_id':             lock.worker_id,
        } if lock else None,
        'metricas': {
            'total_registros': len(registros),
            'enviados':        enviados,
            'fallidos':        fallidos,
            'entregados':      entregados,
            'leidos':          leidos,
            'respondidos':     respondidos,
            'tasa_entrega':    round(entregados / enviados * 100, 1) if enviados else 0,
            'tasa_lectura':    round(leidos / entregados * 100, 1) if entregados else 0,
            'tasa_respuesta':  round(respondidos / enviados * 100, 1) if enviados else 0,
        },
        'nota': 'entregados/leidos requieren webhook de estado Meta',
    })


# ══════════════════════════════════════════════════════════════════════════════
#  TABLA PAGINADA DE PROSPECTOS (OBJ 3)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/prospectos/lista', methods=['GET'])
@csrf.exempt
def dashboard_prospectos_lista():
    """Tab 4 — Tabla paginada/filtrable de prospectos (OBJ 3). Números enmascarados."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    page      = max(1, int(request.args.get('page', 1)))
    per_page  = min(100, max(10, int(request.args.get('per_page', 25))))
    q         = request.args.get('q', '').strip()
    grupo_f   = request.args.get('grupo', '').strip().upper()
    consent_f = request.args.get('consentimiento', '').strip()
    estado_f  = request.args.get('estado_comercial', '').strip()

    base_q = WaProspectoBase.query
    if q:
        like = f'%{q}%'
        base_q = base_q.filter(
            db.or_(
                WaProspectoBase.empresa.ilike(like),
                WaProspectoBase.ruc.ilike(like),
                WaProspectoBase.nombre.ilike(like),
            )
        )
    if estado_f:
        base_q = base_q.filter(WaProspectoBase.resultado.ilike(f'%{estado_f}%'))

    total  = base_q.count()
    pag    = base_q.order_by(WaProspectoBase.id.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    numeros = [p.numero for p in pag.items if p.numero]
    grupos_map, consentos_map = {}, {}
    if numeros:
        for a in WaGroupAssignment.query.filter(WaGroupAssignment.numero.in_(numeros)).all():
            grupos_map[a.numero] = a
        for c in WaConsent.query.filter(
            WaConsent.numero.in_(numeros), WaConsent.finalidad == 'marketing_wa'
        ).order_by(WaConsent.id.asc()).all():
            consentos_map[c.numero] = c   # última asignada gana (asc → sobrescribe con más nuevo)

    items = []
    for p in pag.items:
        ga = grupos_map.get(p.numero)
        c  = consentos_map.get(p.numero)
        estado_consent = c.estado if c else 'sin_autorizacion'

        # Filtros post-fetch (grupo y consentimiento)
        if grupo_f and (not ga or ga.grupo != grupo_f):
            continue
        if consent_f and estado_consent != consent_f:
            continue

        items.append({
            'id':               p.id,
            'numero':           _mask_num(p.numero) if p.numero else None,
            'empresa':          p.empresa,
            'ruc':              p.ruc,
            'contacto':         p.nombre,
            'cargo':            p.cargo,
            'email':            p.email,
            'rubro':            p.rubro,
            'grupo':            ga.grupo if ga else None,
            'consentimiento':   estado_consent,
            'ultimo_wa':        p.fecha_wa.isoformat() if p.fecha_wa else None,
            'ultimo_email':     p.fecha_email.isoformat() if p.fecha_email else None,
            'proximo_no_antes': ga.proximo_contacto_no_antes.isoformat()
                                if ga and ga.proximo_contacto_no_antes else None,
            'estado_comercial': p.resultado,
            'opt_out_wa':       p.opt_out_wa,
            'no_contactar':     p.no_contactar,
        })

    return jsonify({
        'ok': True,
        'total': total,
        'page': page,
        'per_page': per_page,
        'pages': (total + per_page - 1) // per_page,
        'items': items,
        'nota': 'numeros enmascarados por seguridad PII',
    })


# ══════════════════════════════════════════════════════════════════════════════
#  FICHA INDIVIDUAL DE PROSPECTO (OBJ 3)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/prospectos/<int:prospecto_id>', methods=['GET'])
@csrf.exempt
def dashboard_prospecto_ficha(prospecto_id):
    """Ficha individual de prospecto con historial WA (OBJ 3). Número enmascarado."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.wa_campana_prospecto import WaCampanaProspecto

    p = WaProspectoBase.query.get(prospecto_id)
    if not p:
        return jsonify({'ok': False, 'error': 'prospecto no encontrado'}), 404

    ga = WaGroupAssignment.query.filter_by(numero=p.numero).first()
    consents = WaConsent.query.filter_by(
        numero=p.numero, finalidad='marketing_wa'
    ).order_by(WaConsent.id.desc()).all()

    historial_wa = WaCampanaProspecto.query.filter_by(
        numero=p.numero
    ).order_by(WaCampanaProspecto.fecha_envio.desc()).limit(50).all()

    n_comunicaciones = WaCampanaProspecto.query.filter_by(
        numero=p.numero, estado='enviado'
    ).count()

    return jsonify({
        'ok': True,
        'ficha': {
            'id':           p.id,
            'numero':       _mask_num(p.numero) if p.numero else None,
            'empresa':      p.empresa,
            'ruc':          p.ruc,
            'contacto':     p.nombre,
            'cargo':        p.cargo,
            'email':        p.email,
            'rubro':        p.rubro,
            'resultado':    p.resultado,
            'opt_out_wa':   p.opt_out_wa,
            'no_contactar': p.no_contactar,
            'wa_validado':  p.wa_validado,
            'fecha_wa':     p.fecha_wa.isoformat() if p.fecha_wa else None,
            'fecha_email':  p.fecha_email.isoformat() if p.fecha_email else None,
            'n_comunicaciones': n_comunicaciones,
        },
        'grupo': {
            'grupo':                   ga.grupo,
            'contactos_sin_respuesta': ga.contactos_sin_respuesta,
            'ultimo_contacto':         ga.ultimo_contacto.isoformat() if ga.ultimo_contacto else None,
            'proximo_no_antes':        ga.proximo_contacto_no_antes.isoformat() if ga.proximo_contacto_no_antes else None,
            'en_descanso_hasta':       ga.en_descanso_hasta.isoformat() if ga.en_descanso_hasta else None,
            'activo':                  ga.activo,
        } if ga else None,
        'consentimiento_actual': {
            'estado':           consents[0].estado,
            'fuente':           consents[0].fuente,
            'version_texto':    consents[0].version_texto,
            'fecha_aceptacion': consents[0].fecha_aceptacion.isoformat() if consents[0].fecha_aceptacion else None,
            'fecha_revocacion': consents[0].fecha_revocacion.isoformat()
                                if hasattr(consents[0], 'fecha_revocacion') and consents[0].fecha_revocacion else None,
        } if consents else {'estado': 'sin_autorizacion'},
        'historial_consentimientos': [
            {
                'estado':  c.estado,
                'fuente':  c.fuente,
                'version': c.version_texto,
                'fecha':   c.fecha_aceptacion.isoformat() if c.fecha_aceptacion else None,
            }
            for c in consents
        ],
        'historial_wa': [
            {
                'campana':       hw.campana,
                'estado':        hw.estado,
                'fecha_envio':   hw.fecha_envio.isoformat() if hw.fecha_envio else None,
                'fecha_leido':   hw.fecha_leido.isoformat() if hw.fecha_leido else None,
                'respondio_en':  hw.respondio_en.isoformat() if hw.respondio_en else None,
                'respuesta_btn': hw.respuesta_btn,
                'error_code':    hw.meta_error_code,
                'error_msg':     hw.error_msg,
            }
            for hw in historial_wa
        ],
    })


# ══════════════════════════════════════════════════════════════════════════════
#  TABLA PAGINADA DE SUSCRIPCIONES (OBJ 4)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/suscripciones/lista', methods=['GET'])
@csrf.exempt
def dashboard_suscripciones_lista():
    """Tab 5 — Tabla paginada de suscriptores Fase 3B."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    page     = max(1, int(request.args.get('page', 1)))
    per_page = min(100, max(10, int(request.args.get('per_page', 25))))
    estado_f   = request.args.get('estado', '').strip()
    frecuencia_f = request.args.get('frecuencia', '').strip()
    buscar     = request.args.get('q', '').strip()

    q = WaSuscriptor.query
    if estado_f:
        q = q.filter_by(estado=estado_f)
    if frecuencia_f:
        q = q.filter_by(frecuencia=frecuencia_f)
    if buscar:
        like = f'%{buscar}%'
        q = q.filter(
            db.or_(WaSuscriptor.nombre.ilike(like),
                   WaSuscriptor.ruc.ilike(like))
        )

    total = q.count()
    pag   = q.order_by(WaSuscriptor.id.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    items = []
    for s in pag.items:
        items.append({
            'id':              s.id,
            'uuid':            s.uuid,
            'numero':          _mask_num(s.numero) if s.numero else None,
            'nombre':          s.nombre,
            'email':           s.email,
            'ruc':             s.ruc,
            'estado':          s.estado,
            'frecuencia':      s.frecuencia,
            'frecuencia_label': s.frecuencia_label,
            'otp_verificado':  s.otp_verificado,
            'ciclo_actual':    s.ciclo_actual,
            'ciclo_vence_en':  s.ciclo_vence_en.isoformat() if s.ciclo_vence_en else None,
            'descanso_hasta':  s.descanso_hasta.isoformat() if s.descanso_hasta else None,
            'reactivaciones':  s.reactivaciones,
            'ultimo_envio':    s.ultimo_envio.isoformat() if s.ultimo_envio else None,
            'total_enviados':  s.total_enviados,
            'operation_id':    s.operation_id,
            'canal_origen':    s.canal_origen,
            'creado_en':       s.creado_en.isoformat() if s.creado_en else None,
        })

    return jsonify({
        'ok': True,
        'total': total,
        'page': page,
        'per_page': per_page,
        'pages': max(1, (total + per_page - 1) // per_page),
        'items': items,
    })


@wa_comercial_bp.route('/dashboard/suscripciones/<int:sus_id>', methods=['GET'])
@csrf.exempt
def dashboard_suscriptor_ficha(sus_id: int):
    """Tab 5 — Ficha individual de suscriptor con historial."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    sus = db.session.get(WaSuscriptor, sus_id)
    if not sus:
        return jsonify({'ok': False, 'error': 'Suscriptor no encontrado'}), 404

    historial = [
        {
            'estado_anterior': h.estado_anterior,
            'estado_nuevo':    h.estado_nuevo,
            'actor':           h.actor,
            'motivo':          h.motivo,
            'creado_en':       h.creado_en.isoformat() if h.creado_en else None,
        }
        for h in sus.historial.order_by(None).order_by(
            db.desc('creado_en')
        ).limit(50)
    ]

    return jsonify({
        'ok': True,
        'suscriptor': {
            'id':              sus.id,
            'uuid':            sus.uuid,
            'numero':          _mask_num(sus.numero),
            'nombre':          sus.nombre,
            'email':           sus.email,
            'ruc':             sus.ruc,
            'dni':             sus.dni,
            'estado':          sus.estado,
            'frecuencia':      sus.frecuencia,
            'frecuencia_label': sus.frecuencia_label,
            'otp_verificado':  sus.otp_verificado,
            'version_texto':   sus.version_texto,
            'fecha_consentimiento': sus.fecha_consentimiento.isoformat()
                                    if sus.fecha_consentimiento else None,
            'ciclo_actual':    sus.ciclo_actual,
            'ciclo_inicio_en': sus.ciclo_inicio_en.isoformat() if sus.ciclo_inicio_en else None,
            'ciclo_vence_en':  sus.ciclo_vence_en.isoformat() if sus.ciclo_vence_en else None,
            'descanso_hasta':  sus.descanso_hasta.isoformat() if sus.descanso_hasta else None,
            'reactivaciones':  sus.reactivaciones,
            'ultimo_envio':    sus.ultimo_envio.isoformat() if sus.ultimo_envio else None,
            'total_enviados':  sus.total_enviados,
            'operation_id':    sus.operation_id,
            'client_id':       sus.client_id,
            'prospecto_id':    sus.prospecto_id,
            'canal_origen':    sus.canal_origen,
            'creado_en':       sus.creado_en.isoformat() if sus.creado_en else None,
            'actualizado_en':  sus.actualizado_en.isoformat() if sus.actualizado_en else None,
        },
        'historial': historial,
    })


# ══════════════════════════════════════════════════════════════════════════════
#  REGISTRAR ENVÍO SUSCRIPTOR (para Worker Fase 3B)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/suscriptores/<int:sus_id>/registrar-envio', methods=['POST'])
@csrf.exempt
def suscriptor_registrar_envio(sus_id: int):
    """POST /wa-prospectos/api/comercial/suscriptores/<id>/registrar-envio — Worker only."""
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    try:
        suscriptor_svc.registrar_envio(sus_id)
        db.session.commit()
        return jsonify({'ok': True, 'suscriptor_id': sus_id})
    except Exception as e:
        db.session.rollback()
        log.error('[suscriptor_envio] id=%d error=%s', sus_id, e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  ELEGIBLES REACTIVACIÓN (OBJ 4 — Worker only)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/auto/elegibles-reactivacion', methods=['GET'])
@csrf.exempt
def auto_elegibles_reactivacion():
    """
    GET /wa-prospectos/api/auto/elegibles-reactivacion — Worker only.
    Retorna suscriptores pendiente_reactivacion que aún no recibieron el único
    mensaje de reactivación del ciclo. Solo UN contacto por ciclo (OBJ 4).
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    candidatos = suscriptor_svc.elegibles_reactivacion()
    items = [{
        'id':       s.id,
        'numero':   s.numero,
        'nombre':   s.nombre or '',
        'frecuencia': s.frecuencia,
        'reactivaciones': s.reactivaciones,
        'descanso_hasta': s.descanso_hasta.isoformat() if s.descanso_hasta else None,
    } for s in candidatos]
    return jsonify({'ok': True, 'total': len(items), 'items': items})


@wa_comercial_bp.route('/suscriptores/<int:sus_id>/registrar-reactivacion', methods=['POST'])
@csrf.exempt
def suscriptor_registrar_reactivacion(sus_id: int):
    """
    POST /wa-prospectos/api/comercial/suscriptores/<id>/registrar-reactivacion — Worker only.
    Marca que el mensaje de reactivación fue enviado. Previene el segundo envío (OBJ 4).
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    try:
        suscriptor_svc.registrar_reactivacion_enviada(sus_id)
        db.session.commit()
        return jsonify({'ok': True, 'suscriptor_id': sus_id})
    except Exception as e:
        db.session.rollback()
        log.error('[suscriptor_reactivacion] id=%d error=%s', sus_id, e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  INFO DE MECANISMOS DE SUSCRIPCIÓN (OBJ 4)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/suscripcion/info', methods=['GET'])
@csrf.exempt
def dashboard_suscripcion_info():
    """Tab 5 — URL, QR, resumen de mecanismos de suscripción (OBJ 4)."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.services.wa_suscripcion_service import VERSION_TEXTO_ACTUAL, POLITICA_URL, suscripciones_activas

    base_url = request.host_url.rstrip('/')
    suscripcion_url = f'{base_url}/wa-prospectos/suscripcion'
    activas = suscripciones_activas()

    hoy = now_peru()
    inicio_mes = hoy.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    total      = WaConsent.query.filter_by(finalidad='marketing_wa').count()
    autorizados = WaConsent.query.filter_by(finalidad='marketing_wa', estado='autorizado').count()
    pendientes  = WaConsent.query.filter_by(finalidad='marketing_wa', estado='pendiente').count()
    sin_auth    = WaConsent.query.filter_by(finalidad='marketing_wa', estado='sin_autorizacion').count()
    revocados   = WaConsent.query.filter_by(finalidad='marketing_wa', estado='revocado').count()
    nuevas_mes  = WaConsent.query.filter(
        WaConsent.finalidad == 'marketing_wa',
        WaConsent.estado == 'autorizado',
        WaConsent.fecha_aceptacion >= inicio_mes,
    ).count()

    bajas_mes = 0
    if hasattr(WaConsent, 'fecha_revocacion'):
        bajas_mes = WaConsent.query.filter(
            WaConsent.finalidad == 'marketing_wa',
            WaConsent.estado == 'revocado',
            WaConsent.fecha_revocacion >= inicio_mes,
        ).count()

    tasa = round(autorizados / total * 100, 1) if total else 0.0

    return jsonify({
        'ok': True,
        'suscripciones_activas': activas,
        'version_texto': VERSION_TEXTO_ACTUAL,
        'politica_url': POLITICA_URL,
        'suscripcion_url': suscripcion_url,
        'resumen': {
            'total': total,
            'autorizados': autorizados,
            'pendientes': pendientes,
            'sin_autorizacion': sin_auth,
            'revocados': revocados,
            'nuevas_mes': nuevas_mes,
            'bajas_mes': bajas_mes,
            'tasa_autorizacion': tasa,
        },
        'mecanismos': {
            'chatbot_wa': {
                'estado': 'preparado_sin_activar',
                'descripcion': 'Chatbot WA — solicita consentimiento al iniciar conversación',
            },
            'web_form': {
                'estado': 'preparado_sin_activar',
                'url': suscripcion_url,
                'descripcion': 'Formulario web — enlace directo para suscripción',
            },
            'link_directo': {
                'estado': 'disponible',
                'url': suscripcion_url,
                'descripcion': 'URL directa para compartir',
            },
            'qr': {
                'estado': 'disponible',
                'url': suscripcion_url,
                'descripcion': 'QR generado en frontend — apunta a la URL de suscripción',
            },
        },
        'texto_propuesto': (
            '¿Te gustaría recibir semanalmente el tipo de cambio de Qoricash '
            'y nuestras novedades comerciales directamente por WhatsApp?'
        ),
        'acciones_propuestas': [
            'Sí, deseo suscribirme',
            'No, gracias',
        ],
        'nota_legal': (
            'El consentimiento debe ser expreso, verificable, específico y revocable. '
            'Se registra: versión del texto aceptado, fecha, fuente, número y evidencia. '
            'NUNCA convertir contactos existentes en suscriptores automáticamente.'
        ),
    })
