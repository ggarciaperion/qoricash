"""
Endpoints de ingesta para el worker (T1) → Flask (T3).

Autenticación: Bearer <SYNC_SECRET> — mismo esquema que sync_api.py.
Todos los endpoints son @csrf.exempt (machine-to-machine).

Rutas implementadas:
  POST /api/sync/campana/eventos       — batch de eventos (campana_sync.py real)
  POST /api/campanas/rebotes           — rebote individual (EVENTOS_WORKER_V1.json)
  POST /api/campanas/respuestas        — respuesta individual
  GET  /api/campanas/lotes/<lote_id>   — estado del lote (pull del worker)

Nota sobre rutas duales:
  campana_sync.py usa /api/sync/campana/eventos (documentado en CONTRATO_INTEGRACION).
  EVENTOS_WORKER_V1.json propone /api/campanas/eventos, /api/campanas/rebotes, etc.
  Implementamos ambas familias para compatibilidad.
"""
import hmac
import logging
import os

from flask import Blueprint, request, jsonify, current_app

from app.extensions import csrf
from app.campanas_email.models import CampanaLote
from app.campanas_email.schemas import validate_batch, validate_rebote, validate_respuesta
from app.campanas_email.services import ingest_evento, process_batch, get_sync_meta

log = logging.getLogger(__name__)

campanas_ingest_bp = Blueprint(
    "campanas_ingest",
    __name__,
)


# ─────────────────────────────────────────────────────────────────────────────
# Auth
# ─────────────────────────────────────────────────────────────────────────────

def _check_bearer() -> bool:
    """
    Valida Authorization: Bearer <SYNC_SECRET> con tiempo constante.
    Reutiliza el mismo patrón de sync_api.py.
    """
    secret = os.environ.get("SYNC_SECRET", "").strip()
    if not secret:
        log.warning("[campanas_ingest] SYNC_SECRET no configurado")
        return False
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return False
    token = auth[len("Bearer "):]
    return hmac.compare_digest(token.encode(), secret.encode())


def _auth_error():
    return jsonify({"ok": False, "error": "Unauthorized"}), 401


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/sync/campana/eventos  — batch principal (campana_sync.py)
# ─────────────────────────────────────────────────────────────────────────────

@campanas_ingest_bp.route("/api/sync/campana/eventos", methods=["POST"])
@csrf.exempt
def sync_campana_eventos():
    """
    Recibe un batch de eventos del worker.

    Body: {"eventos": [...], "batch_size": N}
    Response 200: {"ok": true, "procesados": N, "duplicados": N, ...}
    Response 207: parcial — algunos inválidos o errores.
    Response 401: sin credenciales válidas.
    Response 400: payload malformado.
    """
    if not _check_bearer():
        return _auth_error()

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"ok": False, "error": "JSON inválido o Content-Type incorrecto"}), 400

    eventos_raw, err = validate_batch(payload)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    result = process_batch(eventos_raw)

    # 207 Multi-Status si hay errores o inválidos
    status_code = 207 if (result["invalidos"] + result["errores"]) > 0 else 200
    return jsonify({"ok": True, **result}), status_code


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/campanas/eventos  — batch alternativo (EVENTOS_WORKER_V1.json)
# ─────────────────────────────────────────────────────────────────────────────

@campanas_ingest_bp.route("/api/campanas/eventos", methods=["POST"])
@csrf.exempt
def campanas_eventos():
    """Alias de /api/sync/campana/eventos para compatibilidad con EVENTOS_WORKER_V1.json."""
    if not _check_bearer():
        return _auth_error()

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({"ok": False, "error": "JSON inválido"}), 400

    eventos_raw, err = validate_batch(payload)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    result = process_batch(eventos_raw)
    status_code = 207 if (result["invalidos"] + result["errores"]) > 0 else 200
    return jsonify({"ok": True, **result}), status_code


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/campanas/rebotes  — rebote individual
# ─────────────────────────────────────────────────────────────────────────────

@campanas_ingest_bp.route("/api/campanas/rebotes", methods=["POST"])
@csrf.exempt
def campanas_rebote():
    """
    Recibe un evento de rebote individual del worker.

    Body: rebote event JSON (ver EVENTOS_WORKER_V1.json)
    Response 200: {"ok": true, "event_id": "..."}
    Response 409: event_id duplicado (idempotente).
    """
    if not _check_bearer():
        return _auth_error()

    evt_raw = request.get_json(silent=True)
    if not isinstance(evt_raw, dict):
        return jsonify({"ok": False, "error": "JSON inválido"}), 400

    # Forzar event_type para ruta específica
    evt_raw.setdefault("event_type", "rebote")

    status, msg = ingest_evento(evt_raw)

    if status == "ok":
        return jsonify({"ok": True, "event_id": evt_raw.get("event_id")}), 200
    if status == "duplicate":
        return jsonify({"ok": True, "duplicate": True,
                        "event_id": evt_raw.get("event_id")}), 409
    if status == "invalid":
        return jsonify({"ok": False, "error": msg}), 422
    return jsonify({"ok": False, "error": msg}), 500


# ─────────────────────────────────────────────────────────────────────────────
# POST /api/campanas/respuestas  — respuesta individual
# ─────────────────────────────────────────────────────────────────────────────

@campanas_ingest_bp.route("/api/campanas/respuestas", methods=["POST"])
@csrf.exempt
def campanas_respuesta():
    """
    Recibe un evento de respuesta clasificada del worker.

    Body: respuesta event JSON (ver EVENTOS_WORKER_V1.json)
    """
    if not _check_bearer():
        return _auth_error()

    evt_raw = request.get_json(silent=True)
    if not isinstance(evt_raw, dict):
        return jsonify({"ok": False, "error": "JSON inválido"}), 400

    evt_raw.setdefault("event_type", "respuesta")

    status, msg = ingest_evento(evt_raw)

    if status == "ok":
        return jsonify({"ok": True, "event_id": evt_raw.get("event_id")}), 200
    if status == "duplicate":
        return jsonify({"ok": True, "duplicate": True,
                        "event_id": evt_raw.get("event_id")}), 409
    if status == "invalid":
        return jsonify({"ok": False, "error": msg}), 422
    return jsonify({"ok": False, "error": msg}), 500


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/campanas/lotes/<lote_id>  — estado del lote (pull del worker)
# ─────────────────────────────────────────────────────────────────────────────

@campanas_ingest_bp.route("/api/campanas/lotes/<lote_id>", methods=["GET"])
@csrf.exempt
def campanas_lote_estado(lote_id: str):
    """
    Retorna el estado actual del lote (para pull del worker o dashboard).

    Response 200: {"ok": true, "lote": {...}}
    Response 404: lote no encontrado.
    """
    if not _check_bearer():
        return _auth_error()

    lote = CampanaLote.query.filter_by(lote_id=lote_id).first()
    if lote is None:
        return jsonify({"ok": False, "error": f"lote {lote_id!r} no encontrado"}), 404

    sync_meta = get_sync_meta(lote_id)
    return jsonify({
        "ok": True,
        "lote": lote.to_dict(),
        "sync": {
            "eventos_recibidos":  sync_meta.eventos_recibidos,
            "eventos_procesados": sync_meta.eventos_procesados,
            "eventos_duplicados": sync_meta.eventos_duplicados,
            "eventos_error":      sync_meta.eventos_error,
            "ultimo_evento_at": (
                sync_meta.ultimo_evento_at.isoformat()
                if sync_meta.ultimo_evento_at else None
            ),
        },
    }), 200


# ─────────────────────────────────────────────────────────────────────────────
# GET /api/sync/campana/confirmados  — confirmación de eventos procesados
# ─────────────────────────────────────────────────────────────────────────────

@campanas_ingest_bp.route("/api/sync/campana/confirmados", methods=["GET"])
@csrf.exempt
def sync_campana_confirmados():
    """
    Retorna metadatos de sync global para que el worker confirme la recepción.
    Usado por campana_sync.py en su step de verificación.
    """
    if not _check_bearer():
        return _auth_error()

    meta = get_sync_meta(None)  # global
    return jsonify({
        "ok": True,
        "eventos_procesados": meta.eventos_procesados,
        "eventos_duplicados": meta.eventos_duplicados,
        "ultimo_evento_at": (
            meta.ultimo_evento_at.isoformat() if meta.ultimo_evento_at else None
        ),
        "antiguedad_minutos": meta.antiguedad_minutos(),
    }), 200
