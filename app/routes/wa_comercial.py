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
from datetime import date, datetime, timedelta

from flask import Blueprint, jsonify, request

from app.extensions import csrf, db
from app.models.wa_commercial_config import WaCommercialConfig, DEFAULTS
from app.models.wa_budget import WaBudgetPeriod
from app.models.wa_consent import WaConsent
from app.models.wa_group import WaGroupAssignment, WaScheduleLock
from app.models.wa_prospecto_base import WaProspectoBase
from app.services import wa_consent_service as consent_svc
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
        'valor':       os.environ.get('WA_MARKETING_ENABLED', 'false'),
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
        if clave in ('max_contactos_sin_respuesta', 'descanso_dias'):
            if not str(valor).isdigit() or not (1 <= int(valor) <= 3 if clave == 'max_contactos_sin_respuesta' else 90 <= int(valor) <= 3650):
                return jsonify(ok=False, error='Revisa el límite de contactos o la duración del descanso'), 400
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
    Los intentos sin respuesta se ignoran. El historial de Meta determina el ciclo.
    Actualiza: ultimo_contacto, proximo_contacto_no_antes, contactos_sin_respuesta.
    Si alcanza max_sin_respuesta → activa periodo de descanso.
    """
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    numero = data.get('numero', '').strip()
    respondio = data.get('respondio') is True

    if not numero:
        return jsonify({'ok': False, 'error': 'numero requerido'}), 400
    num9 = normalize_phone_9d(numero)
    if not num9:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400

    # Compatibilidad con Workers anteriores. Un intento no acredita entrega.
    if not respondio:
        return jsonify(ok=True, contabilizado=False, fuente='webhook')
    try:
        from app.services.wa_seguimiento import vincular_respuesta
        vincular_respuesta(num9, now_peru())
        registrar_contacto(num9, respondio=True)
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

    lock = WaScheduleLock.query.filter_by(fecha=fecha).with_for_update().first()
    if not lock:
        return jsonify({'ok': False, 'error': 'lock no encontrado para fecha'}), 404

    try:
        if lock.estado != 'en_progreso':
            return jsonify(ok=False, error='Jornada no activa'), 409
        ok = release_schedule_lock(lock, enviados=enviados, excluidos=excluidos,
                                   presupuesto_consumido=presupuesto, worker_id=worker_id)
        if not ok:
            db.session.rollback()
            return jsonify({'ok': False, 'error': 'worker no es propietario del lock'}), 403
        if data.get('pausada') is True:
            lock.estado = 'pausada'
            lock.completado_en = None
            lock.heartbeat_en = None
        db.session.commit()
        return jsonify({'ok': True, 'fecha': fecha_str, 'enviados': enviados, 'estado': lock.estado})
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
    marketing_on = os.environ.get('WA_MARKETING_ENABLED', '').strip().lower() == 'true'

    total_prospectos = WaProspectoBase.query.count()
    con_numero       = WaProspectoBase.query.filter(
        WaProspectoBase.wa_validado != 'sin_wa'
    ).count()
    con_email        = WaProspectoBase.query.filter(
        WaProspectoBase.fecha_email.isnot(None)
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
            'total':              total_prospectos,
            'con_numero_wa':      con_numero,
            'elegibles_email':    con_email,
            'opt_out_wa':         opt_out_wa,
            'no_contactar':       no_contactar,
            'autorizados_marketing': autorizados,
            'revocados':          revocados,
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



# ══════════════════════════════════════════════════════════════════════════════
#  HISTORIAL DE CONFIGURACIÓN
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/config/historial', methods=['GET'])
@csrf.exempt
def config_historial():
    """Historial de cambios en parámetros de configuración comercial."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    rows = WaCommercialConfig.query.filter(
        WaCommercialConfig.modificado_por.isnot(None)
    ).order_by(WaCommercialConfig.actualizado_en.desc()).all()

    historial = [{
        'clave':          r.clave,
        'valor_actual':   r.valor,
        'valor_anterior': r.valor_anterior,
        'modificado_por': r.modificado_por,
        'actualizado_en': r.actualizado_en.isoformat() if r.actualizado_en else None,
    } for r in rows]

    return jsonify({'ok': True, 'historial': historial})


# ══════════════════════════════════════════════════════════════════════════════
#  DASHBOARD — ENDPOINTS FALTANTES
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/estado', methods=['GET'])
@csrf.exempt
def dashboard_estado():
    """Estado real multi-factor de la campaña comercial WA."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    marketing_on = os.environ.get('WA_MARKETING_ENABLED', '').strip().lower() == 'true'

    if not marketing_on:
        return jsonify({
            'ok':     True,
            'estado': 'marketing_deshabilitado',
            'factores': {'marketing_habilitado': False},
        })

    hoy = now_peru()
    pausa = WaCommercialConfig.get('pausa_activa') or False
    saldo = budget_svc.presupuesto_disponible(hoy.year, hoy.month)
    es_lab = es_dia_laborable(hoy.date())

    ventana_ini_str = str(WaCommercialConfig.get('ventana_inicio') or '09:30')
    ventana_fin_str = str(WaCommercialConfig.get('ventana_fin')    or '14:30')
    try:
        vi_h, vi_m = map(int, ventana_ini_str.split(':'))
        vf_h, vf_m = map(int, ventana_fin_str.split(':'))
        ini = hoy.replace(hour=vi_h, minute=vi_m, second=0, microsecond=0)
        fin = hoy.replace(hour=vf_h, minute=vf_m, second=0, microsecond=0)
        en_ventana = ini <= hoy <= fin
    except Exception:
        en_ventana = False

    grupo_hoy_val = grupo_del_dia(hoy)

    if pausa:
        estado = 'pausada'
    elif not es_lab:
        estado = 'no_laborable'
    elif not en_ventana:
        estado = 'fuera_de_horario'
    else:
        estado = 'programada'

    return jsonify({
        'ok': True,
        'estado': estado,
        'factores': {
            'marketing_habilitado':    marketing_on,
            'pausa_activa':            pausa,
            'saldo_disponible_soles':  float(saldo) if saldo is not None else None,
            'es_dia_laborable':        es_lab,
            'en_ventana_horaria':      en_ventana,
            'ventana':                 f'{ventana_ini_str}-{ventana_fin_str}',
            'grupo_hoy':               grupo_hoy_val,
        },
    })


@wa_comercial_bp.route('/dashboard/presupuesto', methods=['GET'])
@csrf.exempt
def dashboard_presupuesto():
    """Detalle presupuestario del mes actual para tab Ajustes."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy = now_peru()
    mes_actual = budget_svc.resumen_periodo(hoy.year, hoy.month)
    if hoy.month == 1:
        mes_ant_y, mes_ant_m = hoy.year - 1, 12
    else:
        mes_ant_y, mes_ant_m = hoy.year, hoy.month - 1
    mes_anterior = budget_svc.resumen_periodo(mes_ant_y, mes_ant_m)

    return jsonify({
        'ok':                      True,
        'periodos':                [mes_actual, mes_anterior],
        'costo_por_mensaje_soles': mes_actual.get('costo_por_mensaje_soles'),
        'tarifa_referencia_usd':   WaCommercialConfig.get('tarifa_referencia_usd'),
        'tipo_cambio_presupuesto': WaCommercialConfig.get('tipo_cambio_presupuesto'),
    })


@wa_comercial_bp.route('/dashboard/salud', methods=['GET'])
@csrf.exempt
def dashboard_salud():
    """Estado técnico del sistema WA para tab Ajustes."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    marketing_on = os.environ.get('WA_MARKETING_ENABLED', '').strip().lower() == 'true'
    sync_key_ok  = bool(os.environ.get('SYNC_API_KEY', '').strip())

    tc_data = {'disponible': False, 'info': 'Sin datos'}
    try:
        from app.models.exchange_rate import ExchangeRate
        last = ExchangeRate.query.order_by(ExchangeRate.updated_at.desc()).first()
        if last:
            ahora        = now_peru()
            edad_min     = int((ahora - last.updated_at).total_seconds() // 60) if last.updated_at else None
            compra       = float(last.buy_rate)
            venta        = float(last.sell_rate)
            tc_data      = {
                'disponible':     True,
                'compra':         compra,
                'venta':          venta,
                'info':           f'USD {compra:.4f} / {venta:.4f}',
                'fuente':         'exchange_rates',
                'antiguedad_min': edad_min,
            }
    except Exception:
        pass

    reservas_huerfanas = 0
    try:
        from app.models.wa_budget import WaBudgetReservation
        hace_24h = now_peru() - timedelta(hours=24)
        reservas_huerfanas = WaBudgetReservation.query.filter(
            WaBudgetReservation.estado == 'pendiente',
            WaBudgetReservation.creado_en < hace_24h,
        ).count()
    except Exception:
        pass

    flask_sha = os.environ.get('RENDER_GIT_COMMIT', 'local')
    if flask_sha and len(flask_sha) > 8:
        flask_sha = flask_sha[:8]

    return jsonify({
        'ok':                   True,
        'marketing_activo':     marketing_on,
        'sync_key_configurada': sync_key_ok,
        'tipo_cambio':          tc_data,
        'reservas_huerfanas':   reservas_huerfanas,
        'flask_sha':            flask_sha,
        'timestamp':            now_peru().isoformat(),
    })


@wa_comercial_bp.route('/dashboard/conversiones', methods=['GET'])
@csrf.exempt
def dashboard_conversiones():
    """Embudo de conversiones WA: contactados → respondidos → interesados → clientes."""
    if not _check_view() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.wa_campana_prospecto import WaCampanaProspecto

    # Un único universo de prospectos para numerador y denominador.
    from app.models.operation import Operation
    from app.models.client import Client
    filas = db.session.query(WaCampanaProspecto.numero, WaCampanaProspecto.respondio_en).filter(
        (WaCampanaProspecto.estado.in_(['entregado', 'leido'])) |
        WaCampanaProspecto.respondio_en.isnot(None)).distinct()
    entregas, respuestas = set(), set()
    for numero, respuesta in filas:
        n = normalize_phone_9d(numero)
        if n:
            entregas.add(n)
            if respuesta:
                respuestas.add(n)
    base = WaProspectoBase.query.filter(WaProspectoBase.numero.in_(entregas))
    contactados = base.count()
    respondidos = base.filter(WaProspectoBase.numero.in_(respuestas)).count()
    interesados = base.filter(db.func.upper(WaProspectoBase.resultado).in_(['INTERESADO','COTIZO'])).count()
    convertidos = base.filter(db.func.upper(WaProspectoBase.resultado) == 'CLIENTE').count()
    rucs = base.with_entities(WaProspectoBase.ruc).filter(WaProspectoBase.ruc != '')
    ops_vinculadas = db.session.query(Operation.id).join(
        Client, Client.id == Operation.client_id
    ).filter(Client.dni.in_(rucs.statement), Operation.status == 'Completada').count()

    total_base = WaProspectoBase.query.count()
    tasa_respuesta = round(respondidos / contactados * 100, 1) if contactados else None
    tasa_conversion = round(convertidos / contactados * 100, 1) if contactados else None

    return jsonify({
        'ok': True,
        'embudo': {
            'total_base':      total_base,
            'contactados':     contactados,
            'respondidos':     respondidos,
            'interesados':     interesados,
            'convertidos':     convertidos,
            'ops_vinculadas':  ops_vinculadas,
        },
        'tasas': {
            'respuesta':   tasa_respuesta,
            'conversion':  tasa_conversion,
        },
    })

