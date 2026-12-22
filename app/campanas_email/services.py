"""
Lógica de negocio — Centro de Campañas Email.

Responsabilidades:
  - Validar y persistir eventos del worker (ingest_evento, process_batch).
  - Mantener CampanaLote actualizado (get_or_create_lote, _update_lote_metrics).
  - Actualizar CampanaBandeja con métricas de jornada.
  - Registrar metadatos de sync (get_sync_meta, _touch_sync_meta).

Garantías:
  - Idempotencia: event_id UNIQUE. Duplicados → retorno 409, sin escritura.
  - Tolerancia parcial en batch: un evento inválido no cancela los demás.
  - Sin lectura de email completo: solo email_dominio.
"""
import json
import logging
from typing import Optional, Tuple
import re
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.campanas_email.models import (
    CampanaEvento,
    CampanaLote,
    CampanaComunicacion,
    CampanaRebote,
    CampanaRespuesta,
    CampanaRetiro,
    CampanaBandeja,
    CampanaSyncMeta,
)
from app.campanas_email.schemas import (
    validate_comunicacion,
    validate_rebote,
    validate_respuesta,
    validate_retiro,
    validate_estado_lote,
    VALID_EVENT_TYPES,
)

log = logging.getLogger(__name__)

# Patrón lote mensual: cm_YYYYMM_a o cm_YYYYMM_b
_LOTE_MENSUAL_RE = re.compile(
    r"^cm_(\d{4})(\d{2})_([ab])$", re.IGNORECASE
)


# ─────────────────────────────────────────────────────────────────────────────
# Lote helpers
# ─────────────────────────────────────────────────────────────────────────────

def _parse_lote_id(lote_id: str) -> dict:
    """Extrae metadatos del lote_id para pre-poblar CampanaLote."""
    m = _LOTE_MENSUAL_RE.match(lote_id)
    if m:
        anio, mes, letra = m.group(1), m.group(2), m.group(3).upper()
        return {
            "es_mensual": True,
            "letra":      letra,
            "anio_mes":   f"{anio}-{mes}",
        }
    return {"es_mensual": False, "letra": None, "anio_mes": None}


def get_or_create_lote(lote_id: str) -> CampanaLote:
    """
    Retorna el CampanaLote existente o crea uno nuevo.
    No hace commit — el llamador es responsable.
    """
    lote = CampanaLote.query.filter_by(lote_id=lote_id).first()
    if lote:
        return lote
    meta = _parse_lote_id(lote_id)
    try:
        lote = CampanaLote(
            lote_id=lote_id,
            local_comunicaciones=0,
            local_jornadas=0,
            local_rebotes_hard=0,
            local_rebotes_soft=0,
            local_respuestas_pos=0,
            local_no_contactar=0,
            local_retiros=0,
            **meta,
        )
        db.session.add(lote)
        db.session.flush()  # detectar UNIQUE violation antes del commit padre
        return lote
    except IntegrityError:
        db.session.rollback()
        return CampanaLote.query.filter_by(lote_id=lote_id).first()


def _update_lote_metrics(lote: CampanaLote, event_type: str, payload: dict) -> None:
    """
    Actualiza contadores locales del lote en función del tipo de evento.
    Se llama DESPUÉS de persistir el evento específico.
    """
    now = datetime.now(timezone.utc)
    lote.ultimo_evento_at = now

    if event_type == "comunicacion":
        lote.local_comunicaciones += 1
        enviado_en = payload.get("enviado_en")
        ts = enviado_en if isinstance(enviado_en, datetime) else now
        if lote.primera_comunicacion_at is None:
            lote.primera_comunicacion_at = ts
        lote.ultima_comunicacion_at = ts
        # Jornada única
        fecha = payload.get("fecha_jornada")
        if fecha:
            existing = db.session.query(
                db.func.count(CampanaComunicacion.id)
            ).filter(
                CampanaComunicacion.lote_id == lote.lote_id,
                CampanaComunicacion.fecha_jornada == fecha,
            ).scalar()
            if existing == 1:  # recién insertada
                lote.local_jornadas += 1

    elif event_type == "rebote":
        tipo = payload.get("rebote_tipo", "hard")
        if tipo == "hard":
            lote.local_rebotes_hard += 1
        else:
            lote.local_rebotes_soft += 1

    elif event_type == "respuesta":
        clasificacion = payload.get("clasificacion", "")
        if clasificacion == "respuesta_positiva":
            lote.local_respuestas_pos += 1
        elif clasificacion == "no_contactar":
            lote.local_no_contactar += 1

    elif event_type == "retiro":
        lote.local_retiros += 1

    elif event_type == "estado_lote":
        # Sincronizar snapshot del worker
        estado = payload.get("estado")
        if estado:
            lote.estado = estado
        total_items = payload.get("total_items")
        if total_items is not None:
            lote.worker_total_items = total_items
        elif payload.get("resumen"):
            # El worker envía `resumen` con conteos por estado_envio.
            # Derivar seleccionados = todo lo que NO está en omitido
            # (aceptado + en_proceso + enviado + pendiente + rebotado).
            # Esto equivale al plan diario real, sin confundir con total_elegibles.
            _OMITIDO = {"omitido"}
            derived = sum(
                v for k, v in payload["resumen"].items()
                if k not in _OMITIDO
            )
            if derived > 0:
                lote.worker_total_items = derived
        total_jornadas = payload.get("total_jornadas")
        if total_jornadas is not None:
            lote.local_jornadas = total_jornadas


def _update_bandeja(bandeja_nombre: str, fecha_jornada: str) -> None:
    """Incrementa comunicaciones_hoy de la bandeja. Resetea al cambiar de fecha."""
    if not bandeja_nombre:
        return
    bj = CampanaBandeja.query.filter_by(nombre=bandeja_nombre).first()
    if bj is None:
        bj = CampanaBandeja(nombre=bandeja_nombre, comunicaciones_hoy=0)
        db.session.add(bj)
    if bj.fecha_hoy_lima != fecha_jornada:
        bj.comunicaciones_hoy = 0
        bj.fecha_hoy_lima = fecha_jornada
    bj.comunicaciones_hoy += 1


# ─────────────────────────────────────────────────────────────────────────────
# Sync meta
# ─────────────────────────────────────────────────────────────────────────────

def get_sync_meta(lote_id: Optional[str] = None) -> CampanaSyncMeta:
    """Retorna (o crea) la fila de CampanaSyncMeta para un lote o global."""
    row = CampanaSyncMeta.query.filter_by(lote_id=lote_id).first()
    if row is None:
        row = CampanaSyncMeta(
            lote_id=lote_id,
            eventos_recibidos=0,
            eventos_procesados=0,
            eventos_duplicados=0,
            eventos_error=0,
        )
        db.session.add(row)
    return row


def _touch_sync_meta(
    lote_id: Optional[str],
    *,
    was_duplicate: bool = False,
    was_error: bool = False,
) -> None:
    """
    Actualiza contadores de sync_meta global y por lote.
    Llamar DESPUÉS de procesar el evento (dentro de la misma transacción).
    """
    now = datetime.now(timezone.utc)
    for lid in (None, lote_id):
        meta = get_sync_meta(lid)
        meta.eventos_recibidos += 1
        if was_duplicate:
            meta.eventos_duplicados += 1
        elif was_error:
            meta.eventos_error += 1
        else:
            meta.eventos_procesados += 1
        if meta.primer_evento_at is None:
            meta.primer_evento_at = now
        meta.ultimo_evento_at = now


# ─────────────────────────────────────────────────────────────────────────────
# Persistencia por tipo de evento
# ─────────────────────────────────────────────────────────────────────────────

def _persist_comunicacion(evt: dict) -> None:
    comm = CampanaComunicacion(
        event_id=evt["event_id"],
        lote_id=evt["lote_id"],
        worker_item_id=evt["worker_item_id"],
        fecha_jornada=evt["fecha_jornada"],
        enviado_en=evt.get("enviado_en"),
        bandeja=evt["bandeja"],
        sector=evt.get("sector"),
        email_dominio=evt.get("email_dominio"),
        gmail_message_id=evt.get("gmail_message_id"),
        razon_social=evt.get("razon_social"),
        ruc=evt.get("ruc"),
        nombre_contacto=evt.get("nombre_contacto"),
        cargo=evt.get("cargo"),
        email_dest=evt.get("email_dest"),
        telefono=evt.get("telefono"),
        telefono_alt=evt.get("telefono_alt"),
        provincia=evt.get("provincia"),
    )
    db.session.add(comm)
    _update_bandeja(evt["bandeja"], evt["fecha_jornada"])


def _persist_rebote(evt: dict) -> None:
    rebote = CampanaRebote(
        event_id=evt["event_id"],
        lote_id=evt["lote_id"],
        worker_item_id=evt["worker_item_id"],
        bandeja=evt.get("bandeja"),
        rebote_tipo=evt["rebote_tipo"],
        smtp_code=evt.get("smtp_code"),
        rebote_motivo=evt.get("rebote_motivo"),
        email_dominio=evt.get("email_dominio"),
        rebote_detectado_en=evt.get("rebote_detectado_en"),
    )
    db.session.add(rebote)


def _persist_respuesta(evt: dict) -> None:
    resp = CampanaRespuesta(
        event_id=evt["event_id"],
        lote_id=evt["lote_id"],
        worker_item_id=evt.get("worker_item_id"),
        worker_jornada_id=evt.get("worker_jornada_id"),
        bandeja_receptora=evt.get("bandeja_receptora"),
        clasificacion=evt["clasificacion"],
        correlacion_metodo=evt.get("correlacion_metodo"),
        email_dominio=evt.get("email_dominio"),
        recibido_at=evt.get("recibido_at"),
    )
    db.session.add(resp)


def _persist_retiro(evt: dict) -> None:
    retiro = CampanaRetiro(
        event_id=evt["event_id"],
        lote_id=evt["lote_id"],
        worker_item_id=evt["worker_item_id"],
        motivo=evt.get("motivo"),
        email_dominio=evt.get("email_dominio"),
        registrado_en=evt.get("registrado_en"),
    )
    db.session.add(retiro)


_VALIDATORS = {
    "comunicacion":  validate_comunicacion,
    "rebote":        validate_rebote,
    "respuesta":     validate_respuesta,
    "retiro":        validate_retiro,
    "estado_lote":   validate_estado_lote,
}

_PERSISTERS = {
    "comunicacion":  _persist_comunicacion,
    "rebote":        _persist_rebote,
    "respuesta":     _persist_respuesta,
    "retiro":        _persist_retiro,
}


# ─────────────────────────────────────────────────────────────────────────────
# API pública
# ─────────────────────────────────────────────────────────────────────────────

def ingest_evento(evt_raw: dict) -> Tuple[str, Optional[str]]:
    """
    Procesa un único evento del worker.

    Retorna:
        ("ok", None)         — procesado y persistido.
        ("duplicate", None)  — event_id ya existe, ignorado (idempotente).
        ("invalid", msg)     — payload inválido; no se persiste.
        ("error", msg)       — error inesperado en DB.

    Gestiona su propia transacción (commit o rollback).
    """
    event_type = str(evt_raw.get("event_type", "")).strip().lower()
    if event_type not in VALID_EVENT_TYPES:
        return "invalid", f"event_type desconocido: {event_type!r}"

    validator = _VALIDATORS.get(event_type)
    if validator is None:
        return "invalid", f"sin validador para event_type: {event_type!r}"

    evt, err = validator(evt_raw)
    if err:
        return "invalid", err

    event_id = evt["event_id"]
    lote_id  = evt["lote_id"]

    # Idempotencia — verificar antes de abrir la transacción
    if CampanaEvento.query.filter_by(event_id=event_id).count():
        return "duplicate", None

    try:
        # Registro en log de auditoría
        registro = CampanaEvento(
            event_id=event_id,
            event_type=event_type,
            lote_id=lote_id,
            procesado=True,
        )
        db.session.add(registro)

        # Lote
        lote = get_or_create_lote(lote_id)

        # Persistir en tabla específica (estado_lote solo actualiza lote)
        persister = _PERSISTERS.get(event_type)
        if persister:
            persister(evt)

        # Métricas del lote
        _update_lote_metrics(lote, event_type, evt)

        # Sync meta
        _touch_sync_meta(lote_id)
        if event_type == "estado_lote":
            meta = get_sync_meta(lote_id)
            meta.ultimo_estado_lote_at = datetime.now(timezone.utc)

        db.session.commit()
        return "ok", None

    except IntegrityError as exc:
        db.session.rollback()
        # Puede ser race condition en idempotencia (UNIQUE violation)
        if "event_id" in str(exc.orig).lower() or "uq_campana" in str(exc.orig).lower():
            return "duplicate", None
        log.error("[campanas_email] IntegrityError event_id=%s: %s", event_id, exc)
        # Guardar payload para reintento manual
        _save_failed_evento(event_id, event_type, lote_id, evt_raw, str(exc))
        return "error", "IntegrityError — ver campana_eventos con error_msg"

    except Exception as exc:  # noqa: BLE001
        db.session.rollback()
        log.exception("[campanas_email] Error procesando event_id=%s", event_id)
        _save_failed_evento(event_id, event_type, lote_id, evt_raw, str(exc))
        return "error", str(exc)


def _save_failed_evento(
    event_id: str,
    event_type: str,
    lote_id: str,
    payload: dict,
    error_msg: str,
) -> None:
    """Guarda un registro de error para reintento manual. No lanza excepciones."""
    try:
        # Solo si no existe ya un registro (ej. error en persister, ya creamos el registro)
        if not CampanaEvento.query.filter_by(event_id=event_id).count():
            registro = CampanaEvento(
                event_id=event_id,
                event_type=event_type,
                lote_id=lote_id,
                procesado=False,
                payload_json=json.dumps(payload, default=str),
                error_msg=error_msg[:500],
            )
            db.session.add(registro)
        else:
            reg = CampanaEvento.query.filter_by(event_id=event_id).first()
            if reg:
                reg.procesado = False
                reg.error_msg = error_msg[:500]
        _touch_sync_meta(lote_id, was_error=True)
        db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()


def process_batch(eventos_raw: list) -> dict:
    """
    Procesa un batch de eventos del worker con tolerancia a fallos parciales.

    Retorna un dict con:
        procesados: int — eventos nuevos guardados
        duplicados: int — event_ids ya existentes (idempotentes)
        invalidos:  int — payloads con error de validación
        errores:    int — fallos inesperados en DB
        detalle:    list[dict] — {index, event_id, status, msg} para los no-ok
    """
    result = {
        "procesados": 0,
        "duplicados": 0,
        "invalidos":  0,
        "errores":    0,
        "detalle":    [],
    }

    for idx, evt_raw in enumerate(eventos_raw):
        if not isinstance(evt_raw, dict):
            result["invalidos"] += 1
            result["detalle"].append({
                "index": idx,
                "event_id": None,
                "status": "invalid",
                "msg": "evento no es un objeto JSON",
            })
            continue

        status, msg = ingest_evento(evt_raw)

        if status == "ok":
            result["procesados"] += 1
        elif status == "duplicate":
            result["duplicados"] += 1
        elif status == "invalid":
            result["invalidos"] += 1
            result["detalle"].append({
                "index":    idx,
                "event_id": evt_raw.get("event_id"),
                "status":   "invalid",
                "msg":      msg,
            })
        else:  # error
            result["errores"] += 1
            result["detalle"].append({
                "index":    idx,
                "event_id": evt_raw.get("event_id"),
                "status":   "error",
                "msg":      msg,
            })

    return result
