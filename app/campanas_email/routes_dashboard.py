"""
API de lectura para el dashboard (T3) — Centro de Campañas Email.

Autenticación: sesión Flask-Login + rol Master, Trader u Operador.
Todos los endpoints son GET o POST de control (sin escritura al worker aún).

Rutas:
  GET  /api/campanas/status            — estado de jornada + TC + bandejas (Resumen)
  GET  /api/campanas/metricas          — métricas mensuales (Resumen)
  GET  /api/campanas/resumen           — métricas ejecutivas globales
  GET  /api/campanas/lotes             — lotes A/B + lista completa
  GET  /api/campanas/lotes/<id>        — detalle de un lote
  GET  /api/campanas/calendario        — calendario mensual con feriados peruanos
  GET  /api/campanas/jornada-actual    — estado de la jornada de hoy
  GET  /api/campanas/bandejas          — estado operativo de cada bandeja
  GET  /api/campanas/rebotes/resumen   — distribución por dominio y tipo
  GET  /api/campanas/respuestas/lista  — respuestas positivas recientes
  GET  /api/campanas/entregabilidad    — tasas de entrega, rebotes y salud
  GET  /api/campanas/concentracion     — diversificación de dominios
  GET  /api/campanas/config            — configuración de bloques
  GET  /api/campanas/salud             — salud de servicios + log
  GET  /api/campanas/alertas           — alertas activas
  GET  /api/campanas/prospectos        — lista paginada de prospectos
  GET  /api/campanas/prospectos/<id>   — detalle de un prospecto
  GET  /api/campanas/sync/estado       — frescura de la sincronización T1→T3
  POST /api/campanas/control           — registra orden operativa
  POST /api/campanas/pausa             — atajo: pausa la campaña
  POST /api/campanas/reanudar          — atajo: reanuda la campaña
"""
import calendar
import json
import logging
import os
from datetime import date, datetime, timezone, timedelta
from typing import Optional

from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from sqlalchemy import func, desc

from app.extensions import db
from app.campanas_email.models import (
    CampanaLote,
    CampanaComunicacion,
    CampanaRebote,
    CampanaRespuesta,
    CampanaRetiro,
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

# ── Configuración de campaña ──────────────────────────────────────────────────
_BLOQUES_HORARIOS       = ["09:30", "10:30", "11:30", "12:30"]
_CUOTA_DIARIA_BANDEJA   = int(os.environ.get('CAMPANA_CUOTA_DIARIA_BANDEJA',  '25'))   # worker: EMAIL_MAX_POR_BANDEJA_DIA=25
_CUOTA_MENSUAL_BANDEJA  = int(os.environ.get('CAMPANA_CUOTA_MENSUAL_BANDEJA', '500'))  # 25 × 20 jornadas
_EMAILS_POR_JORNADA     = int(os.environ.get('CAMPANA_EMAILS_POR_JORNADA',    '75'))   # 25 × 3 bandejas
_EMPRESAS_OBJETIVO      = 600
_BANDEJAS_EMAIL      = {
    "ggarcia":  "ggarcia@qoricash.pe",
    "gerencia": "gerencia@qoricash.pe",
    "info":     "info@qoricash.pe",
}

# Dominios de correo público — no identifican empresa, se excluyen del conteo RUC+dominio.
# Fuente única para todos los endpoints (metricas, concentracion, entregabilidad).
_DOMINIOS_PUBLICOS_SET = {
    "gmail.com", "hotmail.com", "outlook.com", "yahoo.com",
    "icloud.com", "live.com", "yahoo.es", "hotmail.es",
    "me.com", "msn.com", "googlemail.com",
}


def _empresas_periodo(desde: datetime) -> dict:
    """
    Calcula empresas únicas para un período con criterio uniforme:
      - RUC únicos (identificación directa)
      - Dominios corporativos únicos sin RUC (fallback), excluyendo dominios ya
        representados por algún RUC para evitar doble-conteo.
      - Destinatarios en dominios públicos: comunicaciones individuales (no dominios).

    Retorna: {rucs, corp_dominios, empresas_unicas, destinatarios_publicos}
    Usar este helper en TODOS los endpoints para garantizar coherencia.
    """
    rucs = db.session.query(
        func.count(func.distinct(CampanaComunicacion.ruc))
    ).filter(
        CampanaComunicacion.recibido_at >= desde,
        CampanaComunicacion.ruc.isnot(None),
    ).scalar() or 0

    # Dominios ya cubiertos por al menos un RUC → no contar otra vez vía dominio
    _doms_con_ruc = {d for (d,) in db.session.query(
        func.distinct(CampanaComunicacion.email_dominio)
    ).filter(
        CampanaComunicacion.recibido_at >= desde,
        CampanaComunicacion.ruc.isnot(None),
        CampanaComunicacion.email_dominio.isnot(None),
    ).all() if d}

    # Dominios únicos sin RUC → corporativos que no estén ya cubiertos por RUC
    _doms_sin_ruc = db.session.query(
        func.distinct(CampanaComunicacion.email_dominio)
    ).filter(
        CampanaComunicacion.recibido_at >= desde,
        CampanaComunicacion.ruc.is_(None),
        CampanaComunicacion.email_dominio.isnot(None),
    ).all()
    corp_dominios = sum(
        1 for (d,) in _doms_sin_ruc
        if d and d.lower() not in _DOMINIOS_PUBLICOS_SET and d not in _doms_con_ruc
    )

    # Comunicaciones individuales a dominios públicos (gmail/hotmail/etc.) sin RUC
    dest_publicos = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.recibido_at >= desde,
        CampanaComunicacion.ruc.is_(None),
        CampanaComunicacion.email_dominio.in_(list(_DOMINIOS_PUBLICOS_SET)),
    ).scalar() or 0

    return {
        "rucs":                   rucs,
        "corp_dominios":          corp_dominios,
        "empresas_unicas":        rucs + corp_dominios,
        "destinatarios_publicos": dest_publicos,
    }

# Feriados nacionales peruanos para cómputo de días hábiles
_PERU_HOLIDAYS: dict = {
    (2026, 1,  1): "Año Nuevo",
    (2026, 4,  2): "Jueves Santo",
    (2026, 4,  3): "Viernes Santo",
    (2026, 5,  1): "Día del Trabajo",
    (2026, 6,  7): "Batalla de Arica",
    (2026, 6, 29): "San Pedro y San Pablo",
    (2026, 7, 28): "Independencia",
    (2026, 7, 29): "Gran Unidad",
    (2026, 8, 30): "Santa Rosa",
    (2026, 10, 8): "Angamos",
    (2026, 11, 1): "Todos los Santos",
    (2026, 12, 8): "Inmaculada",
    (2026, 12, 9): "Ayacucho",
    (2026, 12, 25): "Navidad",
    (2027, 1,  1): "Año Nuevo",
    (2027, 3, 25): "Jueves Santo",
    (2027, 3, 26): "Viernes Santo",
    (2027, 5,  1): "Día del Trabajo",
    (2027, 6,  7): "Batalla de Arica",
    (2027, 6, 29): "San Pedro y San Pablo",
    (2027, 7, 28): "Independencia",
    (2027, 7, 29): "Gran Unidad",
    (2027, 8, 30): "Santa Rosa",
    (2027, 10, 8): "Angamos",
    (2027, 11, 1): "Todos los Santos",
    (2027, 12, 8): "Inmaculada",
    (2027, 12, 9): "Ayacucho",
    (2027, 12, 25): "Navidad",
}

_MESES_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
    5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
    9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
}


def _peru_holiday(d: date) -> Optional[str]:
    return _PERU_HOLIDAYS.get((d.year, d.month, d.day))


def _get_working_days(year: int, month: int) -> list:
    """
    Retorna lista de (date, lote_letra) para días hábiles del mes.
    Excluye fines de semana y feriados peruanos.
    Alterna A (impares) / B (pares).
    """
    _, days_in_month = calendar.monthrange(year, month)
    result = []
    idx = 0
    for day_num in range(1, days_in_month + 1):
        d = date(year, month, day_num)
        if d.weekday() >= 5:
            continue
        if _peru_holiday(d):
            continue
        idx += 1
        result.append((d, "A" if idx % 2 == 1 else "B"))
    return result


def _lote_activo_hoy() -> dict:
    """Retorna información del lote activo de hoy.

    Prioriza evidencia en DB (lote diario con fecha_hoy en lote_id).
    Si no hay evidencia en DB, usa el calendario teórico (alternancia A/B).

    Retorna dict con:
        letra:       'A' | 'B' | None
        lote_id:     id real si confirmado, None si solo teórico
        confirmado:  True si existe en DB, False si es solo calendario
    """
    import re as _re_lote
    today = date.today()
    today_str = today.isoformat()

    # Buscar lote diario en DB con fecha de hoy en lote_id
    try:
        lotes_hoy = (
            CampanaLote.query
            .filter(
                CampanaLote.lote_id.like(f"{today_str}%"),
                CampanaLote.es_mensual == False,  # noqa: E712
            )
            .order_by(desc(CampanaLote.ultima_comunicacion_at))
            .first()
        )
        if lotes_hoy:
            partes = lotes_hoy.lote_id.rsplit("-", 1)
            letra_db = partes[-1].upper() if len(partes) > 1 and len(partes[-1]) <= 2 else None
            return {"letra": letra_db, "lote_id": lotes_hoy.lote_id, "confirmado": True}
    except Exception:
        pass

    # Fallback: calendario teórico (no confirmado por DB)
    for d, lote in _get_working_days(today.year, today.month):
        if d == today:
            return {"letra": lote, "lote_id": None, "confirmado": False}
    return {"letra": None, "lote_id": None, "confirmado": False}


def _relative_time(dt: Optional[datetime]) -> Optional[str]:
    if not dt:
        return None
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    diff = int((now - dt).total_seconds())
    if diff < 60:
        return f"hace {diff}s"
    if diff < 3600:
        return f"hace {diff // 60} min"
    if diff < 86400:
        return f"hace {diff // 3600}h"
    return f"hace {diff // 86400}d"


def _require_roles(roles: set):
    if not current_user.is_authenticated:
        return jsonify({"ok": False, "error": "Autenticación requerida"}), 401
    if current_user.role not in roles:
        return jsonify({"ok": False, "error": "Sin permisos"}), 403
    return None


def _require_write_enabled():
    """Bloquea operaciones de escritura cuando CC_WRITE_ENABLED no está activo.

    Por defecto (primer despliegue, modo solo-lectura) todas las operaciones
    POST que modifiquen estado retornan 503.  Activar con:
      CC_WRITE_ENABLED=true  en las variables de entorno del servidor.
    """
    if not current_app.config.get("CC_WRITE_ENABLED", False):
        return jsonify({
            "ok": False,
            "error": "Dashboard en modo solo-lectura. Escritura desactivada (CC_WRITE_ENABLED=false).",
            "code": "READ_ONLY_MODE",
        }), 503
    return None


_TC_FRESHNESS_MIN = 45          # Alineado con worker: TC_FRESHNESS_HOURS=0.75
_LIMA_OFFSET      = timedelta(hours=-5)


def _get_tc():
    """Retorna dict con tipo de cambio actual desde ExchangeRate (precio comercial).

    Fuente: ExchangeRate — precio comercial QoriCash fijado por traders.
    Distinto de DatatecRate (precio interbancario DATATEC de referencia).
    El worker usa su propia copia sincronizada desde la API a las 08:50 Lima.
    Umbral de vigencia: 45 min — alineado con el worker (TC_FRESHNESS_HOURS=0.75).
    """
    try:
        from app.models.exchange_rate import ExchangeRate
        tc = ExchangeRate.query.order_by(ExchangeRate.updated_at.desc()).first()
        if tc and tc.updated_at:
            now    = datetime.now(timezone.utc)
            tc_dt  = tc.updated_at
            if tc_dt.tzinfo is None:
                # ExchangeRate.updated_at usa now_peru() → naive Lima (UTC−5), no UTC
                tc_dt = tc_dt.replace(tzinfo=timezone(timedelta(hours=-5)))
            age_min    = (now - tc_dt).total_seconds() / 60
            tc_dt_lima = tc_dt   # Lima-aware; sin resta adicional
            buy  = float(tc.buy_rate)
            sell = float(tc.sell_rate)
            if age_min < 0:
                estado_tc = "stale"
            elif age_min < _TC_FRESHNESS_MIN:
                estado_tc = "vigente"
            elif age_min < 120:
                estado_tc = "desactualizado"
            else:
                estado_tc = "stale"
            # DatatecRate (interbancario de referencia) para comparación informativa
            tc_ref = None
            try:
                from app.models.datatec_rate import DatatecRate
                dt = DatatecRate.query.first()
                if dt and float(dt.compra) > 0:
                    tc_ref = {
                        "compra": float(dt.compra),
                        "venta":  float(dt.venta),
                        "fuente": "DATATEC (interbancario referencia)",
                    }
            except Exception:
                pass
            return {
                "compra":        buy,
                "venta":         sell,
                "compra_label":  f"{buy:.4f}",
                "venta_label":   f"{sell:.4f}",
                "fecha":         tc_dt_lima.strftime("%-d/%-m/%Y"),
                "vigente":       estado_tc == "vigente",
                "estado_tc":     estado_tc,
                "age_minutes":   round(age_min, 1),
                "ultima":        _relative_time(tc_dt),
                "fuente":        "ExchangeRate (precio comercial QoriCash)",
                "tc_referencia": tc_ref,
            }
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
    return {
        "compra": None, "venta": None, "fecha": None,
        "vigente": False, "estado_tc": "no_disponible",
        "age_minutes": None, "ultima": None,
        "fuente": "ExchangeRate (precio comercial QoriCash)",
        "tc_referencia": None,
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/status  — estado de jornada + TC + bandejas (para Resumen)
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/status", methods=["GET"])
@login_required
def campana_status():
    """
    Estado en tiempo real de la jornada activa.
    El Resumen view y el polling de TC usan este endpoint.
    """
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    hoy = date.today().isoformat()
    now = datetime.now(timezone.utc)
    # Lima = UTC-5
    lima_total_min = (now.hour * 60 + now.minute - 300) % 1440

    # Comunicaciones de hoy
    total_hoy = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.fecha_jornada == hoy
    ).scalar() or 0

    aceptados_hoy = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.fecha_jornada == hoy,
        CampanaComunicacion.gmail_message_id.isnot(None),
    ).scalar() or 0

    # Rebotes recibidos hoy (UTC midnight)
    today_utc = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    rebotados_hoy = db.session.query(func.count(CampanaRebote.id)).filter(
        CampanaRebote.recibido_at >= today_utc,
    ).scalar() or 0

    # Bloques: calcular completados según hora Lima
    def _bloque_min(t: str) -> int:
        h, m = map(int, t.split(":"))
        return h * 60 + m

    bloques_completados = sum(
        1 for t in _BLOQUES_HORARIOS if _bloque_min(t) < lima_total_min
    )
    proximo_bloque = next(
        (t for t in _BLOQUES_HORARIOS if _bloque_min(t) >= lima_total_min), None
    )

    # Programados jornada: usar el plan configurado, no una proyección del ritmo.
    # La proyección (total_hoy / bloques_completados * bloques_totales) altera el plan
    # original cuando hay exclusiones previas al envío — eso es incorrecto.
    # El plan autorizado es _EMAILS_POR_JORNADA (capacidad diaria configurada).
    # En el futuro podrá obtenerse del lote activo si éste define una meta_diaria.
    bloques_totales = len(_BLOQUES_HORARIOS)
    programados_jornada = _EMAILS_POR_JORNADA
    # Pendientes ejecutables = plan - enviados hasta ahora (no negativo).
    # No confundir con rebotes post-envío: rebotados_hoy son posteriores a la aceptación.
    pendientes_jornada = max(0, programados_jornada - total_hoy)

    # Estado de la jornada: distingue progreso temporal de ejecución real
    horario_cerrado = bloques_completados >= bloques_totales
    if total_hoy == 0 and not horario_cerrado:
        jornada_estado = "pendiente"
    elif total_hoy >= programados_jornada:
        jornada_estado = "completada"
    elif horario_cerrado and total_hoy < programados_jornada:
        jornada_estado = "incompleta_horario_cerrado"
    else:
        jornada_estado = "en_progreso"
    # Porcentaje basado en ejecución real (no en bloques horarios)
    ejecucion_pct = round(total_hoy * 100.0 / programados_jornada, 1) if programados_jornada else 0

    # Lote activo hoy
    lote_activo = _lote_activo_hoy()

    # Bandejas — cuota diaria
    hoy_str = date.today().isoformat()
    bandejas_data = []
    for nombre, email in _BANDEJAS_EMAIL.items():
        enviados_hoy_b = db.session.query(func.count(CampanaComunicacion.id)).filter(
            CampanaComunicacion.bandeja == nombre,
            CampanaComunicacion.fecha_jornada == hoy_str,
        ).scalar() or 0
        pct = round(enviados_hoy_b * 100.0 / _CUOTA_DIARIA_BANDEJA, 1)
        bj = CampanaBandeja.query.filter_by(nombre=nombre).first()
        estado = (bj.worker_estado or "activo") if bj else "activo"
        alerta = bj.worker_motivo if bj else None
        saldo_diario = max(0, _CUOTA_DIARIA_BANDEJA - enviados_hoy_b)
        bandejas_data.append({
            "email":         email,
            "cuota_pct":     pct,
            "cuota_enviada": enviados_hoy_b,
            "cuota_max":     _CUOTA_DIARIA_BANDEJA,
            "saldo_diario":  saldo_diario,
            "estado":        estado,
            "alerta":        alerta,
        })

    # Pausa mode: check CampanaControl for the most recent pause/reanudacion order,
    # then fall back to meta.worker_pause_mode (set by the worker after applying the order).
    meta = get_sync_meta(None)
    ultima_orden = (
        CampanaControl.query
        .filter(
            CampanaControl.tipo.in_(["pausa", "reanudacion"]),
            CampanaControl.estado.in_(["pendiente", "confirmada"]),
        )
        .order_by(desc(CampanaControl.solicitado_at))
        .first()
    )
    if ultima_orden is not None:
        campaign_paused = ultima_orden.tipo == "pausa"
    else:
        campaign_paused = bool(meta.worker_pause_mode)

    return jsonify({
        "ok": True,
        "hoy": {
            "fecha":               hoy,
            "bloques_completados": bloques_completados,
            "bloques_totales":     bloques_totales,
            "bloques_horarios":    _BLOQUES_HORARIOS,
            "programados_jornada":  programados_jornada,
            "programados_hoy":      programados_jornada,  # alias compatibilidad
            "realizados_hoy":       total_hoy,            # comunicaciones enviadas
            "aceptados_hoy":        aceptados_hoy,        # con gmail_message_id
            "pendientes_hoy":       pendientes_jornada,   # plan - realizados
            "rebotados_hoy":        rebotados_hoy,        # post-envío (≠ exclusión previa)
            "excluidos_disponible": False,                # no hay campo pre-send en DB
            "proximo_bloque":       proximo_bloque,
            # Estado de ejecución: separado del progreso temporal de bloques
            "jornada_estado":       jornada_estado,       # pendiente|en_progreso|completada|incompleta_horario_cerrado
            "ejecucion_pct":        ejecucion_pct,        # % basado en realizados/programados
        },
        "config": {
            # lote_activo: letra 'A'/'B'/None para display (compatibilidad JS)
            "lote_activo":           lote_activo.get("letra"),
            # Información extendida del lote activo
            "lote_activo_confirmado": lote_activo.get("confirmado", False),
            "lote_activo_lote_id":    lote_activo.get("lote_id"),
        },
        "bandejas":       bandejas_data,
        "campaign_paused": campaign_paused,
        "write_enabled":   current_app.config.get("CC_WRITE_ENABLED", False),
        "tipo_cambio":    _get_tc(),
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/metricas  — métricas mensuales (Resumen view)
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/metricas", methods=["GET"])
@login_required
def campana_metricas():
    """Métricas de alcance, actividad y resultado comercial del mes."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    now = datetime.now(timezone.utc)
    mes_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)

    # Enviados totales (mes)
    emails_enviados = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.recibido_at >= mes_start
    ).scalar() or 0

    # Aceptados (gmail_message_id presente — confirmación de procesamiento Gmail)
    # Nota: ausencia de gmail_message_id ≠ rechazo; puede ser que el worker no lo almacenara.
    emails_aceptados = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.recibido_at >= mes_start,
        CampanaComunicacion.gmail_message_id.isnot(None),
    ).scalar() or 0
    # aceptacion_disponible: True solo si hay evidencia real de aceptación por Gmail
    aceptacion_disponible = emails_aceptados > 0

    # Rebotados
    emails_rebotados = db.session.query(func.count(CampanaRebote.id)).filter(
        CampanaRebote.recibido_at >= mes_start
    ).scalar() or 0

    # Empresas únicas: criterio uniforme via _empresas_periodo (evita doble-conteo RUC+dominio).
    # Ver _DOMINIOS_PUBLICOS_SET para dominios excluidos del fallback.
    _emp = _empresas_periodo(mes_start)
    _rucs_identificados    = _emp["rucs"]
    _doms_corporativos     = _emp["corp_dominios"]
    empresas_unicas        = _emp["empresas_unicas"]
    _destinatarios_dom_pub = _emp["destinatarios_publicos"]

    # Cobertura de identificación
    _total_registros_mes = emails_enviados  # mismo conjunto
    _registros_con_ruc = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.recibido_at >= mes_start,
        CampanaComunicacion.ruc.isnot(None),
    ).scalar() or 0
    cobertura_ruc_pct = round(_registros_con_ruc * 100.0 / _total_registros_mes, 1) if _total_registros_mes else 0.0

    # Dominios únicos
    dominios_unicos = db.session.query(
        func.count(func.distinct(CampanaComunicacion.email_dominio))
    ).filter(CampanaComunicacion.recibido_at >= mes_start).scalar() or 0

    # Top-3 dominios para concentración
    top_dom = (
        db.session.query(
            CampanaComunicacion.email_dominio,
            func.count(CampanaComunicacion.id).label("n"),
        )
        .filter(CampanaComunicacion.recibido_at >= mes_start)
        .group_by(CampanaComunicacion.email_dominio)
        .order_by(desc("n"))
        .limit(3)
        .all()
    )
    top3_sum = sum(r.n for r in top_dom) if top_dom else 0
    conc_top3_pct = round(top3_sum * 100.0 / emails_enviados, 1) if emails_enviados else 0.0

    frecuencia = round(emails_enviados / empresas_unicas, 2) if empresas_unicas else 0.0

    # Respuestas positivas
    emails_respondidos = db.session.query(func.count(CampanaRespuesta.id)).filter(
        CampanaRespuesta.clasificacion == "respuesta_positiva",
        CampanaRespuesta.procesado_en_flask >= mes_start,
    ).scalar() or 0

    # Calendario del mes
    working_days = _get_working_days(now.year, now.month)
    today = date.today()
    jornadas_habiles_mes         = len(working_days)
    jornadas_habiles_transcurridas = sum(1 for d, _ in working_days if d < today)
    # Jornadas con actividad: días distintos con al menos una comunicación
    jornadas_con_actividad = db.session.query(
        func.count(func.distinct(CampanaComunicacion.fecha_jornada))
    ).filter(
        CampanaComunicacion.recibido_at >= mes_start,
    ).scalar() or 0
    # Jornadas completadas: días que alcanzaron la cuota configurada (_EMAILS_POR_JORNADA)
    _sub = db.session.query(
        CampanaComunicacion.fecha_jornada,
        func.count(CampanaComunicacion.id).label('dia_total')
    ).filter(
        CampanaComunicacion.recibido_at >= mes_start,
    ).group_by(CampanaComunicacion.fecha_jornada).subquery()
    jornadas_completadas = db.session.query(
        func.count()
    ).select_from(_sub).filter(_sub.c.dia_total >= _EMAILS_POR_JORNADA).scalar() or 0
    jornadas_incompletas = jornadas_con_actividad - jornadas_completadas
    # Capacidad teórica del mes: jornadas_habiles_mes × emails_por_jornada
    emails_capacidad_mes = jornadas_habiles_mes * _EMAILS_POR_JORNADA
    # Alias de compatibilidad
    jornadas_ejecutadas  = jornadas_con_actividad
    jornadas_totales     = jornadas_habiles_mes
    mes_label = f"{_MESES_ES[now.month]} {now.year}"

    # RC-03: programados = planificación real del worker para lotes del mes.
    # Solo lotes mensuales (anio_mes IS NOT NULL) tienen planning declarado.
    # Lotes diarios (anio_mes=NULL) no tienen cuota mensual programada.
    # Si no hay planificación declarada → None para evitar porcentajes engañosos.
    anio_mes_actual = f"{now.year}-{now.month:02d}"
    _programados_worker = db.session.query(
        func.coalesce(func.sum(
            func.coalesce(CampanaLote.worker_total_elegibles, CampanaLote.worker_total_items)
        ), 0)
    ).filter(CampanaLote.anio_mes == anio_mes_actual).scalar() or 0

    # RC-03b: interesados = respuestas positivas acumuladas en contadores de lote
    interesados_total = db.session.query(
        func.coalesce(func.sum(CampanaLote.local_respuestas_pos), 0)
    ).filter(CampanaLote.anio_mes == anio_mes_actual).scalar() or 0

    # Exponer planificación solo si hay lotes mensuales con datos reales.
    # La capacidad mensual (emails_capacidad_mes) se mantiene separada.
    _tiene_plan = _programados_worker > 0
    programados_total = _programados_worker if _tiene_plan else None
    emails_pendientes = max(0, _programados_worker - emails_enviados) if _tiene_plan else None
    return jsonify({
        "ok":                          True,
        "mes_label":                   mes_label,
        # Jornadas — 5 métricas distintas, no intercambiables
        "jornadas_habiles_mes":           jornadas_habiles_mes,           # días hábiles en el mes (calendario)
        "jornadas_habiles_transcurridas": jornadas_habiles_transcurridas, # días hábiles pasados (calendario)
        "jornadas_con_actividad":         jornadas_con_actividad,         # días con al menos 1 envío real
        "jornadas_completadas":           jornadas_completadas,           # días que alcanzaron la cuota
        "jornadas_incompletas":           jornadas_incompletas,           # jornadas_con_actividad - completadas
        "jornadas_ejecutadas":            jornadas_ejecutadas,            # alias = jornadas_con_actividad
        "jornadas_totales":               jornadas_totales,               # alias = jornadas_habiles_mes
        # Capacidad mensual teórica (no confundir con emails_programados del worker)
        "emails_capacidad_mes":           emails_capacidad_mes,           # jornadas_habiles_mes × emails_por_jornada
        # Empresas / dominios
        "empresas_unicas":             empresas_unicas,
        # Desglose de identidad empresarial
        "empresas_identificadas_por_ruc": _rucs_identificados,
        "empresas_estimadas_por_dominio": _doms_corporativos,
        # destinatarios_dominio_publico = comunicaciones individuales (no dominios distintos)
        # 6 mensajes a gmail.com = 6 destinatarios sin identificar, no 1 dominio público
        "destinatarios_dominio_publico":  _destinatarios_dom_pub,
        "cobertura_ruc_pct":           cobertura_ruc_pct,
        "identidad_nota": (
            "empresas_unicas = RUC únicos + dominios corporativos únicos (sin RUC y sin doble-conteo). "
            "Dominios ya representados por RUC no se cuentan como empresa adicional. "
            "Dominios públicos (gmail/hotmail/etc.) no identifican empresa. "
            "destinatarios_dominio_publico = comunicaciones individuales, no dominios distintos."
        ),
        "dominios_unicos":             dominios_unicos,
        "concentracion_top3_pct":      conc_top3_pct,
        "frecuencia_promedio":         frecuencia,
        "empresas_objetivo":           _EMPRESAS_OBJETIVO,
        # Comunicaciones
        "emails_enviados":             emails_enviados,
        "emails_programados":          programados_total,
        "emails_pendientes":           emails_pendientes,
        "emails_aceptados":            emails_aceptados,
        "sin_evidencia_historica":     emails_enviados - emails_aceptados,
        "cobertura_documental_pct":    round(emails_aceptados * 100.0 / emails_enviados, 1) if emails_enviados else 0.0,
        "aceptacion_disponible":       aceptacion_disponible,
        "emails_rebotados":            emails_rebotados,
        "emails_respondidos":          emails_respondidos,
        "respondidos_disponible":      True,
        # Interesados = respuestas positivas acumuladas en lotes del mes
        "interesados":                 interesados_total,
        "interesados_disponible":      True,
        # Conversiones: requiere integración con CRM — no disponible en esta fase
        "conversiones":                0,
        "conversiones_disponible":     False,
    }), 200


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
    """
    Lista de lotes ordenados por reciente + estructura lote_a/lote_b.
    El Lotes view usa lote_a/lote_b; otros consumidores usan lotes[].
    """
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

    # Construir lote_a / lote_b para el Lotes view
    working_days = _get_working_days(date.today().year, date.today().month)
    jornadas_totales = len(working_days)
    today = date.today()

    def _lote_view(lote_obj: CampanaLote, letra: str) -> Optional[dict]:
        if not lote_obj:
            return None
        wds_letra = [(d, l) for d, l in working_days if l == letra]
        dias_ejecutados = sum(
            1 for d, _ in wds_letra
            if d < today
            and lote_obj.primera_comunicacion_at
            and d >= lote_obj.primera_comunicacion_at.date()
        )
        dias_totales = len(wds_letra)
        proximo = next(
            (d.strftime("%-d %b") for d, l in wds_letra if d >= today),
            "Completado",
        )
        # Estado del lote
        estado_map = {
            "en_progreso": "saludable",
            "completado":  "saludable",
            "pendiente":   "pendiente",
            "pausado":     "observacion",
            "error":       "riesgo_elevado",
            "cancelado":   "suspendida",
        }
        estado_ui = estado_map.get(lote_obj.estado or "", "pendiente")
        prospectos_activos = (
            lote_obj.worker_total_elegibles
            if lote_obj.worker_total_elegibles is not None
            else lote_obj.local_comunicaciones // max(lote_obj.local_jornadas or 1, 1)
        )
        return {
            "prospectos_activos":   prospectos_activos,
            "emails_enviados":      lote_obj.local_comunicaciones,
            "interesados":          lote_obj.local_respuestas_pos,
            "conversiones":         0,
            "bajas":                lote_obj.local_no_contactar,
            "rebotes_permanentes":  lote_obj.local_rebotes_hard,
            "dias_ejecutados":      dias_ejecutados,
            "dias_totales":         dias_totales,
            "estado":               estado_ui,
            "proximo_envio":        proximo,
        }

    # Encuentra lotes A y B del mes actual (solo mensuales cm_YYYYMM_a/b)
    lote_a_obj = next(
        (l for l in lotes if l.es_mensual and l.letra == "A"), None
    )
    lote_b_obj = next(
        (l for l in lotes if l.es_mensual and l.letra == "B"), None
    )

    # Lotes diarios: formato YYYY-MM-DD[-sufijo] (es_mensual=False)
    # Se muestran como tabla cuando no existen lotes mensuales.
    def _diario_view(lote_obj: CampanaLote) -> dict:
        """Vista resumida de un lote diario para tabla de jornadas."""
        lid = lote_obj.lote_id  # e.g. "2026-12-17-A"
        # Extraer fecha del lote_id (primeros 10 chars si empieza con YYYY-MM-DD)
        import re as _re
        _m = _re.match(r'^(\d{4}-\d{2}-\d{2})', lid)
        fecha_diario = _m.group(1) if _m else None
        # Letra efectiva: último segmento tras el último guión
        partes = lid.rsplit("-", 1)
        letra_diaria = partes[-1].upper() if len(partes) > 1 and len(partes[-1]) <= 2 else None

        estado_map = {
            "en_progreso": "saludable",
            "completado":  "saludable",
            "pendiente":   "pendiente",
            "pausado":     "observacion",
            "error":       "riesgo_elevado",
            "cancelado":   "suspendida",
        }
        return {
            "lote_id":           lote_obj.lote_id,
            "fecha":             fecha_diario,
            "letra_diaria":      letra_diaria,
            "estado":            lote_obj.estado,
            "estado_ui":         estado_map.get(lote_obj.estado or "", "pendiente"),
            "emails_enviados":   lote_obj.local_comunicaciones,
            "jornadas":          lote_obj.local_jornadas,
            "rebotes_hard":      lote_obj.local_rebotes_hard,
            "rebotes_soft":      lote_obj.local_rebotes_soft,
            "respuestas_positivas": lote_obj.local_respuestas_pos,
            "retiros":           lote_obj.local_retiros,
            "worker_total_elegibles": lote_obj.worker_total_elegibles,
            "tasa_rebote_pct":   lote_obj.tasa_rebote_pct(),
            "primera_comunicacion_at": (
                lote_obj.primera_comunicacion_at.isoformat()
                if lote_obj.primera_comunicacion_at else None
            ),
            "ultima_comunicacion_at": (
                lote_obj.ultima_comunicacion_at.isoformat()
                if lote_obj.ultima_comunicacion_at else None
            ),
        }

    lotes_diarios = [_diario_view(l) for l in lotes if not l.es_mensual]
    hay_mensuales = lote_a_obj is not None or lote_b_obj is not None

    return jsonify({
        "ok":             True,
        "lotes":          [l.to_dict() for l in lotes],
        "total":          len(lotes),
        "lote_a":         _lote_view(lote_a_obj, "A"),
        "lote_b":         _lote_view(lote_b_obj, "B"),
        "lotes_diarios":  lotes_diarios,
        "hay_mensuales":  hay_mensuales,
        "jornadas_totales": jornadas_totales,
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/calendario
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/calendario", methods=["GET"])
@login_required
def campana_calendario():
    """
    Calendario mensual con días hábiles, feriados peruanos y jornadas ejecutadas.
    Parámetro opcional ?anio=2026&mes=12 (default: mes actual).
    """
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    today = date.today()
    anio = int(request.args.get("anio", today.year))
    mes  = int(request.args.get("mes",  today.month))

    working_days = _get_working_days(anio, mes)
    jornadas_totales = len(working_days)

    # Comunicaciones del mes por fecha_jornada
    mes_start_str = f"{anio:04d}-{mes:02d}-01"
    if mes == 12:
        mes_end_str = f"{anio+1:04d}-01-01"
    else:
        mes_end_str = f"{anio:04d}-{mes+1:02d}-01"

    # Lotes diarios existentes en DB para el mes (para lote_en_db por día)
    _lotes_del_mes = db.session.query(CampanaLote.lote_id).filter(
        CampanaLote.lote_id >= mes_start_str,
        CampanaLote.lote_id < mes_end_str,
        CampanaLote.es_mensual == False,  # noqa: E712
    ).all()
    _fechas_con_lote = set()
    _letras_confirmadas: dict = {}   # date_str → letra real del lote en DB (p.ej. 'A')
    import re as _re_cal
    for (lid,) in _lotes_del_mes:
        _m = _re_cal.match(r'^(\d{4}-\d{2}-\d{2})', lid)
        if _m:
            _fechas_con_lote.add(_m.group(1))
        # Extraer letra del sufijo: '2026-12-18-A' → 'A'
        _m2 = _re_cal.match(r'^(\d{4}-\d{2}-\d{2})-([A-Za-z])$', lid)
        if _m2:
            _letras_confirmadas[_m2.group(1)] = _m2.group(2).upper()

    # Conteos reales por bloque para hoy (usando enviado_en Lima).
    # Solo se calculan para el día actual dentro del mes consultado.
    # Para días pasados no existe desglose por bloque sin consultas adicionales
    # por día × bloque — se muestra None (sin datos desagregados).
    _bloques_hoy_counts: dict = {}  # bloque_start_min → count | None
    _LIMA_OFF_CAL = timedelta(hours=5)   # Lima → UTC: Lima + 5h = UTC
    if anio == today.year and mes == today.month:
        for _bi, _bt in enumerate(_BLOQUES_HORARIOS):
            _bm = int(_bt.split(":")[0]) * 60 + int(_bt.split(":")[1])
            if _bi + 1 < len(_BLOQUES_HORARIOS):
                _next = _BLOQUES_HORARIOS[_bi + 1]
                _fm = int(_next.split(":")[0]) * 60 + int(_next.split(":")[1])
            else:
                _fm = _bm + 60
            _bl_utc_s = datetime(today.year, today.month, today.day, _bm // 60, _bm % 60) + _LIMA_OFF_CAL
            _bl_utc_e = datetime(today.year, today.month, today.day, _fm // 60, _fm % 60) + _LIMA_OFF_CAL
            try:
                _cnt = db.session.query(func.count(CampanaComunicacion.id)).filter(
                    CampanaComunicacion.fecha_jornada == today.isoformat(),
                    CampanaComunicacion.enviado_en >= _bl_utc_s,
                    CampanaComunicacion.enviado_en <  _bl_utc_e,
                ).scalar() or 0
                _bloques_hoy_counts[_bm] = _cnt
            except Exception:
                _bloques_hoy_counts[_bm] = None

    comms_por_dia = dict(
        db.session.query(
            CampanaComunicacion.fecha_jornada,
            func.count(CampanaComunicacion.id),
        )
        .filter(
            CampanaComunicacion.fecha_jornada >= mes_start_str,
            CampanaComunicacion.fecha_jornada < mes_end_str,
        )
        .group_by(CampanaComunicacion.fecha_jornada)
        .all()
    )

    # Día de semana del día 1 (0=Lun, 6=Dom)
    start_offset = date(anio, mes, 1).weekday()
    # Si es Domingo (6) → encabezado cambia; usamos L=0…V=4,S=5,D=6
    # start_offset ya está en 0=Lun listo para el grid

    # Jornada completada = alcanzó la cuota declarada (_EMAILS_POR_JORNADA).
    # Se incluye hoy (d <= today) si ya alcanzó la cuota — no excluir el día actual.
    # La condición d <= today evita que jornadas completadas hoy queden sin contar.
    jornadas_completadas = sum(
        1 for d, _ in working_days
        if d <= today and comms_por_dia.get(d.isoformat(), 0) >= _EMAILS_POR_JORNADA
    )

    _, days_in_month = calendar.monthrange(anio, mes)
    mes_nombre = _MESES_ES.get(mes, str(mes))

    dias = []
    for day_num in range(1, days_in_month + 1):
        d = date(anio, mes, day_num)
        holiday_name = _peru_holiday(d)
        is_weekend = d.weekday() >= 5
        is_today = (d == today)

        if is_weekend:
            dias.append({"d": day_num, "weekend": True, "mes": mes_nombre, "anio": anio})
            continue
        if holiday_name:
            dias.append({"d": day_num, "holiday": holiday_name, "mes": mes_nombre, "anio": anio})
            continue

        # Día hábil: letra real del lote (DB si existe, teórica si no hay confirmación).
        # Prioridad DB: si '2026-12-18-A' está registrado, usar 'A' aunque el calendario
        # alternante predijera 'B'.
        d_str = d.isoformat()
        if d_str in _letras_confirmadas:
            lote_letra = _letras_confirmadas[d_str]
        else:
            lote_letra = next((l for wd, l in working_days if wd == d), None)
        enviados = comms_por_dia.get(d.isoformat(), 0)

        # Determinar estado del día con semántica precisa:
        #   completada      → alcanzó la cuota (_EMAILS_POR_JORNADA)
        #   incompleta      → día pasado/cerrado con actividad pero bajo cuota
        #   sin_datos       → día pasado sin ningún envío registrado
        #   en_curso        → hoy, horario abierto, ya hay envíos
        #   actual          → hoy, horario abierto, sin envíos aún (o sin confirmar)
        #   cerrada_sin_info→ hoy, horario cerrado, sin envíos (no sabemos si hubo fallo)
        #   programada      → día futuro hábil
        _now_snap_dia = datetime.now(timezone.utc)
        _lima_min_dia = (_now_snap_dia.hour * 60 + _now_snap_dia.minute - 300) % 1440
        _ultimo_bloque_min = max(
            int(bt.split(":")[0]) * 60 + int(bt.split(":")[1])
            for bt in _BLOQUES_HORARIOS
        ) + 60  # +60 min de gracia tras el último bloque
        _horario_cerrado = _lima_min_dia >= _ultimo_bloque_min

        if d < today:
            if enviados >= _EMAILS_POR_JORNADA:
                estado_dia = "completada"
            elif enviados > 0:
                estado_dia = "incompleta"
            else:
                estado_dia = "sin_datos"
        elif d == today:
            if enviados >= _EMAILS_POR_JORNADA:
                estado_dia = "completada"
            elif _horario_cerrado and enviados > 0:
                estado_dia = "incompleta"
            elif _horario_cerrado:
                estado_dia = "cerrada_sin_info"
            elif enviados > 0:
                estado_dia = "en_curso"
            else:
                estado_dia = "actual"
        else:
            estado_dia = "programada"
        if _peru_holiday(d):
            estado_dia = "feriado"

        # Bloques: calcular completados en el día actual
        now_snap = datetime.now(timezone.utc)
        lima_min = (now_snap.hour * 60 + now_snap.minute - 300) % 1440
        bloques_completados_hoy = 0
        if d == today:
            for bt in _BLOQUES_HORARIOS:
                h, m = map(int, bt.split(":"))
                if h * 60 + m < lima_min:
                    bloques_completados_hoy += 1

        # Detalle de bloques (para modal on-click en el frontend)
        bloques_detalle = []
        for bl_idx, bloque_t in enumerate(_BLOQUES_HORARIOS):
            _bm_det = int(bloque_t.split(":")[0]) * 60 + int(bloque_t.split(":")[1])
            if d < today:
                bl_estado = "completo" if enviados > 0 else "sin_datos"
            elif d == today:
                bl_estado = "completo" if _bm_det < lima_min else "programado"
            else:
                bl_estado = "programado"
            # Enviados por bloque: solo disponible para hoy con datos reales (enviado_en).
            # Para días pasados no existe desglose por bloque sin consultas adicionales —
            # mostrar None en lugar de una distribución uniforme inventada (÷4=18 ≠ 75).
            if bl_estado == "completo" and d == today:
                bl_enviados = _bloques_hoy_counts.get(_bm_det)  # real o None si falla
            else:
                bl_enviados = None  # sin datos desagregados por bloque
            bloques_detalle.append({
                "horario": bloque_t,
                "estado":  bl_estado,
                "enviados": bl_enviados,
            })

        dias.append({
            "d":                  day_num,
            "weekend":            False,
            "holiday":            None,
            "hoy":                is_today,
            "lote":               lote_letra,
            "lote_en_db":         d.isoformat() in _fechas_con_lote,
            "estado":             estado_dia,
            "enviados":           enviados,
            "bloques_completados": bloques_completados_hoy if d == today else (len(_BLOQUES_HORARIOS) if (d < today and enviados > 0) else 0),
            "bloques_totales":    len(_BLOQUES_HORARIOS),
            "bloques":            bloques_detalle,
            "mes":                mes_nombre,
            "anio":               anio,
        })

    return jsonify({
        "ok":                   True,
        "mes":                  mes_nombre,
        "anio":                 anio,
        "start_offset":         start_offset,
        "jornadas_completadas": jornadas_completadas,
        "jornadas_totales":     jornadas_totales,
        "dias":                 dias,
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

    total_hoy = (
        db.session.query(func.count(CampanaComunicacion.id))
        .filter(CampanaComunicacion.fecha_jornada == hoy)
        .scalar()
    )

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
        "ok":                True,
        "fecha_jornada":     hoy,
        "comunicaciones_hoy": total_hoy,
        "por_bandeja":       {row.bandeja: row.n for row in por_bandeja},
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/bandejas
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/bandejas", methods=["GET"])
@login_required
def estado_bandejas():
    """Estado operativo de cada bandeja con métricas de cuota y rebotes."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    now = datetime.now(timezone.utc)
    hoy = date.today().isoformat()
    mes_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)

    bandejas_db = {b.nombre: b for b in CampanaBandeja.query.all()}
    result = []

    for nombre, email in _BANDEJAS_EMAIL.items():
        bj = bandejas_db.get(nombre)

        enviados_mes = db.session.query(func.count(CampanaComunicacion.id)).filter(
            CampanaComunicacion.bandeja == nombre,
            CampanaComunicacion.recibido_at >= mes_start,
        ).scalar() or 0

        enviados_hoy = db.session.query(func.count(CampanaComunicacion.id)).filter(
            CampanaComunicacion.bandeja == nombre,
            CampanaComunicacion.fecha_jornada == hoy,
        ).scalar() or 0

        rebotes_perm = db.session.query(func.count(CampanaRebote.id)).filter(
            CampanaRebote.bandeja == nombre,
            CampanaRebote.rebote_tipo == "hard",
            CampanaRebote.recibido_at >= mes_start,
        ).scalar() or 0

        cuota_diaria_pct  = round(enviados_hoy  * 100.0 / _CUOTA_DIARIA_BANDEJA,  1)
        cuota_mensual_pct = round(enviados_mes  * 100.0 / _CUOTA_MENSUAL_BANDEJA, 1)

        # Determinar estado y alerta
        worker_estado = (bj.worker_estado if bj else None) or "activo"
        alerta = None
        if worker_estado == "suspendida":
            alerta = bj.worker_motivo if bj else "Suspendida por worker"
        elif cuota_diaria_pct >= 100:
            alerta = f"Cuota diaria completada ({enviados_hoy}/{_CUOTA_DIARIA_BANDEJA})"
        elif cuota_mensual_pct >= 90:
            alerta = f"Cuota mensual al {cuota_mensual_pct:.0f}%"
        elif rebotes_perm >= 20:
            alerta = f"{rebotes_perm} rebotes permanentes"

        ultima = _relative_time(bj.actualizado_at if bj else None) or "—"

        result.append({
            "nombre":               nombre,
            "email":                email,
            "rol":                  "Bandeja de campaña",
            "estado":               worker_estado,
            "enviados_mes":         enviados_mes,
            "enviados_hoy":         enviados_hoy,
            "rebotes_perm":         rebotes_perm,
            "cuota_diaria_enviada": enviados_hoy,
            "cuota_diaria_max":     _CUOTA_DIARIA_BANDEJA,
            "cuota_diaria_pct":     cuota_diaria_pct,
            "cuota_mensual_enviada": enviados_mes,
            "cuota_mensual_max":    _CUOTA_MENSUAL_BANDEJA,
            "cuota_mensual_pct":    cuota_mensual_pct,
            # Legacy keys kept for JS compatibility
            "cuota_enviada":        enviados_hoy,
            "cuota_max":            _CUOTA_DIARIA_BANDEJA,
            "cuota_pct":            cuota_diaria_pct,
            "alerta":               alerta,
            "ultima_actualizacion": ultima,
        })

    return jsonify({"ok": True, "bandejas": result}), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/rebotes/resumen
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/rebotes/resumen", methods=["GET"])
@login_required
def rebotes_resumen():
    """Distribución de rebotes por dominio y tipo."""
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

    total_hard = sum(r.n for r in rows if r.rebote_tipo == "hard")
    total_soft = sum(r.n for r in rows if r.rebote_tipo == "soft")

    return jsonify({
        "ok":          True,
        "lote_id":     lote_id,
        "total_hard":  total_hard,
        "total_soft":  total_soft,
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
    """Respuestas recientes. Parámetros: ?clasificacion=respuesta_positiva&limit=50"""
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
        "ok":    True,
        "total": len(respuestas),
        "respuestas": [
            {
                "event_id":           r.event_id,
                "lote_id":            r.lote_id,
                "clasificacion":      r.clasificacion,
                "bandeja_receptora":  r.bandeja_receptora,
                "email_dominio":      r.email_dominio,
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
    Tasas de entrega y rebotes con estructura completa para el Salud view.
    Parámetro ?dias=30 (default 30, max 90).
    """
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    dias = min(int(request.args.get("dias", 30)), 90)
    desde = datetime.now(timezone.utc) - timedelta(days=dias)

    total_enviados = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.recibido_at >= desde
    ).scalar() or 0

    # Rebotes por tipo
    rebotes_q = (
        db.session.query(
            CampanaRebote.rebote_tipo,
            func.count(CampanaRebote.id).label("n"),
        )
        .filter(CampanaRebote.recibido_at >= desde)
        .group_by(CampanaRebote.rebote_tipo)
        .all()
    )
    rebotes_por_tipo = {r.rebote_tipo: r.n for r in rebotes_q}
    total_hard = rebotes_por_tipo.get("hard", 0)
    total_soft = rebotes_por_tipo.get("soft", 0)
    total_rep  = rebotes_por_tipo.get("reputacion", 0)
    total_rebotes = total_hard + total_soft + total_rep

    total_respuestas_pos = db.session.query(func.count(CampanaRespuesta.id)).filter(
        CampanaRespuesta.clasificacion == "respuesta_positiva",
        CampanaRespuesta.procesado_en_flask >= desde,
    ).scalar() or 0

    def _pct(n, total):
        return round(n * 100.0 / total, 2) if total else 0.0

    def _nivel(pct, warn=5.0, crit=10.0):
        if pct >= crit:
            return "riesgo_elevado"
        if pct >= warn:
            return "observacion"
        return "saludable"

    tasa_rebote    = _pct(total_rebotes, total_enviados)
    tasa_respuesta = _pct(total_respuestas_pos, total_enviados)

    # Estado global de entregabilidad
    if tasa_rebote >= 10.0:
        estado_global  = "suspendida"
        estado_label   = "Suspendida"
        estado_detalle = "Tasa de rebote crítica — revisar listas urgente"
    elif tasa_rebote >= 5.0:
        estado_global  = "riesgo_elevado"
        estado_label   = "Riesgo elevado"
        estado_detalle = f"Tasa de rebote en {tasa_rebote:.1f}% — acción recomendada"
    elif tasa_rebote >= 2.0:
        estado_global  = "observacion"
        estado_label   = "En observación"
        estado_detalle = f"Tasa de rebote en {tasa_rebote:.1f}% — monitorear"
    else:
        estado_global  = "saludable"
        estado_label   = "Saludable"
        estado_detalle = "Sin alertas activas de entregabilidad"

    # Bandejas con tasa de aceptación
    now = datetime.now(timezone.utc)
    mes_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    bandejas_entrega = []
    for nombre, email in _BANDEJAS_EMAIL.items():
        env_b = db.session.query(func.count(CampanaComunicacion.id)).filter(
            CampanaComunicacion.bandeja == nombre,
            CampanaComunicacion.recibido_at >= desde,
        ).scalar() or 0
        ace_b = db.session.query(func.count(CampanaComunicacion.id)).filter(
            CampanaComunicacion.bandeja == nombre,
            CampanaComunicacion.recibido_at >= desde,
            CampanaComunicacion.gmail_message_id.isnot(None),
        ).scalar() or 0
        tasa_ace = _pct(ace_b, env_b)
        bj = CampanaBandeja.query.filter_by(nombre=nombre).first()
        estado_bj = (bj.worker_estado if bj else None) or "activo"
        # Cobertura documental: fracción de comunicaciones con gmail_message_id.
        # Escenario mixto productivo (18/12): 21 con ID + 75 sin ID histórico = parcial.
        sin_evidencia_b  = env_b - ace_b
        cobertura_doc_b  = _pct(ace_b, env_b)
        gmail_id_disponible_b = ace_b > 0
        # alerta_bj de aceptación Gmail: no implementada.
        # gmail_message_id presente confirma procesamiento por la API de Gmail;
        # su ausencia no implica rechazo — puede ser que el Worker no haya almacenado el ID.
        # No existe fuente independiente (p.ej. webhook de feedback de Gmail) que permita
        # distinguir rechazos reales de datos históricos incompletos.
        # Las alertas operativas reales (rebotes hard/soft, reputación, supresiones)
        # provienen de campana_rebotes (eventos del Worker) y se exponen en tasa_rebote_*,
        # no en este campo. Mientras no exista esa fuente, alerta_bj se mantiene en None.
        alerta_bj = None
        bandejas_entrega.append({
            "email":                     email,
            "estado":                    estado_bj,
            # Desglose de cobertura documental
            "comunicaciones":            env_b,
            "aceptaciones_documentadas": ace_b,
            "sin_evidencia_historica":   sin_evidencia_b,
            "cobertura_documental_pct":  cobertura_doc_b,
            # Métricas derivadas
            "tasa_aceptacion_pct":       tasa_ace,
            "gmail_id_disponible":       gmail_id_disponible_b,
            "alerta":                    alerta_bj,
        })

    # Dominios con incidencias (rebotes por dominio)
    dom_inc_rows = (
        db.session.query(
            CampanaRebote.email_dominio,
            CampanaRebote.rebote_tipo,
            func.count(CampanaRebote.id).label("n"),
        )
        .filter(CampanaRebote.recibido_at >= desde)
        .group_by(CampanaRebote.email_dominio, CampanaRebote.rebote_tipo)
        .order_by(desc("n"))
        .limit(10)
        .all()
    )
    dominios_incidencia = [
        {
            "dominio": r.email_dominio or "(sin dominio)",
            "tipo":    r.rebote_tipo,
            "n":       r.n,
            "nivel":   "error" if r.rebote_tipo == "hard" else "warn",
        }
        for r in dom_inc_rows
    ]

    return jsonify({
        "ok":          True,
        "periodo_dias": dias,
        "total_enviados":      total_enviados,
        "total_rebotes_hard":  total_hard,
        "total_rebotes_soft":  total_soft,
        "total_respuestas_pos": total_respuestas_pos,
        "tasa_rebote_pct":     tasa_rebote,
        "tasa_respuesta_pct":  tasa_respuesta,
        "alerta_critica":      tasa_rebote >= 10.0,
        "alerta_alta":         5.0 <= tasa_rebote < 10.0,
        "estado_global":       estado_global,
        "estado_label":        estado_label,
        "estado_detalle":      estado_detalle,
        "ultima_actualizacion": _relative_time(datetime.now(timezone.utc)),
        # Estructura detallada para _renderEntregabilidad
        "rebotes_permanentes": {
            "categoria":   "Rebotes permanentes",
            "tasa_pct":    _pct(total_hard, total_enviados),
            "total":       total_hard,
            "nivel":       _nivel(_pct(total_hard, total_enviados), 2.0, 5.0),
            "descripcion": "Destinatarios que no existen o cuentas cerradas (550, 551, etc.).",
        },
        "rebotes_temporales": {
            "categoria":   "Rebotes temporales",
            "tasa_pct":    _pct(total_soft, total_enviados),
            "total":       total_soft,
            "nivel":       _nivel(_pct(total_soft, total_enviados), 5.0, 15.0),
            "descripcion": "Buzones llenos o servidores temporalmente no disponibles.",
        },
        "bloqueos_politica": {
            "categoria":   "Bloqueos por reputación",
            "tasa_pct":    _pct(total_rep, total_enviados),
            "total":       total_rep,
            "nivel":       _nivel(_pct(total_rep, total_enviados), 1.0, 3.0),
            "descripcion": "Rechazos por política del servidor destino o listas negras.",
        },
        "sin_clasificar": {
            "categoria":   "Sin clasificar",
            "tasa_pct":    0.0,
            "total":       0,
            "nivel":       "saludable",
            "descripcion": "Rebotes recibidos pero aún no clasificados por el worker.",
        },
        "supresiones": {"total": 0},
        "bandejas":           bandejas_entrega,
        "dominios_incidencia": dominios_incidencia,
        # Cobertura documental global (agregado de todas las bandejas)
        # Escenario mixto: total_enviados incluye comunicaciones con y sin gmail_message_id.
        # aceptaciones_documentadas ≠ total_enviados cuando hay periodos sin cobertura histórica.
        "aceptaciones_documentadas_total": sum(b["aceptaciones_documentadas"] for b in bandejas_entrega),
        "sin_evidencia_historica_total":   sum(b["sin_evidencia_historica"]   for b in bandejas_entrega),
        "cobertura_documental_global_pct": round(
            sum(b["aceptaciones_documentadas"] for b in bandejas_entrega) * 100.0 / total_enviados, 1
        ) if total_enviados else 0.0,
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/concentracion
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/concentracion", methods=["GET"])
@login_required
def campana_concentracion():
    """Diversificación de dominios por período (mes / semana)."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    now = datetime.now(timezone.utc)

    def _calc_period(desde: datetime) -> dict:
        total = db.session.query(func.count(CampanaComunicacion.id)).filter(
            CampanaComunicacion.recibido_at >= desde
        ).scalar() or 0

        # Empresas contactadas: mismo criterio que metricas — _empresas_periodo garantiza coherencia.
        # Evita doble-conteo RUC+dominio y usa _DOMINIOS_PUBLICOS_SET consistente.
        _emp_c = _empresas_periodo(desde)
        empresas = _emp_c["empresas_unicas"]

        # Total de destinatarios (comunicaciones individuales)
        destinatarios = db.session.query(
            func.count(func.distinct(CampanaComunicacion.worker_item_id))
        ).filter(CampanaComunicacion.recibido_at >= desde).scalar() or 0

        dominios = db.session.query(
            func.count(func.distinct(CampanaComunicacion.email_dominio))
        ).filter(CampanaComunicacion.recibido_at >= desde).scalar() or 0

        top_rows = (
            db.session.query(
                CampanaComunicacion.email_dominio,
                func.count(CampanaComunicacion.id).label("n"),
            )
            .filter(CampanaComunicacion.recibido_at >= desde)
            .group_by(CampanaComunicacion.email_dominio)
            .order_by(desc("n"))
            .limit(10)
            .all()
        )
        top3_sum = sum(r.n for r in top_rows[:3]) if top_rows else 0
        conc_top3 = round(top3_sum * 100.0 / total, 1) if total else 0.0

        def _dom_tipo(dom):
            return "Personal" if (dom or "").lower() in _DOMINIOS_PUBLICOS_SET else "Corporativo"

        if conc_top3 >= 30:
            estado = "riesgo_elevado"
        elif conc_top3 >= 15:
            estado = "observacion"
        elif total == 0:
            estado = "sin_datos"
        else:
            estado = "saludable"

        if total == 0:
            return {"concentracion_top3_pct": 0.0, "empresas_contactadas": 0,
                    "destinatarios": 0, "dominios_unicos": 0, "estado": "sin_datos",
                    "top_dominios": [], "nota": "Sin envíos en el período."}

        return {
            "concentracion_top3_pct":  conc_top3,
            "empresas_contactadas":    empresas,     # RUC + dominios corporativos únicos
            "destinatarios":           destinatarios, # worker_item_id únicos (contactos)
            "dominios_unicos":         dominios,
            "estado":                  estado,
            "top_dominios": [
                {
                    "dominio": r.email_dominio or "(sin dominio)",
                    "tipo":    _dom_tipo(r.email_dominio),
                    "n":       r.n,
                    "pct":     round(r.n * 100.0 / total, 1),
                }
                for r in top_rows
            ],
        }

    mes_start  = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    week_start = now - timedelta(days=7)

    return jsonify({
        "ok":               True,
        "mes":              _calc_period(mes_start),
        "semana":           _calc_period(week_start),
        "umbral_alerta_pct": 15,
        "umbral_riesgo_pct": 30,
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/config
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/config", methods=["GET"])
@login_required
def campana_config():
    """Configuración estática de bloques de envío y parámetros de campaña."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    today = date.today()
    working_days = _get_working_days(today.year, today.month)
    jornadas_mes = len(working_days)
    emails_por_jornada = _EMAILS_POR_JORNADA       # 75 — total diario authoritative
    total_bloques = len(_BLOQUES_HORARIOS)          # 4
    emails_por_bloque_nominal = emails_por_jornada // total_bloques  # 18 (∑=72, no 75)
    emails_por_bloque = emails_por_bloque_nominal   # alias de compatibilidad

    # Estado del motor: inferido de actividad real en DB (últimos 30 días).
    # Flask y Worker son servicios Render independientes con entornos separados —
    # NO usar env vars de Flask para inferir configuración del Worker.
    # Si no hay evidencia en DB, se expone None → "Sin confirmación del worker".
    _fecha_30d_ago = datetime.now(timezone.utc) - timedelta(days=30)
    _total_lotes_db = db.session.query(func.count(CampanaLote.id)).scalar() or 0
    if _total_lotes_db == 0:
        # DB vacía → no hay evidencia; ambos motores desconocidos
        _motor_diario_activo   = None
        _motor_mensual_activo  = None
    else:
        # Buscar actividad en los últimos 30d por ultima_comunicacion_at O creado_en_flask_at
        # (lotes sin comunicaciones tienen ultima_comunicacion_at=None)
        _lotes_diarios_30d = db.session.query(func.count(CampanaLote.id)).filter(
            CampanaLote.es_mensual == False,  # noqa: E712
            (
                (CampanaLote.ultima_comunicacion_at >= _fecha_30d_ago) |
                (CampanaLote.creado_en_flask_at >= _fecha_30d_ago)
            ),
        ).scalar() or 0
        _lotes_mensuales_30d = db.session.query(func.count(CampanaLote.id)).filter(
            CampanaLote.es_mensual == True,  # noqa: E712
            (
                (CampanaLote.ultima_comunicacion_at >= _fecha_30d_ago) |
                (CampanaLote.creado_en_flask_at >= _fecha_30d_ago)
            ),
        ).scalar() or 0
        _motor_diario_activo  = _lotes_diarios_30d > 0
        _motor_mensual_activo = _lotes_mensuales_30d > 0
    # seleccion_empresarial no es verificable desde Flask sin API del worker
    _seleccion_empresarial = None  # sin_confirmacion_worker

    # Estado de cada bloque según hora Lima
    now = datetime.now(timezone.utc)
    lima_min = (now.hour * 60 + now.minute - 300) % 1440
    hoy_str = today.isoformat()

    def _bloque_min(t: str) -> int:
        h, m = map(int, t.split(":"))
        return h * 60 + m

    bloques = []
    for i, t in enumerate(_BLOQUES_HORARIOS):
        bm = _bloque_min(t)
        if i + 1 < len(_BLOQUES_HORARIOS):
            fin_min = _bloque_min(_BLOQUES_HORARIOS[i + 1])
        else:
            fin_min = bm + 60
        fin_str = f"{fin_min // 60:02d}:{fin_min % 60:02d}"
        if bm < lima_min:
            estado = "completado"
        elif bm <= lima_min + 15:
            estado = "en_progreso"
        else:
            estado = "programado"

        # Enviados reales en este bloque (si enviado_en disponible y bloque ya pasó)
        enviados_bloque = None
        if estado == "completado":
            _LIMA_OFF = timedelta(hours=5)  # Lima → UTC: Lima+5h = UTC
            _bl_lima_start = datetime(today.year, today.month, today.day, bm // 60, bm % 60)
            _bl_lima_end   = datetime(today.year, today.month, today.day, fin_min // 60, fin_min % 60)
            _bl_utc_start  = _bl_lima_start + _LIMA_OFF
            _bl_utc_end    = _bl_lima_end   + _LIMA_OFF
            try:
                enviados_bloque = db.session.query(
                    func.count(CampanaComunicacion.id)
                ).filter(
                    CampanaComunicacion.fecha_jornada == hoy_str,
                    CampanaComunicacion.enviado_en >= _bl_utc_start,
                    CampanaComunicacion.enviado_en <  _bl_utc_end,
                ).scalar() or 0
            except Exception:
                enviados_bloque = None

        bloques.append({
            "inicio":                t,
            "fin":                   fin_str,
            "bandejas":              list(_BANDEJAS_EMAIL.keys()),
            "emails_por_bloque":     emails_por_bloque_nominal,  # nominal (∑≠total)
            "enviados_reales":       enviados_bloque,            # None si no disponible
            "estado":                estado,
        })

    # Feriados del mes en curso
    feriados_mes = [
        d.isoformat()
        for d in [date(today.year, today.month, n) for n in range(1, 32)
                  if n <= __import__('calendar').monthrange(today.year, today.month)[1]]
        if _peru_holiday(d)
    ]

    return jsonify({
        "ok":                        True,
        "bloques":                   bloques,
        # TC — umbrales verificados contra SHA be24ed7f (runtime_config.py)
        # TC_FRESHNESS_HOURS=0.75 → 45 min (is_tc_fresh); _get_tc_validado max_age_min=5 (por envío)
        "tc_fuente":                 "ExchangeRate (precio comercial QoriCash)",
        "tc_vigencia_min":           _TC_FRESHNESS_MIN,            # 45 min
        "tc_umbral_advertencia_min": _TC_FRESHNESS_MIN,            # 45 min — igual que bloqueo
        "tc_umbral_bloqueo_min":     _TC_FRESHNESS_MIN,            # 45 min (is_tc_fresh)
        "tc_umbral_por_envio_min":   5,                            # _get_tc_validado max_age_min=5
        "tc_nota": (
            f"Worker bloquea outreach si TC > {_TC_FRESHNESS_MIN} min (is_tc_fresh — TC_FRESHNESS_HOURS=0.75). "
            "Adicionalmente, _get_tc_validado re-sincroniza si age > 5 min antes de cada envío individual. "
            "Fuente Flask: ExchangeRate (precio comercial, actualizado por traders). "
            "Fuente Worker: runtime_config en SQLite (syncronizado desde app.qoricash.pe a las 08:50 Lima). "
            "Una discrepancia entre ambas fuentes es normal si el trader actualizó el TC después del sync matutino."
        ),
        # Capacidad
        "total_bloques":             total_bloques,
        "emails_por_jornada":        emails_por_jornada,         # 75 — total authoritative
        "emails_por_jornada_total":  emails_por_jornada,         # alias explícito
        "emails_por_bloque":         emails_por_bloque_nominal,  # 18 (nominal, ∑=72)
        "cuota_nota": (
            f"{_CUOTA_DIARIA_BANDEJA} por bandeja × {len(_BANDEJAS_EMAIL)} bandejas = "
            f"{emails_por_jornada} emails/jornada. "
            f"Los {total_bloques} bloques tienen capacidad nominal de {emails_por_bloque_nominal}/bloque "
            f"(suma={emails_por_bloque_nominal * total_bloques}, diferencia={emails_por_jornada - emails_por_bloque_nominal * total_bloques} se distribuyen en primeros bloques)."
        ),
        "jornadas_mes":              jornadas_mes,
        # Motor activo
        "motor_diario_activo":       _motor_diario_activo,
        "motor_mensual_activo":      _motor_mensual_activo,
        "seleccion_empresarial":     _seleccion_empresarial,
        # Campaña
        "empresas_por_campana":      _EMPRESAS_OBJETIVO,
        "registros_elegibles_nota":  f"{_EMPRESAS_OBJETIVO} registros elegibles en el roster diario (no necesariamente empresas únicas)",
        "lotes_por_mes":             2 if _motor_mensual_activo else 0,
        "alternancia":               "A/B — semanas alternas (motor mensual)" if _motor_mensual_activo else "N/A — motor mensual inactivo",
        "cuota_diaria_global":       _CUOTA_DIARIA_BANDEJA * len(_BANDEJAS_EMAIL),
        "cuota_por_bandeja":         _CUOTA_DIARIA_BANDEJA,
        "cuota_mensual_bandeja":     _CUOTA_MENSUAL_BANDEJA,
        "bandejas_activas":          list(_BANDEJAS_EMAIL.keys()),
        "timezone":                  "America/Lima (UTC-5)",
        "feriados_excluidos":        True,
        "feriados_mes":              feriados_mes,
        "modo_operacion":            "solo_lectura" if not current_app.config.get("CC_WRITE_ENABLED", False) else "escritura",
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/salud
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/salud", methods=["GET"])
@login_required
def campana_salud():
    """Estado de salud de los servicios del sistema de campañas."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    now = datetime.now(timezone.utc)
    meta = get_sync_meta(None)

    # Servicio 1: Base de datos
    try:
        total_comm = db.session.query(func.count(CampanaComunicacion.id)).scalar() or 0
        db_estado = "activo"
        db_metrica = f"{total_comm:,} comunicaciones"
    except Exception as ex:
        db.session.rollback()
        db_estado = "error"
        db_metrica = str(ex)[:80]

    # Servicio 2: Sincronización (worker → dashboard)
    # La antigüedad del último evento NO es suficiente para declarar al worker caído:
    #   - Puede estar fuera del horario comercial (09:30-17:00 Lima lun-vie)
    #   - Puede ser un dashboard nuevo sin historial
    # Diferenciamos: última sincronización (meta) vs. último evento comercial (comunicación real).
    sync_estado = "sin_datos"
    sync_metrica = "Sin señal registrada aún"
    sync_ultima = None
    if meta.ultimo_evento_at:
        age = meta.antiguedad_minutos()
        sync_ultima = meta.ultimo_evento_at
        n_ev = meta.eventos_procesados or 0
        if age is None:
            sync_estado = "activo"
            sync_metrica = f"{n_ev:,} eventos sincronizados" if n_ev else "Conectado"
        elif age > 1440:
            # > 24 h sin señal: posiblemente detenido; informar sin declarar caído
            sync_estado = "observacion"
            sync_metrica = f"Última señal hace {age // 60}h {age % 60}min"
        elif age > 120:
            # > 2h: fuera del rango normal pero no necesariamente fallo
            sync_estado = "observacion"
            sync_metrica = f"Última sincronización hace {age} min"
        elif age > 45:
            sync_estado = "activo"
            sync_metrica = f"Última sincronización hace {age} min"
        else:
            sync_estado = "activo"
            sync_metrica = f"{n_ev:,} eventos sincronizados" if n_ev else "Conectado"
    # Solo generar alerta si hay evidencia positiva de fallo (> 24h con historial reciente)
    _sync_sin_signal_larga = (
        sync_ultima is not None and
        meta.antiguedad_minutos() is not None and
        meta.antiguedad_minutos() > 1440
    )
    sync_alerta = "Revisar worker — sin señal por más de 24h" if _sync_sin_signal_larga else None

    # Servicio 3: Tipo de cambio
    tc = _get_tc()
    if tc["vigente"]:
        tc_estado  = "activo"
        tc_metrica = f"C {tc.get('compra_label', '—')} / V {tc.get('venta_label', '—')}"
        tc_alerta  = None
    elif tc["compra"]:
        # TC existe pero desactualizado — advertencia, no bloqueo (aún)
        tc_estado  = "observacion"
        tc_metrica = f"C {tc.get('compra_label', '—')} — desactualizado"
        tc_alerta  = f"Cotización desactualizada ({tc.get('ultima','—')})"
    else:
        tc_estado  = "alerta"
        tc_metrica = "Sin cotización disponible"
        tc_alerta  = "No hay cotización activa"

    # Rebotes y retiros para métrica de supresiones
    mes_start_salud = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    rebotes_perm_total = db.session.query(func.count(CampanaRebote.id)).filter(
        CampanaRebote.rebote_tipo == "hard"
    ).scalar() or 0
    retiros_total = db.session.query(func.count(CampanaRetiro.id)).scalar() or 0

    servicios = [
        {
            "nombre":  "Base de datos",
            "estado":  db_estado,
            "icono":   "bi-database",
            "metrica": db_metrica,
            "ultima":  _relative_time(now),
            "alerta":  None,
        },
        {
            "nombre":  "Sincronización",
            "estado":  sync_estado,
            "icono":   "bi-cpu",
            "metrica": sync_metrica,
            "ultima":  _relative_time(sync_ultima) or "—",
            "alerta":  sync_alerta,
        },
        {
            "nombre":  "Tipo de cambio",
            "estado":  tc_estado,
            "icono":   "bi-currency-exchange",
            "metrica": tc_metrica,
            "ultima":  tc.get("ultima") or "—",
            "alerta":  tc_alerta,
        },
    ]

    # Log de eventos recientes (últimas órdenes de control)
    try:
        ordenes_recientes = (
            CampanaControl.query
            .order_by(desc(CampanaControl.solicitado_at))
            .limit(10)
            .all()
        )
    except Exception:
        db.session.rollback()
        ordenes_recientes = []
    _LIMA_SALUD = timezone(timedelta(hours=-5))
    log_entries = []
    for o in ordenes_recientes:
        _hora_lima = (
            o.solicitado_at.astimezone(_LIMA_SALUD).strftime("%H:%M")
            if o.solicitado_at else "—"
        )
        log_entries.append({
            "hora":    _hora_lima,
            "nivel":   "ok" if o.estado == "confirmada" else "warn",
            "evento":  f"Orden {o.tipo}",
            "detalle": f"Estado: {o.estado}",
        })
    if meta.ultimo_evento_at:
        _ultimo_lima_log = meta.ultimo_evento_at.astimezone(_LIMA_SALUD)
        log_entries.insert(0, {
            "hora":    _ultimo_lima_log.strftime("%H:%M"),
            "nivel":   "ok",
            "evento":  "Último evento sync",
            "detalle": f"{meta.eventos_procesados} procesados, {meta.eventos_duplicados} dup.",
        })

    # Horario comercial (09:30-17:30 Lima lun-vie)
    _now_lima_salud = now.astimezone(_LIMA_SALUD)
    _lima_min_salud = _now_lima_salud.hour * 60 + _now_lima_salud.minute
    _es_habil_salud = _now_lima_salud.weekday() < 5 and not _peru_holiday(date.today())
    horario_comercial = (
        _es_habil_salud and 9 * 60 + 30 <= _lima_min_salud <= 17 * 60 + 30
    )

    # Alertas consolidadas: sólo lo que es realmente una anomalía
    alertas_salud = [s["alerta"] for s in servicios if s.get("alerta")]

    return jsonify({
        "ok":                 True,
        "servicios":          servicios,
        "alertas_activas":    len(alertas_salud),
        "rebotes_permanentes": rebotes_perm_total,
        "supresiones":         retiros_total,
        "log":                log_entries[:20],
        "horario_comercial":  horario_comercial,
        "horario_nota":       "09:30–17:30 Lima lun-vie (días hábiles). Ausencia de envíos fuera de horario no indica fallo.",
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/alertas
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/alertas", methods=["GET"])
@login_required
def campana_alertas():
    """Alertas activas derivadas del estado actual del sistema."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    alertas = []
    now = datetime.now(timezone.utc)
    _LIMA_TZ = timezone(timedelta(hours=-5))
    now_lima = now.astimezone(_LIMA_TZ)
    mes_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)

    # Alerta: tasa de rebote elevada
    total_env = db.session.query(func.count(CampanaComunicacion.id)).filter(
        CampanaComunicacion.recibido_at >= mes_start
    ).scalar() or 0
    total_hard = db.session.query(func.count(CampanaRebote.id)).filter(
        CampanaRebote.rebote_tipo == "hard",
        CampanaRebote.recibido_at >= mes_start,
    ).scalar() or 0
    if total_env and total_hard / total_env >= 0.05:
        alertas.append({
            "titulo":  "Tasa de rebote elevada",
            "motivo":  f"Rebotes hard: {total_hard}/{total_env} ({total_hard*100//total_env}%)",
            "detalle": "Supera el umbral del 5%.",
            "impacto": "Riesgo de penalización de dominio Gmail.",
            "accion":  "Limpiar lista de destinatarios y verificar dominios con alta incidencia.",
            "icono":   "bi-exclamation-triangle-fill",
            "nivel":   "error" if total_hard / total_env >= 0.10 else "warn",
            "hora":    now_lima.strftime("%H:%M"),
        })

    # Alerta: worker sin señal (> 24h con historial reciente)
    # Umbral elevado: 2h es normal fuera de horario comercial.
    # Solo alertar si hay más de 24h sin señal con historial previo.
    meta = get_sync_meta(None)
    if meta.ultimo_evento_at:
        age = meta.antiguedad_minutos()
        if age is not None and age > 1440:
            alertas.append({
                "titulo":  "Worker sin señal",
                "motivo":  f"Último evento hace {age // 60}h {age % 60}min",
                "detalle": "No se reciben eventos del worker en más de 24h.",
                "impacto": "Dashboard desactualizado. Puede indicar worker detenido.",
                "accion":  "Verificar estado del worker en Render.",
                "icono":   "bi-cpu",
                "nivel":   "warn",
                "hora":    now_lima.strftime("%H:%M"),
            })

    # Alerta: TC desactualizado
    tc = _get_tc()
    if not tc["vigente"] and tc["compra"]:
        alertas.append({
            "titulo":  "Tipo de cambio desactualizado",
            "motivo":  f"Última actualización: {tc['ultima']}",
            "detalle": "El TC mostrado en campañas puede no reflejar precio actual.",
            "impacto": "Comunicaciones pueden enviarse con precio incorrecto.",
            "accion":  "Actualizar TC en el panel principal de QoriCash.",
            "icono":   "bi-currency-exchange",
            "nivel":   "warn",
            "hora":    now_lima.strftime("%H:%M"),
        })

    # Alerta: pausa activa
    if meta.worker_pause_mode:
        alertas.append({
            "titulo":  "Campaña en pausa",
            "motivo":  "worker_pause_mode=True en sync meta",
            "detalle": "El worker confirmó que está pausado.",
            "impacto": "No se envían comunicaciones hasta reanudar.",
            "accion":  "Reanudar desde el botón de control.",
            "icono":   "bi-pause-circle-fill",
            "nivel":   "warn",
            "hora":    now_lima.strftime("%H:%M"),
        })

    return jsonify({"ok": True, "alertas": alertas}), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/prospectos  — lista paginada
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/prospectos", methods=["GET"])
@login_required
def prospectos_lista():
    """Lista paginada de prospectos contactados (agrupada por worker_item_id)."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    page     = max(1, int(request.args.get("page", 1)))
    per_page = min(int(request.args.get("per_page", 20)), 100)
    lote_f   = request.args.get("lote", "")
    q_f      = request.args.get("q", "")

    # Subquery: último registro por item_id
    sq = (
        db.session.query(
            CampanaComunicacion.worker_item_id,
            func.count(CampanaComunicacion.id).label("n_envios"),
            func.max(CampanaComunicacion.fecha_jornada).label("ultimo_contacto"),
            func.max(CampanaComunicacion.email_dominio).label("email_dominio"),
            func.max(CampanaComunicacion.razon_social).label("razon_social"),
            func.max(CampanaComunicacion.ruc).label("ruc"),
            func.max(CampanaComunicacion.bandeja).label("bandeja"),
            func.max(CampanaComunicacion.sector).label("sector"),
            func.max(CampanaComunicacion.lote_id).label("lote_id"),
            func.max(CampanaComunicacion.nombre_contacto).label("nombre_contacto"),
        )
        .group_by(CampanaComunicacion.worker_item_id)
    )
    if lote_f:
        sq = sq.filter(CampanaComunicacion.lote_id.ilike(f"%{lote_f}%"))
    if q_f:
        sq = sq.filter(
            (CampanaComunicacion.razon_social.ilike(f"%{q_f}%")) |
            (CampanaComunicacion.email_dominio.ilike(f"%{q_f}%"))
        )

    all_rows = sq.order_by(desc("ultimo_contacto")).all()
    total = len(all_rows)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    offset = (page - 1) * per_page
    rows = all_rows[offset: offset + per_page]

    # Ids de items con rebotes hard y respuestas
    item_ids = [r.worker_item_id for r in rows]
    rebotes_hard = set()
    respuestas_map: dict = {}
    if item_ids:
        rh_rows = (
            db.session.query(CampanaRebote.worker_item_id)
            .filter(
                CampanaRebote.worker_item_id.in_(item_ids),
                CampanaRebote.rebote_tipo == "hard",
            )
            .distinct()
            .all()
        )
        rebotes_hard = {r.worker_item_id for r in rh_rows}
        rsp_rows = (
            db.session.query(
                CampanaRespuesta.worker_item_id,
                CampanaRespuesta.clasificacion,
            )
            .filter(CampanaRespuesta.worker_item_id.in_(item_ids))
            .all()
        )
        for rsp in rsp_rows:
            respuestas_map[rsp.worker_item_id] = rsp.clasificacion

    items = []
    for r in rows:
        letra = (r.lote_id or "")[-1:].upper() if r.lote_id else "—"
        if r.worker_item_id in rebotes_hard:
            estado = "rebotado"
            estado_comercial = "correo_rebotado"
        elif respuestas_map.get(r.worker_item_id) == "respuesta_positiva":
            estado = "interesado"
            estado_comercial = "interesado"
        elif respuestas_map.get(r.worker_item_id) == "no_contactar":
            estado = "baja"
            estado_comercial = "no_contactar"
        else:
            estado = "activo"
            estado_comercial = "activo"
        # Determinar fuente de identidad para el display
        if r.razon_social:
            empresa_display = r.razon_social
            empresa_fuente = "razon_social"
        elif r.email_dominio:
            empresa_display = r.email_dominio
            empresa_fuente = "dominio"
        else:
            empresa_display = f"Contacto {r.worker_item_id}"
            empresa_fuente = "id"
        puede_ver_datos = current_user.role in _ROLES_CONTROL
        items.append({
            "id":              r.worker_item_id,
            "empresa":         empresa_display,
            "empresa_fuente":  empresa_fuente,
            "email_dominio":   r.email_dominio or "—",
            "contacto":        r.nombre_contacto if puede_ver_datos and r.nombre_contacto else "—",
            "rubro":           r.sector or "—",
            "bandeja":         r.bandeja or "—",
            "lote":            letra,
            "n_envios":        r.n_envios,
            "ultimo_contacto": r.ultimo_contacto or "—",
            "estado":          estado,
            "estado_comercial": estado_comercial,
        })

    return jsonify({
        "ok":          True,
        "items":       items,
        "total":       total,
        "page":        page,
        "total_pages": total_pages,
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/prospectos/<int:item_id>  — detalle
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/prospectos/<int:item_id>", methods=["GET"])
@login_required
def prospecto_detalle(item_id: int):
    """Detalle de un prospecto con historial de comunicaciones y rebotes."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return err

    comms = (
        CampanaComunicacion.query
        .filter_by(worker_item_id=item_id)
        .order_by(desc(CampanaComunicacion.fecha_jornada))
        .all()
    )
    if not comms:
        return jsonify({"ok": False, "error": f"Item {item_id} no encontrado"}), 404

    latest = comms[0]
    letra = (latest.lote_id or "")[-1:].upper() if latest.lote_id else "—"

    rebotes = (
        CampanaRebote.query
        .filter_by(worker_item_id=item_id)
        .order_by(desc(CampanaRebote.recibido_at))
        .all()
    )
    respuestas = (
        CampanaRespuesta.query
        .filter_by(worker_item_id=item_id)
        .order_by(desc(CampanaRespuesta.procesado_en_flask))
        .all()
    )

    # Construir historial unificado
    historial = []
    for c in comms:
        historial.append({
            "fecha":   c.fecha_jornada or "—",
            "evento":  "Comunicación enviada",
            "detalle": f"Bandeja: {c.bandeja} · Lote: {c.lote_id}",
        })
    for rb in rebotes:
        historial.append({
            "fecha":   rb.recibido_at.strftime("%Y-%m-%d") if rb.recibido_at else "—",
            "evento":  f"Rebote {rb.rebote_tipo}",
            "detalle": (rb.rebote_motivo or "")[:100],
        })
    for rsp in respuestas:
        historial.append({
            "fecha":   rsp.procesado_en_flask.strftime("%Y-%m-%d") if rsp.procesado_en_flask else "—",
            "evento":  f"Respuesta: {rsp.clasificacion}",
            "detalle": rsp.correlacion_metodo or "",
        })
    historial.sort(key=lambda x: x["fecha"], reverse=True)

    has_hard = any(r.rebote_tipo == "hard" for r in rebotes)
    respuesta_cls = respuestas[0].clasificacion if respuestas else None
    if has_hard:
        estado = "rebotado"
        estado_comercial = "correo_rebotado"
    elif respuesta_cls == "respuesta_positiva":
        estado = "interesado"
        estado_comercial = "interesado"
    elif respuesta_cls == "no_contactar":
        estado = "baja"
        estado_comercial = "no_contactar"
    else:
        estado = "activo"
        estado_comercial = "activo"

    puede_ver_datos = current_user.role in _ROLES_CONTROL
    return jsonify({
        "ok":             True,
        "id":             item_id,
        "empresa":        latest.razon_social or latest.email_dominio or f"Empresa {item_id}",
        "email_dominio":  latest.email_dominio or "—",
        "ruc":            latest.ruc,
        "contacto":       latest.nombre_contacto if puede_ver_datos and latest.nombre_contacto else "—",
        "cargo":          latest.cargo or "—",
        "email_dest":     latest.email_dest if puede_ver_datos and latest.email_dest else None,
        "telefono":       latest.telefono if puede_ver_datos and latest.telefono else None,
        "telefono_alt":   latest.telefono_alt if puede_ver_datos and latest.telefono_alt else None,
        "provincia":      latest.provincia or "—",
        "rubro":          latest.sector or "—",
        "lote":           letra,
        "bandeja":        latest.bandeja or "—",
        "n_envios":       len(comms),
        "estado":         estado,
        "estado_comercial": estado_comercial,
        "respuesta":      respuesta_cls,
        "historial":      historial[:30],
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
        "ok":                 True,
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
    Body: {"tipo": "pausa|reanudacion|ajuste_config", "notas": "...", "parametros": {...}}
    """
    err = _require_write_enabled()
    if err:
        return err
    err = _require_roles(_ROLES_CONTROL)
    if err:
        return err

    data = request.get_json(silent=True) or {}
    tipo = str(data.get("tipo", "")).strip().lower()
    if tipo not in {"pausa", "reanudacion", "ajuste_config"}:
        return jsonify({"ok": False, "error": f"tipo inválido: {tipo!r}"}), 422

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
        "[campanas_control] Orden %s registrada por user_id=%s",
        tipo, current_user.id,
    )

    return jsonify({
        "ok":    True,
        "id":    orden.id,
        "tipo":  orden.tipo,
        "estado": orden.estado,
        "msg": (
            "Orden registrada. El worker la aplicará en su próximo ciclo "
            "y confirmará via /api/sync/campana/control/<id>/ejecutado."
        ),
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/campanas/pausa  y  POST /api/campanas/reanudar  — atajos
# ─────────────────────────────────────────────────────────────────────────────

@campanas_api_bp.route("/pausa", methods=["POST"])
@login_required
def campana_pausa():
    """Atajo: registra orden de pausa. Usado por el botón Pausar del dashboard."""
    err = _require_write_enabled()
    if err:
        return err
    err = _require_roles(_ROLES_CONTROL)
    if err:
        return err

    orden = CampanaControl(
        tipo="pausa",
        estado="pendiente",
        solicitado_por_id=current_user.id,
        notas="Pausa solicitada desde dashboard",
    )
    db.session.add(orden)
    db.session.commit()
    log.info("[campanas_control] Pausa registrada por user_id=%s", current_user.id)
    return jsonify({"ok": True, "id": orden.id, "tipo": "pausa", "estado": "pendiente"}), 200


@campanas_api_bp.route("/reanudar", methods=["POST"])
@login_required
def campana_reanudar():
    """Atajo: registra orden de reanudación. Usado por el botón Reanudar del dashboard."""
    err = _require_write_enabled()
    if err:
        return err
    err = _require_roles(_ROLES_CONTROL)
    if err:
        return err

    orden = CampanaControl(
        tipo="reanudacion",
        estado="pendiente",
        solicitado_por_id=current_user.id,
        notas="Reanudación solicitada desde dashboard",
    )
    db.session.add(orden)
    db.session.commit()
    log.info("[campanas_control] Reanudación registrada por user_id=%s", current_user.id)
    return jsonify({"ok": True, "id": orden.id, "tipo": "reanudacion", "estado": "pendiente"}), 200


# ─────────────────────────────────────────────────────────────────────────────
# Página HTML — /campanas/email
# ─────────────────────────────────────────────────────────────────────────────

from flask import render_template, redirect, url_for
import os as _os

campanas_page_bp = Blueprint(
    "campanas_page",
    __name__,
    url_prefix="/campanas",
)


@campanas_page_bp.route("/email")
@login_required
def centro_campanas():
    """Vista principal del Centro de Campañas Email."""
    err = _require_roles(_ROLES_LECTURA)
    if err:
        return redirect(url_for("auth.login"))
    cc_mode = _os.environ.get("CC_MODE", "integration")
    return render_template("campanas_email/index.html", cc_mode=cc_mode)
