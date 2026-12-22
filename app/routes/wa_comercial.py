"""
wa_comercial.py — Endpoints del motor comercial WA Fase 2.

Rutas:
  GET  /wa-prospectos/api/comercial/config              Lee configuración comercial
  PUT  /wa-prospectos/api/comercial/config              Actualiza parámetro (admin)
  GET  /wa-prospectos/api/comercial/presupuesto/<a>/<m> Estado presupuestario del mes
  POST /wa-prospectos/api/comercial/presupuesto/reservar  Reserva pre-envío (Worker)
  POST /wa-prospectos/api/comercial/presupuesto/confirmar Confirma reserva (Worker)
  POST /wa-prospectos/api/comercial/presupuesto/liberar   Libera reserva fallida (Worker)
  POST /wa-prospectos/api/consent                       Registrar consentimiento
  DELETE /wa-prospectos/api/consent                     Revocar consentimiento
  GET  /wa-prospectos/api/consent/<numero>              Estado del consentimiento
  GET  /wa-prospectos/api/dashboard/resumen             Tab 1 — Resumen ejecutivo
  GET  /wa-prospectos/api/dashboard/campanas            Tab 2 — Métricas de campañas
  GET  /wa-prospectos/api/dashboard/calendario          Tab 3 — Calendario de envíos
  GET  /wa-prospectos/api/dashboard/prospectos          Tab 4 — Universo de prospectos
  GET  /wa-prospectos/api/dashboard/suscripciones       Tab 5 — Consentimientos
  GET  /wa-prospectos/api/dashboard/presupuesto         Tab 6 — Detalle presupuestario
  GET  /wa-prospectos/api/dashboard/conversiones        Tab 7 — Conversiones
  GET  /wa-prospectos/api/dashboard/configuracion       Tab 8 — Configuración actual
  GET  /wa-prospectos/api/dashboard/salud               Tab 9 — Estado del sistema

Autenticación:
  Worker:    X-WA-Key   header
  CRM admin: Flask-Login session (usuario autenticado con rol)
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
from app.services import wa_consent_service as consent_svc
from app.services import wa_budget_service as budget_svc
from app.services.wa_commercial_engine import grupo_del_dia, es_dia_laborable
from app.services.meta_wa_config import normalize_phone_9d
from app.utils.formatters import now_peru

log = logging.getLogger(__name__)

wa_comercial_bp = Blueprint('wa_comercial', __name__,
                             url_prefix='/wa-prospectos/api')


def _check_wa_key() -> bool:
    sync_key = os.environ.get('SYNC_API_KEY', '')
    return not sync_key or request.headers.get('X-WA-Key') == sync_key


def _check_admin():
    """Retorna True si el usuario está autenticado y tiene permisos."""
    try:
        from flask_login import current_user
        return current_user.is_authenticated
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN COMERCIAL
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/config', methods=['GET'])
@csrf.exempt
def get_config():
    """Lee todos los parámetros comerciales actuales."""
    if not _check_admin() and not _check_wa_key():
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
    """Actualiza un parámetro comercial. Solo admin."""
    if not _check_admin():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    clave = data.get('clave', '').strip()
    valor = data.get('valor')

    if not clave or valor is None:
        return jsonify({'ok': False, 'error': 'clave y valor requeridos'}), 400
    if clave not in DEFAULTS:
        return jsonify({'ok': False, 'error': f'clave desconocida: {clave}'}), 400

    # Protección: no permitir modificar kill switch desde aquí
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
        db.session.commit()
        log.info('[config] %s=%s por %s', clave, valor, actor)
        return jsonify({'ok': True, 'clave': clave, 'valor': WaCommercialConfig.get(clave)})
    except Exception as e:
        db.session.rollback()
        log.error('[config] Error actualizando %s: %s', clave, e)
        return jsonify({'ok': False, 'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  PRESUPUESTO
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/comercial/presupuesto/<int:anio>/<int:mes>', methods=['GET'])
@csrf.exempt
def get_presupuesto(anio, mes):
    """Estado presupuestario del mes."""
    if not _check_admin() and not _check_wa_key():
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
        return jsonify({'ok': False, 'error': str(e)}), 500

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
    """Libera reserva fallida o resultado incierto."""
    if not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401
    data = request.get_json(silent=True) or {}
    uuid  = data.get('uuid', '').strip()
    estado = data.get('estado', 'liberado')
    if not uuid:
        return jsonify({'ok': False, 'error': 'uuid requerido'}), 400
    ok = budget_svc.liberar(uuid, estado_final=estado)
    if ok:
        db.session.commit()
    return jsonify({'ok': ok})


# ══════════════════════════════════════════════════════════════════════════════
#  CONSENTIMIENTOS
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/consent', methods=['POST'])
@csrf.exempt
def registrar_consent():
    """
    Registra un consentimiento explícito de marketing WA.
    Fuentes válidas: chatbot | web_form | email_link | registro | manual_admin
    """
    if not _check_wa_key() and not _check_admin():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True) or {}
    numero  = normalize_phone_9d(data.get('numero', '').strip())
    fuente  = data.get('fuente', '').strip()
    version = data.get('version_texto')
    evidencia = data.get('evidencia')
    finalidad = data.get('finalidad', 'marketing_wa')
    canal   = data.get('canal', 'whatsapp')
    empresa = data.get('empresa')
    ruc     = data.get('ruc')

    if not numero:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400
    if not fuente:
        return jsonify({'ok': False, 'error': 'fuente requerida'}), 400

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
    except Exception as e:
        db.session.rollback()
        log.error('[consent] Error registrando: %s', e)
        return jsonify({'ok': False, 'error': str(e)}), 500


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
        return jsonify({'ok': False, 'error': str(e)}), 500


@wa_comercial_bp.route('/consent/<numero>', methods=['GET'])
@csrf.exempt
def get_consent_estado(numero):
    """Estado de consentimiento de un número."""
    if not _check_wa_key() and not _check_admin():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    num9 = normalize_phone_9d(numero)
    if not num9:
        return jsonify({'ok': False, 'error': 'numero inválido'}), 400

    estado = consent_svc.get_estado(num9)
    autorizado = consent_svc.is_authorized_for_marketing(num9)
    return jsonify({'ok': True, 'numero': num9, 'estado': estado,
                    'autorizado_marketing': autorizado})


# ══════════════════════════════════════════════════════════════════════════════
#  DASHBOARD — CONTRATOS DE DATOS (Fase 3 implementará el frontend)
# ══════════════════════════════════════════════════════════════════════════════

@wa_comercial_bp.route('/dashboard/resumen', methods=['GET'])
@csrf.exempt
def dashboard_resumen():
    """Tab 1 — Resumen ejecutivo del motor comercial."""
    if not _check_admin() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy = now_peru()
    marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'true').lower() != 'false'

    # Métricas base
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

    # Consentimientos
    autorizados = WaConsent.query.filter_by(
        finalidad='marketing_wa', estado='autorizado'
    ).count()
    revocados = WaConsent.query.filter_by(
        finalidad='marketing_wa', estado='revocado'
    ).count()

    # Presupuesto actual
    presupuesto = budget_svc.resumen_periodo(hoy.year, hoy.month)

    # Grupo de hoy
    grupo_hoy = grupo_del_dia(hoy)
    es_laborable = es_dia_laborable(hoy.date())

    # Lock de hoy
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
    if not _check_admin() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.models.wa_campana_prospecto import WaCampanaProspecto
    from sqlalchemy import func

    total     = WaCampanaProspecto.query.count()
    enviados  = WaCampanaProspecto.query.filter_by(estado='enviado').count()
    fallidos  = WaCampanaProspecto.query.filter_by(estado='fallido').count()
    pendientes= WaCampanaProspecto.query.filter_by(estado='pendiente').count()

    # Tasa de errores Meta por código
    top_errores = db.session.query(
        WaCampanaProspecto.meta_error_code,
        func.count().label('n')
    ).filter(
        WaCampanaProspecto.meta_error_code.isnot(None)
    ).group_by(WaCampanaProspecto.meta_error_code).order_by(
        func.count().desc()
    ).limit(5).all()

    return jsonify({
        'ok': True,
        'totales': {
            'total': total, 'enviados': enviados,
            'fallidos': fallidos, 'pendientes': pendientes,
        },
        'tasa_exito': round(enviados / total * 100, 1) if total else 0,
        'top_errores_meta': [{'code': c, 'n': n} for c, n in top_errores],
        'nota': 'entregados/leidos/respondidos requieren webhook de estado Meta',
    })


@wa_comercial_bp.route('/dashboard/calendario', methods=['GET'])
@csrf.exempt
def dashboard_calendario():
    """Tab 3 — Próximos días laborables y grupos."""
    if not _check_admin() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from app.services.wa_peru_holidays import es_dia_laborable, is_feriado
    from datetime import timedelta

    hoy = now_peru().date()
    dias = []
    d = hoy
    for _ in range(14):  # próximas 2 semanas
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
    if not _check_admin() and not _check_wa_key():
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
    """Tab 5 — Estado de consentimientos."""
    if not _check_admin() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    from sqlalchemy import func
    dist = db.session.query(
        WaConsent.estado, func.count().label('n')
    ).filter_by(finalidad='marketing_wa').group_by(WaConsent.estado).all()

    return jsonify({
        'ok': True,
        'finalidad': 'marketing_wa',
        'distribucion': {estado: n for estado, n in dist},
        'total': sum(n for _, n in dist),
        'canales_activos': ['chatbot', 'web_form', 'email_link', 'registro_cliente'],
        'estado_componentes': {
            'chatbot':          'preparado_sin_activar',
            'web_form':         'preparado_sin_activar',
            'email_link':       'preparado_sin_activar',
            'registro_cliente': 'preparado_sin_activar',
        },
    })


@wa_comercial_bp.route('/dashboard/presupuesto', methods=['GET'])
@csrf.exempt
def dashboard_presupuesto():
    """Tab 6 — Detalle presupuestario."""
    if not _check_admin() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy      = now_peru()
    meses    = []
    for delta_mes in range(3):
        # Mes actual y 2 anteriores
        m = hoy.month - delta_mes
        a = hoy.year
        while m < 1:
            m += 12
            a -= 1
        meses.append(budget_svc.resumen_periodo(a, m))

    costo_msg = float(budget_svc.costo_por_mensaje_soles())
    capacidad = WaCommercialConfig.get('capacidad_diaria_max') or 300

    return jsonify({
        'ok': True,
        'costo_por_mensaje_soles': costo_msg,
        'capacidad_diaria_max': capacidad,
        'mensajes_mes_teorico': capacidad * 20,  # ~20 días laborables
        'costo_mes_teorico_soles': round(costo_msg * capacidad * 20, 2),
        'periodos': meses,
    })


@wa_comercial_bp.route('/dashboard/conversiones', methods=['GET'])
@csrf.exempt
def dashboard_conversiones():
    """Tab 7 — Conversiones (datos parciales — requiere tracking adicional)."""
    if not _check_admin() and not _check_wa_key():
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
            'resultado_interesado': WaProspectoBase.query.filter(
                WaProspectoBase.resultado.ilike('%INTERES%')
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
    if not _check_admin() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    config = {k: WaCommercialConfig.get(k) for k in DEFAULTS}
    config['wa_marketing_enabled'] = os.environ.get('WA_MARKETING_ENABLED', 'true')
    return jsonify({'ok': True, 'configuracion': config})


@wa_comercial_bp.route('/dashboard/salud', methods=['GET'])
@csrf.exempt
def dashboard_salud():
    """Tab 9 — Estado de salud del sistema WA."""
    if not _check_admin() and not _check_wa_key():
        return jsonify({'ok': False, 'error': 'Unauthorized'}), 401

    hoy = now_peru()
    marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'true').lower() != 'false'

    # Verificar TC disponible
    tc_ok = False
    tc_info = 'no_verificado'
    try:
        from app.models.datatec_rate import DatatecRate
        ultimo_tc = DatatecRate.query.order_by(DatatecRate.id.desc()).first()
        if ultimo_tc:
            freshness = (hoy - ultimo_tc.created_at).total_seconds() / 60
            tc_ok   = freshness < 45
            tc_info = f'{freshness:.0f}min ago — {"OK" if tc_ok else "STALE"}'
    except Exception as e:
        tc_info = f'error: {e}'

    # Reservas pendientes huérfanas (> 1h sin confirmar/liberar)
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

    return jsonify({
        'ok': True,
        'timestamp': hoy.isoformat(),
        'marketing_activo': marketing_on,
        'tipo_cambio': {'disponible': tc_ok, 'info': tc_info},
        'reservas_huerfanas': huerfanas,
        'flask_sha': os.environ.get('RENDER_GIT_COMMIT', 'local')[:8],
    })
