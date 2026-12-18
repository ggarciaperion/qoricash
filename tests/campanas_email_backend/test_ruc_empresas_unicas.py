"""
Tests de regresión para correcciones D1-D4 (commit post-4566bb1).

RUC-01  schemas: ruc del payload del worker queda en el dict validado
RUC-02  schemas: ruc ausente → None (no falla)
RUC-03  services: razon_social se persiste en la tabla
RUC-04  services: ruc se persiste en la tabla
RUC-05  dashboard /metricas: empresas_unicas usa ruc cuando disponible
RUC-06  dashboard /metricas: empresas_unicas cae back a email_dominio cuando ruc=None
RUC-07  dashboard /empresa/<id>: ruc expuesto en respuesta (no hardcoded None)
"""
import json
import os
import sys
from datetime import date, timezone, datetime

import pytest

for _m in (
    "cloudinary", "cloudinary.uploader", "cloudinary.api",
    "cloudinary.exceptions", "cloudinary.utils",
    "eventlet", "eventlet.green", "eventlet.hubs",
    "flask_socketio",
):
    sys.modules.setdefault(_m, __import__("unittest.mock", fromlist=["MagicMock"]).MagicMock())

os.environ.setdefault("DATABASE_URL",        "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY",          "test-ruc-secret")
os.environ.setdefault("WTF_CSRF_SECRET_KEY", "test-ruc-csrf")
os.environ.setdefault("SYNC_SECRET",         "test-ruc-sync-secret")
_SYNC_SECRET_VALUE = os.environ["SYNC_SECRET"]   # read back actual value
os.environ.setdefault("ANTHROPIC_API_KEY",   "")
os.environ.setdefault("CLOUDINARY_URL",      "")
os.environ.setdefault("TWILIO_ACCOUNT_SID",  "")
os.environ.setdefault("TWILIO_AUTH_TOKEN",   "")
os.environ.setdefault("TWILIO_PHONE_NUMBER", "")

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture()
def _fapp():
    from app import create_app
    from app.extensions import db as _db
    _app = create_app({
        "TESTING":                 True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED":        False,
        "SECRET_KEY":              "test-ruc-secret",
        "SYNC_SECRET":             _SYNC_SECRET_VALUE,
        "LOGIN_DISABLED":          False,
        "CC_WRITE_ENABLED":        True,
    })
    with _app.app_context():
        _db.create_all()
        yield _app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture()
def _client(_fapp):
    return _fapp.test_client()


@pytest.fixture()
def _auth(_fapp, _client):
    from app.extensions import db
    from app.models.user import User
    from werkzeug.security import generate_password_hash
    with _fapp.app_context():
        u = User(username="ruc_master", email="ruc@test.com",
                 dni="22222222", role="Master")
        u.password_hash = generate_password_hash("pass", method="pbkdf2:sha256")
        db.session.add(u)
        db.session.commit()
        uid = u.id
    with _client.session_transaction() as sess:
        sess["_user_id"] = str(uid)
        sess["_fresh"]   = True
    return _client


_SYNC_HEADERS = {
    "Authorization": f"Bearer {_SYNC_SECRET_VALUE}",
    "Content-Type":  "application/json",
}


def _post_evento(client, evento: dict):
    r = client.post(
        "/api/sync/campana/eventos",
        data=json.dumps({"eventos": [evento]}),
        headers=_SYNC_HEADERS,
    )
    assert r.status_code == 200, r.get_json()
    return r


# ── RUC-01 / RUC-02: schemas ─────────────────────────────────────────────────

def test_RUC01_schema_propaga_ruc():
    """El dict validado contiene ruc cuando el payload lo trae."""
    from app.campanas_email.schemas import validate_comunicacion
    evt = {
        "event_type":       "comunicacion",
        "event_id":         "ruc_test_ev_01",
        "lote_id":          "cm_test_ruc",
        "item_id":          1,
        "fecha_jornada":    "2026-12-17",
        "bandeja":          "ggarcia",
        "email":            "contacto@empresa.com",
        "sector":           "comercio",
        "enviado_en":       "2026-12-17T10:00:00Z",
        "gmail_message_id": "msg_01",
        "ruc":              "20123456789",
        "razon_social":     "Empresa Test SAC",
    }
    result, err = validate_comunicacion(evt)
    assert err is None
    assert result["ruc"] == "20123456789", f"ruc no propagado: {result.get('ruc')!r}"
    assert result["razon_social"] == "Empresa Test SAC"


def test_RUC02_schema_ruc_ausente_es_none():
    """Sin ruc en el payload, el dict validado tiene ruc=None (no KeyError)."""
    from app.campanas_email.schemas import validate_comunicacion
    evt = {
        "event_type":       "comunicacion",
        "event_id":         "ruc_test_ev_02",
        "lote_id":          "cm_test_ruc",
        "item_id":          2,
        "fecha_jornada":    "2026-12-17",
        "bandeja":          "ggarcia",
        "email":            "otro@empresa.com",
        "sector":           "comercio",
        "enviado_en":       "2026-12-17T10:00:00Z",
        "gmail_message_id": "msg_02",
    }
    result, err = validate_comunicacion(evt)
    assert err is None
    assert result["ruc"] is None, f"ruc debe ser None cuando ausente, got {result.get('ruc')!r}"


# ── RUC-03 / RUC-04: services (via ingest endpoint) ──────────────────────────

def test_RUC03_razon_social_persistida(_fapp, _auth):
    """razon_social queda guardada en campana_comunicaciones."""
    _post_evento(_auth, {
        "event_type":       "comunicacion",
        "event_id":         "ruc_test_rs_01",
        "lote_id":          "cm_test_persist",
        "item_id":          10,
        "fecha_jornada":    date.today().isoformat(),
        "bandeja":          "ggarcia",
        "email":            "rs@empresa.com",
        "sector":           "comercio",
        "enviado_en":       f"{date.today().isoformat()}T10:00:00Z",
        "gmail_message_id": "msg_rs_01",
        "razon_social":     "Empresa RS SAC",
    })
    from app.extensions import db
    from app.campanas_email.models import CampanaComunicacion
    with _fapp.app_context():
        comm = db.session.query(CampanaComunicacion).filter_by(event_id="ruc_test_rs_01").first()
        assert comm is not None
        assert comm.razon_social == "Empresa RS SAC", (
            f"razon_social no persistida: {comm.razon_social!r}"
        )


def test_RUC04_ruc_persistido(_fapp, _auth):
    """ruc queda guardado en campana_comunicaciones."""
    _post_evento(_auth, {
        "event_type":       "comunicacion",
        "event_id":         "ruc_test_ruc_01",
        "lote_id":          "cm_test_persist",
        "item_id":          11,
        "fecha_jornada":    date.today().isoformat(),
        "bandeja":          "ggarcia",
        "email":            "ruc@empresa.com",
        "sector":           "comercio",
        "enviado_en":       f"{date.today().isoformat()}T10:00:00Z",
        "gmail_message_id": "msg_ruc_01",
        "ruc":              "20999888777",
        "razon_social":     "RUC Test Corp",
    })
    from app.extensions import db
    from app.campanas_email.models import CampanaComunicacion
    with _fapp.app_context():
        comm = db.session.query(CampanaComunicacion).filter_by(event_id="ruc_test_ruc_01").first()
        assert comm is not None
        assert comm.ruc == "20999888777", f"ruc no persistido: {comm.ruc!r}"


# ── RUC-05 / RUC-06: empresas_unicas en /metricas ────────────────────────────

def test_RUC05_empresas_unicas_usa_ruc_cuando_disponible(_fapp, _auth):
    """
    3 envíos con 2 RUC distintos → empresas_unicas = 2 (no 3).
    Verifica que el cómputo usa ruc y no worker_item_id.
    """
    hoy = date.today().isoformat()
    for i, (item, ruc) in enumerate([(20, "20100100100"), (21, "20100100100"), (22, "20200200200")]):
        _post_evento(_auth, {
            "event_type":       "comunicacion",
            "event_id":         f"ruc_met_05_{i}",
            "lote_id":          "cm_test_met05",
            "item_id":          item,
            "fecha_jornada":    hoy,
            "bandeja":          "ggarcia",
            "email":            f"user{i}@empresa{i}.com",
            "sector":           "comercio",
            "enviado_en":       f"{hoy}T10:00:00Z",
            "gmail_message_id": f"msg_met05_{i}",
            "ruc":              ruc,
        })
    r = _auth.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["empresas_unicas"] == 2, (
        f"3 envíos / 2 RUC → empresas_unicas debe ser 2, got {d['empresas_unicas']}"
    )


def test_RUC06_empresas_unicas_fallback_dominio_cuando_sin_ruc(_fapp, _auth):
    """
    3 envíos sin ruc: 2 con mismo dominio + 1 diferente → empresas_unicas = 2.
    Verifica el fallback a email_dominio cuando ruc es None.
    """
    hoy = date.today().isoformat()
    emails = ["a@mismo.com", "b@mismo.com", "c@diferente.com"]
    for i, email in enumerate(emails):
        _post_evento(_auth, {
            "event_type":       "comunicacion",
            "event_id":         f"ruc_met_06_{i}",
            "lote_id":          "cm_test_met06",
            "item_id":          30 + i,
            "fecha_jornada":    hoy,
            "bandeja":          "ggarcia",
            "email":            email,
            "sector":           "comercio",
            "enviado_en":       f"{hoy}T10:00:00Z",
            "gmail_message_id": f"msg_met06_{i}",
            # sin ruc
        })
    r = _auth.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["empresas_unicas"] == 2, (
        f"3 envíos sin ruc / 2 dominios → empresas_unicas debe ser 2, got {d['empresas_unicas']}"
    )


# ── RUC-07: /empresa/<id> expone ruc real ─────────────────────────────────────

def test_RUC07_detalle_empresa_expone_ruc(_fapp, _auth):
    """El endpoint /empresa/<worker_item_id> retorna ruc real, no None hardcodeado."""
    hoy = date.today().isoformat()
    _post_evento(_auth, {
        "event_type":       "comunicacion",
        "event_id":         "ruc_det_07_01",
        "lote_id":          "cm_test_det07",
        "item_id":          99,
        "fecha_jornada":    hoy,
        "bandeja":          "ggarcia",
        "email":            "det@empresa.com",
        "sector":           "comercio",
        "enviado_en":       f"{hoy}T10:00:00Z",
        "gmail_message_id": "msg_det07",
        "ruc":              "20777666555",
        "razon_social":     "Det Corp SAC",
    })
    r = _auth.get("/api/campanas/prospectos/99")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ruc"] == "20777666555", (
        f"ruc debe ser '20777666555', got {d.get('ruc')!r}"
    )
