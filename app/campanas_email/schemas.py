"""
Validación de payloads del worker — campanas_email.

Funciones _validate_* retornan (payload_limpio, None) si OK,
o (None, "mensaje de error") si hay problema.

No usa dependencias externas (sin marshmallow/pydantic) para
mantener consistencia con el resto del proyecto Flask.
"""
import re
from datetime import datetime, timezone
from typing import Any, Optional, Tuple, List

_EMAIL_DOMAIN_RE = re.compile(r"@([\w.\-]+\.[\w]{2,})$")
_LOTE_ID_RE      = re.compile(r"^(cm_\d{6}_[ab]|\d{4}-\d{2}-\d{2}-.+)$", re.IGNORECASE)
_FECHA_RE        = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SMTP_CODE_RE    = re.compile(r"\b([45]\d{2})\b")

VALID_REBOTE_TIPOS    = {"hard", "soft", "reputacion"}
VALID_CLASIFICACIONES = {
    "respuesta_positiva", "consulta_tc", "auto_reply",
    "no_contactar", "bounce",
}
VALID_EVENT_TYPES = {"comunicacion", "rebote", "respuesta", "retiro", "estado_lote"}
VALID_ESTADOS_LOTE = {"en_progreso", "completado", "pausado", "cancelado", "pendiente", "error"}

MAX_LOTE_ID_LEN  = 50
MAX_MOTIVO_LEN   = 500
MAX_EVENTOS_BATCH = 500


def _extract_domain(email: str) -> Optional[str]:
    """Extrae el dominio del email o devuelve None."""
    if not email or "@" not in email:
        return None
    m = _EMAIL_DOMAIN_RE.search(email)
    return m.group(1).lower() if m else None


def _extract_smtp_code(motivo: Optional[str]) -> Optional[str]:
    if not motivo:
        return None
    m = _SMTP_CODE_RE.search(motivo)
    return m.group(1) if m else None


def _parse_dt(val: Any) -> Optional[datetime]:
    """Parsea ISO-8601 a datetime UTC. Tolera None."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def validate_comunicacion(evt: dict) -> Tuple[Optional[dict], Optional[str]]:
    """Valida un evento tipo 'comunicacion'."""
    event_id = str(evt.get("event_id", "")).strip()
    if not event_id:
        return None, "event_id requerido"

    lote_id = str(evt.get("lote_id", "")).strip()
    if not lote_id or len(lote_id) > MAX_LOTE_ID_LEN:
        return None, "lote_id inválido"

    item_id = evt.get("item_id")
    if not isinstance(item_id, int) or item_id <= 0:
        return None, "item_id debe ser entero positivo"

    bandeja = str(evt.get("bandeja", "")).strip()
    if bandeja not in {"ggarcia", "gerencia", "info"}:
        return None, f"bandeja desconocida: {bandeja!r}"

    fecha_jornada = str(evt.get("fecha_jornada", "")).strip()
    if not _FECHA_RE.match(fecha_jornada):
        return None, f"fecha_jornada inválida: {fecha_jornada!r}"

    email_raw = str(evt.get("email", ""))
    return {
        "event_id":        event_id,
        "event_type":      "comunicacion",
        "lote_id":         lote_id,
        "worker_item_id":  item_id,
        "fecha_jornada":   fecha_jornada,
        "enviado_en":      _parse_dt(evt.get("enviado_en")),
        "bandeja":         bandeja,
        "sector":          str(evt.get("sector", ""))[:80] or None,
        "email_dominio":   _extract_domain(email_raw),
        "gmail_message_id": str(evt.get("gmail_message_id") or evt.get("gmail_msg_id") or "")[:100] or None,
        "razon_social":    str(evt.get("razon_social", ""))[:200] or None,
        "ruc":             str(evt.get("ruc", ""))[:20] or None,
        "nombre_contacto": str(evt.get("nombre_contacto", ""))[:150] or None,
        "cargo":           str(evt.get("cargo", ""))[:100] or None,
        "email_dest":      str(evt.get("email_dest") or email_raw)[:200] or None,
        "telefono":        str(evt.get("telefono", ""))[:30] or None,
        "telefono_alt":    str(evt.get("telefono_alt", ""))[:30] or None,
        "provincia":       str(evt.get("provincia", ""))[:100] or None,
    }, None


def validate_rebote(evt: dict) -> Tuple[Optional[dict], Optional[str]]:
    """Valida un evento tipo 'rebote'."""
    event_id = str(evt.get("event_id", "")).strip()
    if not event_id:
        return None, "event_id requerido"

    lote_id = str(evt.get("lote_id", "")).strip()
    if not lote_id or len(lote_id) > MAX_LOTE_ID_LEN:
        return None, "lote_id inválido"

    item_id = evt.get("item_id")
    if not isinstance(item_id, int) or item_id <= 0:
        return None, "item_id debe ser entero positivo"

    rebote_tipo = str(evt.get("rebote_tipo", "")).strip().lower()
    if rebote_tipo not in VALID_REBOTE_TIPOS:
        return None, f"rebote_tipo inválido: {rebote_tipo!r}"

    motivo_raw = str(evt.get("rebote_motivo", "") or "")[:MAX_MOTIVO_LEN]

    return {
        "event_id":           event_id,
        "event_type":         "rebote",
        "lote_id":            lote_id,
        "worker_item_id":     item_id,
        "bandeja":            str(evt.get("bandeja", ""))[:20] or None,
        "rebote_tipo":        rebote_tipo,
        "smtp_code":          _extract_smtp_code(motivo_raw),
        "rebote_motivo":      motivo_raw or None,
        "email_dominio":      _extract_domain(str(evt.get("email", ""))),
        "rebote_detectado_en": _parse_dt(evt.get("rebote_detectado_en")),
    }, None


def validate_respuesta(evt: dict) -> Tuple[Optional[dict], Optional[str]]:
    """Valida un evento tipo 'respuesta'."""
    event_id = str(evt.get("event_id", "")).strip()
    if not event_id:
        return None, "event_id requerido"

    lote_id = str(evt.get("lote_id", "")).strip()
    if not lote_id or len(lote_id) > MAX_LOTE_ID_LEN:
        return None, "lote_id inválido"

    clasificacion = str(evt.get("clasificacion", "")).strip().lower()
    if clasificacion not in VALID_CLASIFICACIONES:
        return None, f"clasificacion inválida: {clasificacion!r}"

    return {
        "event_id":           event_id,
        "event_type":         "respuesta",
        "lote_id":            lote_id,
        "worker_item_id":     evt.get("item_id"),
        "worker_jornada_id":  evt.get("jornada_id"),
        "bandeja_receptora":  str(evt.get("bandeja_receptora", ""))[:20] or None,
        "clasificacion":      clasificacion,
        "correlacion_metodo": str(evt.get("correlacion_metodo", ""))[:50] or None,
        "email_dominio":      _extract_domain(str(evt.get("email", ""))),
        "recibido_at":        _parse_dt(evt.get("recibido_at")),
    }, None


def validate_retiro(evt: dict) -> Tuple[Optional[dict], Optional[str]]:
    """Valida un evento tipo 'retiro'."""
    event_id = str(evt.get("event_id", "")).strip()
    if not event_id:
        return None, "event_id requerido"

    lote_id = str(evt.get("lote_id", "")).strip()
    if not lote_id or len(lote_id) > MAX_LOTE_ID_LEN:
        return None, "lote_id inválido"

    item_id = evt.get("item_id")
    if not isinstance(item_id, int) or item_id <= 0:
        return None, "item_id debe ser entero positivo"

    return {
        "event_id":        event_id,
        "event_type":      "retiro",
        "lote_id":         lote_id,
        "worker_item_id":  item_id,
        "motivo":          str(evt.get("motivo", ""))[:100] or None,
        "email_dominio":   _extract_domain(str(evt.get("email", ""))),
        "registrado_en":   _parse_dt(evt.get("registrado_en")),
    }, None


def validate_estado_lote(evt: dict) -> Tuple[Optional[dict], Optional[str]]:
    """Valida un evento tipo 'estado_lote'."""
    event_id = str(evt.get("event_id", "")).strip()
    if not event_id:
        return None, "event_id requerido"

    lote_id = str(evt.get("lote_id", "")).strip()
    if not lote_id or len(lote_id) > MAX_LOTE_ID_LEN:
        return None, "lote_id inválido"

    estado = str(evt.get("estado", "")).strip().lower()
    if estado not in VALID_ESTADOS_LOTE:
        return None, f"estado inválido: {estado!r}"

    resumen = evt.get("resumen") or {}

    return {
        "event_id":           event_id,
        "event_type":         "estado_lote",
        "lote_id":            lote_id,
        "estado":             estado,
        "total_items":        evt.get("total_items"),
        "total_jornadas":     evt.get("total_jornadas"),
        "evaluado_en":        _parse_dt(evt.get("evaluado_en")),
        "fecha_inicio":       str(evt.get("fecha_inicio", ""))[:10] or None,
        "fecha_fin":          str(evt.get("fecha_fin", ""))[:10] or None,
        "resumen":            resumen,  # dict crudo para derivación en services
        "resumen_enviados":        resumen.get("enviados"),
        "resumen_rebotes_hard":    resumen.get("rebotes_hard"),
        "resumen_rebotes_soft":    resumen.get("rebotes_soft"),
        "resumen_respuestas_pos":  resumen.get("respuestas_positivas"),
        "resumen_no_contactar":    resumen.get("no_contactar"),
        "resumen_tasa_entrega_pct": resumen.get("tasa_entrega_pct"),
        "resumen_tasa_respuesta_pct": resumen.get("tasa_respuesta_pct"),
    }, None


def validate_batch(payload: dict) -> Tuple[Optional[List[dict]], Optional[str]]:
    """
    Valida el payload de un batch de eventos.
    Retorna lista de dicts validados o error.
    """
    if not isinstance(payload, dict):
        return None, "payload debe ser un objeto JSON"

    eventos_raw = payload.get("eventos")
    if not isinstance(eventos_raw, list):
        return None, "campo 'eventos' debe ser una lista"

    if len(eventos_raw) > MAX_EVENTOS_BATCH:
        return None, f"batch excede límite de {MAX_EVENTOS_BATCH} eventos"

    return eventos_raw, None
