"""
wa_unificado.py — Centro WA Comercial Unificado

Blueprint: /whatsapp-comercial/

Rutas HTML:
  GET  /                  Panel unificado (4 tabs)

Rutas API (proxy/aggregation):
  GET  /api/resumen        KPIs globales (Conversaciones + Prospectos)
  GET  /api/conversaciones Lista de conversaciones (proxy a /crm/api/conversaciones)
  GET  /api/mensajes/<n>   Mensajes de un número (proxy a /crm/api/mensajes/<n>)
  GET  /api/prospectos     Lista de prospectos (proxy a /wa-prospectos/api/dashboard/prospectos/lista)
  GET  /api/campanas       Historial de campañas (proxy a /wa-prospectos/api/campanas)
  GET  /api/config         Configuración comercial (proxy a /wa-prospectos/api/comercial/config)
  GET  /api/estado         Estado de campaña (proxy a /wa-prospectos/api/dashboard/estado)
  GET  /api/presupuesto    Presupuesto (proxy a /wa-prospectos/api/dashboard/presupuesto)
  GET  /api/novedades-conv Nuevas conversaciones desde timestamp
"""
import logging
from flask import Blueprint, render_template, jsonify, request, redirect, url_for
from flask_login import login_required, current_user

from app.extensions import db
from app.models.wa_bot_session import WaBotSession
from app.models.wa_message import WaMessage
from app.models.wa_prospecto_base import WaProspectoBase
from app.models.wa_campana_prospecto import WaCampanaProspecto

log = logging.getLogger(__name__)

wa_unificado_bp = Blueprint('wa_unificado', __name__, url_prefix='/whatsapp-comercial')

ROLES_WA = ['Master', 'Presidente de Negocios', 'Trader', 'Operador', 'Middle Office']


def _require_wa_role():
    if not current_user.is_authenticated or current_user.role not in ROLES_WA:
        return jsonify({'ok': False, 'error': 'Acceso no autorizado'}), 403
    return None


# ── Panel principal ───────────────────────────────────────────────────────────
@wa_unificado_bp.route('/')
@login_required
def index():
    err = _require_wa_role()
    if err:
        return err
    import os
    wa_marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'false').lower() == 'true'
    from app.utils.formatters import now_peru
    import re
    raw = request.args.get('numero', '').strip()
    numero_inicial = ''
    if re.fullmatch(r'\+?[1-9][0-9]{7,14}', raw):
        digits = raw.lstrip('+')
        if not raw.startswith('+') and re.fullmatch(r'9[0-9]{8}', digits):
            digits = '51' + digits
        numero_inicial = '+' + digits
    return render_template(
        'wa_unificado/centro.html',
        wa_marketing_on=wa_marketing_on,
        wa_fecha_hoy=now_peru().strftime('%A %d de %B de %Y'),
        user_role=current_user.role,
        numero_inicial=numero_inicial,
    )


# ── API: Resumen global ───────────────────────────────────────────────────────
@wa_unificado_bp.route('/api/resumen')
@login_required
def api_resumen():
    err = _require_wa_role()
    if err:
        return err
    try:
        from sqlalchemy import func
        # Conversaciones activas (no resueltas)
        activas = WaBotSession.query.filter(
            WaBotSession.estado_atencion.in_(['bot', 'esperando', 'en_atencion'])
        ).count()
        esperando = WaBotSession.query.filter(
            WaBotSession.estado_atencion == 'esperando'
        ).count()
        en_atencion = WaBotSession.query.filter(
            WaBotSession.estado_atencion == 'en_atencion'
        ).count()

        # Prospectos
        total_prospectos = WaProspectoBase.query.count()
        con_wa = WaProspectoBase.query.filter(
            WaProspectoBase.wa_validado == 'con_wa'
        ).count()

        # Campañas enviadas (mes actual)
        from app.utils.formatters import now_peru
        ahora = now_peru()
        mes_inicio = ahora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        enviados_mes = WaCampanaProspecto.query.filter(
            WaCampanaProspecto.fecha_envio >= mes_inicio
        ).count()

        return jsonify({
            'ok': True,
            'conversaciones': {
                'activas': activas,
                'esperando_asesor': esperando,
                'en_atencion': en_atencion,
            },
            'prospectos': {
                'total': total_prospectos,
                'con_wa': con_wa,
            },
            'campanas': {
                'enviados_este_mes': enviados_mes,
            },
        })
    except Exception as e:
        log.error('[wa_unificado] api_resumen error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ── API: Conversaciones (proxy a CRM) ────────────────────────────────────────
@wa_unificado_bp.route('/api/conversaciones')
@login_required
def api_conversaciones():
    if current_user.role not in ('Master', 'Presidente de Negocios'):
        return jsonify(ok=False, error='Acceso no autorizado'), 403
    err = _require_wa_role()
    if err:
        return err
    try:
        from sqlalchemy import func
        subq = (db.session.query(
            WaMessage.numero,
            func.max(WaMessage.id).label('last_id'),
        ).group_by(WaMessage.numero).subquery())

        rows = (db.session.query(WaMessage, WaBotSession)
                .join(subq, WaMessage.id == subq.c.last_id)
                .outerjoin(WaBotSession, WaBotSession.numero == WaMessage.numero)
                .order_by(WaMessage.created_at.desc())
                .limit(50)
                .all())

        result = []
        for msg, sess in rows:
            result.append({
                'numero': msg.numero,
                'ultimo_mensaje': msg.mensaje or '',
                'fecha': msg.created_at.isoformat() if msg.created_at else None,
                'estado_atencion': sess.estado_atencion if sess else 'bot',
                'nombre': (sess.nombre_guardado if sess and sess.nombre_guardado else ''),
                'empresa': (sess.empresa_guardada if sess and sess.empresa_guardada else ''),
            })
        return jsonify({'ok': True, 'conversaciones': result})
    except Exception as e:
        log.error('[wa_unificado] api_conversaciones error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ── API: Mensajes de un número ────────────────────────────────────────────────
@wa_unificado_bp.route('/api/mensajes/<numero>')
@login_required
def api_mensajes(numero):
    if current_user.role not in ('Master', 'Presidente de Negocios'):
        return jsonify(ok=False, error='Acceso no autorizado'), 403
    err = _require_wa_role()
    if err:
        return err
    try:
        msgs = (WaMessage.query
                .filter(WaMessage.numero == numero)
                .order_by(WaMessage.created_at.desc(), WaMessage.id.desc())
                .limit(200)
                .all())
        result = []
        for m in reversed(msgs):
            result.append({
                'id': m.id,
                'direccion': m.direccion or 'entrante',
                'contenido': m.mensaje or '',
                'tipo': m.tipo or 'mensaje',
                'fecha': m.created_at.isoformat() if m.created_at else None,
            })
        sess = WaBotSession.query.filter_by(numero=numero).first()
        return jsonify({
            'ok': True,
            'mensajes': result,
            'sesion': {
                'estado_atencion': sess.estado_atencion if sess else 'bot',
                'nombre': sess.nombre_guardado if sess else '',
                'empresa': sess.empresa_guardada if sess else '',
                'notas': sess.notas if sess else '',
            } if sess else None,
        })
    except Exception as e:
        log.error('[wa_unificado] api_mensajes error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ── API: Prospectos (delegado al motor comercial) ─────────────────────────────
@wa_unificado_bp.route('/api/prospectos')
@login_required
def api_prospectos():
    err = _require_wa_role()
    if err:
        return err
    try:
        page = int(request.args.get('page', 1))
        per_page = min(int(request.args.get('per_page', 50)), 200)
        q = request.args.get('q', '').strip()

        query = WaProspectoBase.query
        if q:
            like = f'%{q}%'
            query = query.filter(
                db.or_(
                    WaProspectoBase.nombre.ilike(like),
                    WaProspectoBase.empresa.ilike(like),
                    WaProspectoBase.ruc.ilike(like),
                    WaProspectoBase.email.ilike(like),
                    WaProspectoBase.numero.ilike(like),
                )
            )

        total = query.count()
        prospectos = (query
                      .order_by(WaProspectoBase.id.desc())
                      .offset((page - 1) * per_page)
                      .limit(per_page)
                      .all())

        from app.services.wa_seguimiento import seguimiento
        ciclos = seguimiento([p.numero for p in prospectos])
        result = []
        for p in prospectos:
            result.append({
                'id': p.id,
                'numero': p.numero,
                'seguimiento': ciclos.get(p.numero),
                'no_contactar': bool(p.no_contactar),
                'nombre': p.nombre or '',
                'empresa': p.empresa or '',
                'rubro': p.rubro or '',
                'wa_validado': p.wa_validado or '',
                'opt_out_wa': bool(p.opt_out_wa),
                'resultado': p.resultado or '',
                'fecha_wa': p.fecha_wa.isoformat() if p.fecha_wa else None,
            })
        return jsonify({
            'ok': True,
            'total': total,
            'page': page,
            'per_page': per_page,
            'prospectos': result,
        })
    except Exception as e:
        log.error('[wa_unificado] api_prospectos error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ── API: Campañas enviadas ────────────────────────────────────────────────────
@wa_unificado_bp.route('/api/campanas')
@login_required
def api_campanas():
    err = _require_wa_role()
    if err:
        return err
    try:
        from sqlalchemy import func
        rows = (db.session.query(
            WaCampanaProspecto.campana,
            func.count(WaCampanaProspecto.id).label('total'),
            func.sum(db.case((WaCampanaProspecto.respondio_en.isnot(None), 1), else_=0)).label('respondidos'),
            func.min(WaCampanaProspecto.fecha_envio).label('inicio'),
            func.max(WaCampanaProspecto.fecha_envio).label('fin'),
        ).group_by(WaCampanaProspecto.campana)
         .order_by(func.max(WaCampanaProspecto.fecha_envio).desc())
         .limit(30)
         .all())

        result = []
        for r in rows:
            result.append({
                'campana': r.campana,
                'total': r.total,
                'respondidos': int(r.respondidos or 0),
                'inicio': r.inicio.isoformat() if r.inicio else None,
                'fin': r.fin.isoformat() if r.fin else None,
                'tasa_respuesta': round(100 * int(r.respondidos or 0) / r.total, 1) if r.total else 0,
            })
        return jsonify({'ok': True, 'campanas': result})
    except Exception as e:
        log.error('[wa_unificado] api_campanas error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ── API: Config comercial (proxy) ─────────────────────────────────────────────
@wa_unificado_bp.route('/api/config')
@login_required
def api_config():
    err = _require_wa_role()
    if err:
        return err
    try:
        from app.models.wa_commercial_config import WaCommercialConfig
        from app.services.wa_seguimiento import limites
        cfg = {c: WaCommercialConfig.get(c) for c in ['pausa_activa', 'presupuesto_mensual_soles']}
        cfg['hora_inicio'] = WaCommercialConfig.get('ventana_inicio')
        cfg['hora_fin'] = WaCommercialConfig.get('ventana_fin')
        cfg['limite'], cfg['descanso'] = limites()
        return jsonify({'ok': True, 'config': cfg})
    except Exception as e:
        log.error('[wa_unificado] api_config error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ── API: Estado de campaña (proxy) ────────────────────────────────────────────
@wa_unificado_bp.route('/api/estado')
@login_required
def api_estado():
    err = _require_wa_role()
    if err:
        return err
    try:
        import os
        marketing_on = os.environ.get('WA_MARKETING_ENABLED', 'false').lower() == 'true'
        from app.models.wa_commercial_config import WaCommercialConfig
        pausa = WaCommercialConfig.get('pausa_activa', False)
        return jsonify({
            'ok': True,
            'marketing_enabled': marketing_on,
            'pausa_activa': bool(pausa),
            'modo': 'fase2' if os.environ.get('WA_MOTOR_FASE2', '').lower() == 'true' else 'fase1',
        })
    except Exception as e:
        log.error('[wa_unificado] api_estado error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500


# ── API: Novedades conversaciones (polling) ───────────────────────────────────
@wa_unificado_bp.route('/api/novedades-conv')
@login_required
def api_novedades_conv():
    err = _require_wa_role()
    if err:
        return err
    try:
        desde_id = int(request.args.get('desde_id', 0))
        nuevos = (WaMessage.query
                  .filter(WaMessage.id > desde_id)
                  .order_by(WaMessage.id.asc())
                  .limit(20)
                  .all())
        esperando = WaBotSession.query.filter(
            WaBotSession.estado_atencion == 'esperando'
        ).count()
        ultimo_id = nuevos[-1].id if nuevos else desde_id
        return jsonify({
            'ok': True,
            'nuevos': len(nuevos),
            'ultimo_id': ultimo_id,
            'esperando_asesor': esperando,
        })
    except Exception as e:
        log.error('[wa_unificado] api_novedades_conv error: %s', e)
        return jsonify({'ok': False, 'error': 'error interno'}), 500
