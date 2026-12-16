"""
API de lectura para el dashboard (T3) — Centro de Campañas Email.

Autenticación: sesión Flask-Login + rol Master, Trader u Operador.
Todos los endpoints son GET o POST de control (sin escritura al worker aún).

Rutas:
  GET  /api/campanas/resumen           — métricas ejecutivas globales
  GET  /api/campanas/lotes             — lista de lotes (recientes primero)
  GET  /api/campanas/lotes/<id>        — detalle de un lote (también en ingest_bp)
  GET  /api/campanas/jornada-actual    — estado de la jornada de hoy
  GET  /api/campanas/bandejas          — estado operativo de cada bandeja
  GET  /api/campanas/rebotes/resumen   — distribución por dominio y tipo
  GET  /api/campanas/respuestas/lista  — respuestas positivas recientes
  GET  /api/campanas/entregabilidad    — tasas de entrega y rebotes
  GET  /api/campanas/sync/estado       — frescura de la sincronización T1→T3
  POST /api/campanas/control           — registra orden operativa (sin escritura real)
"""
import logging
from datetime import date, datetime, timezone, timedelta

from flask import Blueprint, jsonify, request
from flask_login import login_required, current_user
from sqlalchemy import func, desc

from app.extensions import db
from app.campanas_email.models import (
    CampanaLote,
    CampanaComunicacion,
    CampanaRebote,
    CampanaRespuesta,
    CampanaBandeja,
    CampanaControl,
    CampanaSyncMeta,
)
from app.campanas_email.services import get_sync_meta

log = logging.getLogger(__name__)

campanas_api_bp = Blueprint(
    "campanas_api",
    __name__,
    url_prefix="/api/campanas",
)

_ROLES_LECTURA = {"Master", "Trader", "Operador", "Middle Office"}
_ROLES_CONTROL = {"Master", "Operador"}

FECHA_HOY_LIMA = date.today().isoformat  # callable — siempre fresco


def _require_roles(roles: set):
    """Verifica que el usuario tenga al menos uno de los roles indicados."""
    if not current_user.is_authenticated:
        return jsonify({"ok": False, "error": "Autenticación requerida"}), 401
    if current_user.role not in roles:
        return jsonify({"ok": False, "error": "Sin permisos"}), 403
    return None


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/resumen
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/resumen", methods=["GET"])
@login_required
def resumen_ejecutivo():
    """Métricas ejecutivas globales de la última campaña activa o completa."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    # Lote más reciente
    lote = (
        CampanaLote.query
        .order_by(desc(CampanaLote.ultima_comunicacion_at),
                  desc(CampanaLote.creado_en_flask_at))
        .first()
    )

    if lote is None:
        return jsonify({"ok": True, "lote": None, "mensaje": "Sin datos aún"}), 200

    sync = get_sync_meta(None)
    return jsonify({
        "ok": True,
        "lote": lote.to_dict(),
        "sync_global": {
            "eventos_recibidos":  sync.eventos_recibidos,
            "eventos_procesados": sync.eventos_procesados,
            "antiguedad_minutos": sync.antiguedad_minutos(),
        },
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/lotes
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/lotes", methods=["GET"])
@login_required
def listar_lotes():
    """Lista de lotes ordenados por reciente. Parámetro ?limit=N (default 20)."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    limit = min(int(request.args.get("limit", 20)), 100)
    lotes = (
        CampanaLote.query
        .order_by(desc(CampanaLote.ultima_comunicacion_at),
                  desc(CampanaLote.creado_en_flask_at))
        .limit(limit)
        .all()
    )
    return jsonify({
        "ok": True,
        "lotes": [l.to_dict() for l in lotes],
        "total": len(lotes),
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/lotes/<lote_id>
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/lotes/<lote_id>", methods=["GET"])
@login_required
def detalle_lote(lote_id: str):
    """Detalle completo de un lote + métricas de sync."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    lote = CampanaLote.query.filter_by(lote_id=lote_id).first()
    if lote is None:
        return jsonify({"ok": False, "error": f"Lote {lote_id!r} no encontrado"}), 404

    sync = get_sync_meta(lote_id)
    return jsonify({
        "ok": True,
        "lote": lote.to_dict(),
        "sync": {
            "eventos_recibidos":  sync.eventos_recibidos,
            "eventos_procesados": sync.eventos_procesados,
            "eventos_duplicados": sync.eventos_duplicados,
            "ultimo_evento_at": (
                sync.ultimo_evento_at.isoformat()
                if sync.ultimo_evento_at else None
            ),
            "ultimo_estado_lote_at": (
                sync.ultimo_estado_lote_at.isoformat()
                if sync.ultimo_estado_lote_at else None
            ),
        },
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/jornada-actual
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/jornada-actual", methods=["GET"])
@login_required
def jornada_actual():
    """Estado de la jornada de hoy: comunicaciones enviadas, por bandeja."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    hoy = date.today().isoformat()

    # Total comunicaciones hoy
    total_hoy = (
        db.session.query(func.count(CampanaComunicacion.id))
        .filter(CampanaComunicacion.fecha_jornada == hoy)
        .scalar()
    )

    # Por bandeja
    por_bandeja = (
        db.session.query(
            CampanaComunicacion.bandeja,
            func.count(CampanaComunicacion.id).label("n"),
        )
        .filter(CampanaComunicacion.fecha_jornada == hoy)
        .group_by(CampanaComunicacion.bandeja)
        .all()
    )

    return jsonify({
        "ok": True,
        "fecha_jornada": hoy,
        "comunicaciones_hoy": total_hoy,
        "por_bandeja": {row.bandeja: row.n for row in por_bandeja},
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/bandejas
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/bandejas", methods=["GET"])
@login_required
def estado_bandejas():
    """Estado operativo actual de todas las bandejas."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    bandejas = CampanaBandeja.query.order_by(CampanaBandeja.nombre).all()
    return jsonify({
        "ok": True,
        "bandejas": [b.to_dict() for b in bandejas],
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/rebotes/resumen
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/rebotes/resumen", methods=["GET"])
@login_required
def rebotes_resumen():
    """
    Distribución de rebotes por dominio y tipo.
    Parámetro opcional ?lote_id=... para filtrar.
    """
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    lote_id = request.args.get("lote_id")
    q = db.session.query(
        CampanaRebote.email_dominio,
        CampanaRebote.rebote_tipo,
        func.count(CampanaRebote.id).label("n"),
    )
    if lote_id:
        q = q.filter(CampanaRebote.lote_id == lote_id)

    rows = (
        q.group_by(CampanaRebote.email_dominio, CampanaRebote.rebote_tipo)
        .order_by(desc("n"))
        .limit(50)
        .all()
    )

    # Totales
    total_hard = sum(r.n for r in rows if r.rebote_tipo == "hard")
    total_soft = sum(r.n for r in rows if r.rebote_tipo == "soft")

    return jsonify({
        "ok": True,
        "lote_id": lote_id,
        "total_hard": total_hard,
        "total_soft": total_soft,
        "por_dominio": [
            {
                "dominio":     r.email_dominio or "(sin dominio)",
                "rebote_tipo": r.rebote_tipo,
                "n":           r.n,
            }
            for r in rows
        ],
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/respuestas/lista
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/respuestas/lista", methods=["GET"])
@login_required
def respuestas_lista():
    """
    Respuestas recientes. Parámetros: ?clasificacion=respuesta_positiva&limit=50
    """
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    clasificacion = request.args.get("clasificacion")
    limit = min(int(request.args.get("limit", 50)), 200)

    q = CampanaRespuesta.query
    if clasificacion:
        q = q.filter(CampanaRespuesta.clasificacion == clasificacion)
    respuestas = (
        q.order_by(desc(CampanaRespuesta.procesado_en_flask))
        .limit(limit)
        .all()
    )

    return jsonify({
        "ok": True,
        "total": len(respuestas),
        "respuestas": [
            {
                "event_id":          r.event_id,
                "lote_id":           r.lote_id,
                "clasificacion":     r.clasificacion,
                "bandeja_receptora": r.bandeja_receptora,
                "email_dominio":     r.email_dominio,
                "correlacion_metodo": r.correlacion_metodo,
                "recibido_at": (
                    r.recibido_at.isoformat() if r.recibido_at else None
                ),
                "procesado_en_flask": r.procesado_en_flask.isoformat(),
            }
            for r in respuestas
        ],
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/entregabilidad
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/entregabilidad", methods=["GET"])
@login_required
def entregabilidad():
    """
    Tasas de entrega y rebotes para los últimos N días.
    Parámetro ?dias=30 (default 30, max 90).
    """
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    dias = min(int(request.args.get("dias", 30)), 90)
    desde = (datetime.now(timezone.utc) - timedelta(days=dias))

    total_enviados = (
        db.session.query(func.count(CampanaComunicacion.id))
        .filter(CampanaComunicacion.recibido_at >= desde)
        .scalar()
    ) or 0

    total_rebotes_hard = (
        db.session.query(func.count(CampanaRebote.id))
        .filter(
            CampanaRebote.rebote_tipo == "hard",
            CampanaRebote.recibido_at >= desde,
        )
        .scalar()
    ) or 0

    total_rebotes_soft = (
        db.session.query(func.count(CampanaRebote.id))
        .filter(
            CampanaRebote.rebote_tipo == "soft",
            CampanaRebote.recibido_at >= desde,
        )
        .scalar()
    ) or 0

    total_respuestas_pos = (
        db.session.query(func.count(CampanaRespuesta.id))
        .filter(
            CampanaRespuesta.clasificacion == "respuesta_positiva",
            CampanaRespuesta.procesado_en_flask >= desde,
        )
        .scalar()
    ) or 0

    tasa_rebote = None
    tasa_respuesta = None
    if total_enviados:
        total_b = total_rebotes_hard + total_rebotes_soft
        tasa_rebote    = round(total_b * 100.0 / total_enviados, 2)
        tasa_respuesta = round(total_respuestas_pos * 100.0 / total_enviados, 2)

    return jsonify({
        "ok": True,
        "periodo_dias":        dias,
        "total_enviados":      total_enviados,
        "total_rebotes_hard":  total_rebotes_hard,
        "total_rebotes_soft":  total_rebotes_soft,
        "total_respuestas_pos": total_respuestas_pos,
        "tasa_rebote_pct":     tasa_rebote,
        "tasa_respuesta_pct":  tasa_respuesta,
        "alerta_critica":      (
            tasa_rebote is not None and tasa_rebote >= 10.0
        ),
        "alerta_alta":         (
            tasa_rebote is not None and 5.0 <= tasa_rebote < 10.0
        ),
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/sync/estado
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/sync/estado", methods=["GET"])
@login_required
def sync_estado():
    """Frescura de la sincronización T1→T3."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    meta = get_sync_meta(None)
    return jsonify({
        "ok": True,
        "eventos_recibidos":  meta.eventos_recibidos,
        "eventos_procesados": meta.eventos_procesados,
        "eventos_duplicados": meta.eventos_duplicados,
        "eventos_error":      meta.eventos_error,
        "primer_evento_at": (
            meta.primer_evento_at.isoformat() if meta.primer_evento_at else None
        ),
        "ultimo_evento_at": (
            meta.ultimo_evento_at.isoformat() if meta.ultimo_evento_at else None
        ),
        "antiguedad_minutos": meta.antiguedad_minutos(),
        "worker_dry_run":     meta.worker_dry_run,
        "worker_pause_mode":  meta.worker_pause_mode,
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/campanas/control  — orden operativa
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/control", methods=["POST"])
@login_required
def registrar_control():
    """
    Registra una orden operativa (pausa, reanudación, ajuste_config).

    IMPORTANTE: Las órdenes se persisten pero NO se transmiten al worker.
    La integración real (escritura al worker) está desactivada en esta versión.

    Body: {"tipo": "pausa|reanudacion|ajuste_config", "notas": "...", "parametros": {...}}
    """
    err = _require_roles(_ROLES_CONTROL)
    if err:
        return err

    data = request.get_json(silent=True) or {}
    tipo = str(data.get("tipo", "")).strip().lower()
    if tipo not in {"pausa", "reanudacion", "ajuste_config"}:
        return jsonify({"ok": False, "error": f"tipo inválido: {tipo!r}"}), 422

    import json
    parametros = data.get("parametros")
    orden = CampanaControl(
        tipo=tipo,
        estado="pendiente",
        solicitado_por_id=current_user.id,
        parametros_json=json.dumps(parametros) if parametros else None,
        notas=str(data.get("notas", ""))[:500] or None,
    )
    db.session.add(orden)
    db.session.commit()

    log.info(
        "[campanas_control] Orden %s registrada por user_id=%s — SIN efecto en worker",
        tipo, current_user.id,
    )

    return jsonify({
        "ok": True,
        "id":    orden.id,
        "tipo":  orden.tipo,
        "estado": orden.estado,
        "advertencia": (
            "Escritura al worker desactivada. "
            "La orden queda registrada pero no se ejecutará hasta la integración final."
        ),
    }), 200

# ─────────────────────────────────────────────────────────────────────────────
# Página HTML — /campanas/email
# ─────────────:campanas_page_bp sirve la SPA del Centro de Campañas.
# ─────────────────────────────────────────────────────────────────────────────

from flask import render_template, redirect, url_for

campanas_page_bp = Blueprint(
    "campanas_page",
    __name__,
    url_prefix="/campanas",
)

import os as _os

@campanas_page_bp.route("/email")
@login_required
def centro_campanas():
    """Vista principal del Centro de Campañas Email."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return redirect(url_for("auth.login"))
    cc_mode = _os.environ.get("CC_MODE", "integration")
    return render_template("campanas_email/index.html", cc_mode=cc_mode)
