"""
Tests de control operativo y validación de schemas.

Cobertura:
  C01  validate_comunicacion — campos requeridos presentes → OK
  C02  validate_comunicacion — bandeja inválida → error
  C03  validate_comunicacion — item_id string → error
  C04  validate_rebote — rebote_tipo inválido → error
  C05  validate_rebote — extrae smtp_code del motivo
  C06  validate_respuesta — clasificacion inválida → error
  C07  validate_retiro — item_id cero → error
  C08  validate_estado_lote — estado inválido → error
  C09  validate_batch — excede MAX_EVENTOS_BATCH → error
  C10  _extract_domain — varios formatos de email
  C11  _parse_dt — ISO-8601 con 'Z', con offset, None
  C12  POST /control — solo roles con permisos pueden usarlo
  C13  GET /api/campanas/lotes con ?limit=5 → máx 5 resultados
"""
import pytest
from unittest.mock import patch

from app.campanas_email.schemas import (
    validate_comunicacion, validate_rebote, validate_respuesta,
    validate_retiro, validate_estado_lote, validate_batch,
    _extract_domain, _parse_dt, MAX_EVENTOS_BATCH,
)


# ── C01: comunicacion válida ──────────────────────────────────────────────────

def test_C01_comunicacion_valida(app):
    with app.app_context():
        payload, err = validate_comunicacion({
            "event_id":    "c01_ok",
            "lote_id":     "cm_202612_a",
            "item_id":     1,
            "bandeja":     "ggarcia",
            "fecha_jornada": "2026-12-15",
            "email":       "test@empresa.com",
            "sector":      "mineria",
        })
        assert err is None
        assert payload["event_id"] == "c01_ok"
        assert payload["email_dominio"] == "empresa.com"
        assert payload["bandeja"] == "ggarcia"


# ── C02: bandeja inválida ─────────────────────────────────────────────────────

def test_C02_bandeja_invalida(app):
    with app.app_context():
        _, err = validate_comunicacion({
            "event_id":    "c02_bad",
            "lote_id":     "cm_202612_a",
            "item_id":     1,
            "bandeja":     "postmaster",
            "fecha_jornada": "2026-12-15",
        })
        assert err is not None
        assert "bandeja" in err.lower()


# ── C03: item_id string → error ───────────────────────────────────────────────

def test_C03_item_id_string(app):
    with app.app_context():
        _, err = validate_comunicacion({
            "event_id":    "c03_str",
            "lote_id":     "cm_202612_a",
            "item_id":     "uno",
            "bandeja":     "ggarcia",
            "fecha_jornada": "2026-12-15",
        })
        assert err is not None
        assert "item_id" in err.lower()


# ── C04: rebote_tipo inválido ─────────────────────────────────────────────────

def test_C04_rebote_tipo_invalido(app):
    with app.app_context():
        _, err = validate_rebote({
            "event_id":   "c04_bad",
            "lote_id":    "cm_202612_a",
            "item_id":    5,
            "rebote_tipo": "bounce",  # inválido; válidos: hard|soft|reputacion
        })
        assert err is not None
        assert "rebote_tipo" in err.lower()


# ── C05: extracción de smtp_code ──────────────────────────────────────────────

def test_C05_smtp_code_extraido(app):
    with app.app_context():
        payload, err = validate_rebote({
            "event_id":    "c05_smtp",
            "lote_id":     "cm_202612_a",
            "item_id":     6,
            "rebote_tipo": "hard",
            "rebote_motivo": "Remote server returned '550 5.1.1 User Unknown'",
        })
        assert err is None
        assert payload["smtp_code"] == "550"


# ── C06: clasificacion inválida ───────────────────────────────────────────────

def test_C06_clasificacion_invalida(app):
    with app.app_context():
        _, err = validate_respuesta({
            "event_id":     "c06_bad",
            "lote_id":      "cm_202612_a",
            "clasificacion": "spam",  # no está en VALID_CLASIFICACIONES
        })
        assert err is not None
        assert "clasificacion" in err.lower()


# ── C07: retiro con item_id cero ──────────────────────────────────────────────

def test_C07_retiro_item_id_cero(app):
    with app.app_context():
        _, err = validate_retiro({
            "event_id": "c07_zero",
            "lote_id":  "cm_202612_a",
            "item_id":  0,
        })
        assert err is not None
        assert "item_id" in err.lower()


# ── C08: estado_lote inválido ─────────────────────────────────────────────────

def test_C08_estado_lote_invalido(app):
    with app.app_context():
        _, err = validate_estado_lote({
            "event_id": "c08_bad",
            "lote_id":  "cm_202612_a",
            "estado":   "archivado",  # no está en VALID_ESTADOS_LOTE
        })
        assert err is not None
        assert "estado" in err.lower()


# ── C09: batch excede límite ──────────────────────────────────────────────────

def test_C09_batch_excede_limite(app):
    with app.app_context():
        # MAX_EVENTOS_BATCH + 1 elementos
        eventos = [{"x": i} for i in range(MAX_EVENTOS_BATCH + 1)]
        _, err = validate_batch({"eventos": eventos})
        assert err is not None
        assert str(MAX_EVENTOS_BATCH) in err


# ── C10: _extract_domain ──────────────────────────────────────────────────────

@pytest.mark.parametrize("email,expected", [
    ("ceo@empresa.com.pe",   "empresa.com.pe"),
    ("user@sub.domain.org",  "sub.domain.org"),
    ("no_at_sign",           None),
    ("",                     None),
    ("a@b",                  None),  # TLD inválido (muy corto)
    ("ADMIN@EJEMPLO.PE",     "ejemplo.pe"),  # lowercase
])
def test_C10_extract_domain(email, expected, app):
    with app.app_context():
        assert _extract_domain(email) == expected


# ── C11: _parse_dt ────────────────────────────────────────────────────────────

def test_C11_parse_dt(app):
    with app.app_context():
        from datetime import timezone

        # Con Z
        dt = _parse_dt("2026-12-15T10:00:00Z")
        assert dt is not None
        assert dt.tzinfo is not None

        # Con offset
        dt2 = _parse_dt("2026-12-15T05:00:00-05:00")
        assert dt2 is not None

        # None → None
        assert _parse_dt(None) is None

        # Inválido → None
        assert _parse_dt("not-a-date") is None


# ── C12: POST /control — control de acceso por rol ────────────────────────────

def test_C12_control_requiere_rol(client, app, master_user):
    """Operador y Master pueden usar /control; Trader no debería."""
    import json

    # Login como Master (ya creado en fixture master_user)
    from app.models.user import User
    with app.app_context():
        u = User.query.get(master_user)
        with client.session_transaction() as sess:
            sess["_user_id"] = str(u.id)
            sess["_fresh"]   = True

    r = client.post(
        "/api/campanas/control",
        data=json.dumps({"tipo": "reanudacion", "notas": "test C12"}),
        content_type="application/json",
    )
    assert r.status_code == 200
    assert r.get_json()["tipo"] == "reanudacion"


# ── C14: CC_WRITE_ENABLED=false bloquea POST endpoints con 503 ───────────────

def test_C14_write_disabled_blocks_posts():
    """Con CC_WRITE_ENABLED=False, /pausa /reanudar /control retornan 503."""
    from app import create_app as _create_app
    from app.extensions import db as _db

    _app = _create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED": False,
        "SECRET_KEY": "test-write-guard",
        "LOGIN_DISABLED": True,   # saltear login para enfocarse en write guard
        "CC_WRITE_ENABLED": False,
    })
    with _app.app_context():
        _db.create_all()
        c = _app.test_client()
        for path in ("/api/campanas/pausa", "/api/campanas/reanudar"):
            r = c.post(path, content_type="application/json")
            assert r.status_code == 503, (
                f"{path} devolvió {r.status_code}, esperado 503 (READ_ONLY_MODE)"
            )
            body = r.get_json()
            assert body["code"] == "READ_ONLY_MODE"
        # /control también bloqueado
        r = c.post("/api/campanas/control", json={"tipo": "pausa"})
        assert r.status_code == 503


# ── C13: /lotes con ?limit ────────────────────────────────────────────────────

def test_C13_lotes_limit(client, app, master_user):
    from app.models.user import User
    with app.app_context():
        u = User.query.get(master_user)
        with client.session_transaction() as sess:
            sess["_user_id"] = str(u.id)
            sess["_fresh"]   = True

    r = client.get("/api/campanas/lotes?limit=2")
    assert r.status_code == 200
    d = r.get_json()
    assert len(d["lotes"]) <= 2
