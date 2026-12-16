"""
Fixtures compartidos para tests del backend de campanas_email.

Usa SQLite en memoria para aislamiento total — sin PostgreSQL requerido.
La app Flask se crea fresh por módulo de test.

Uso:
    python -m pytest tests/campanas_email_backend/ -v
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

# ── Parchear módulos problemáticos antes de importar la app ──────────────────
for _m in (
    "cloudinary", "cloudinary.uploader", "cloudinary.api",
    "cloudinary.exceptions", "cloudinary.utils",
    "eventlet", "eventlet.green", "eventlet.hubs",
    "flask_socketio",
):
    sys.modules.setdefault(_m, MagicMock())

# Variables de entorno mínimas para Flask
os.environ.setdefault("DATABASE_URL",         "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY",           "test-campanas-secret")
os.environ.setdefault("WTF_CSRF_SECRET_KEY",  "test-campanas-csrf")
os.environ.setdefault("SYNC_SECRET",          "test-sync-secret-abc123")
os.environ.setdefault("ANTHROPIC_API_KEY",    "")
os.environ.setdefault("CLOUDINARY_URL",       "")
os.environ.setdefault("TWILIO_ACCOUNT_SID",   "")
os.environ.setdefault("TWILIO_AUTH_TOKEN",    "")
os.environ.setdefault("TWILIO_PHONE_NUMBER",  "")

# Raíz del proyecto en sys.path
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app():
    """
    Flask app con SQLite :memory: y todas las tablas creadas.
    Scope module: una instancia por archivo de test.
    """
    from app import create_app
    from app.extensions import db as _db

    _app = create_app({
        "TESTING":           True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED":  False,
        "SECRET_KEY":        "test-campanas-secret",
        "SYNC_SECRET":       "test-sync-secret-abc123",
        "LOGIN_DISABLED":    False,
        "CC_WRITE_ENABLED":  True,   # habilitar escritura en tests
    })

    with _app.app_context():
        _db.create_all()
        yield _app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture(scope="module")
def client(app):
    """Test client para HTTP."""
    return app.test_client()


@pytest.fixture(scope="module")
def auth_headers():
    """Headers con Bearer válido para endpoints de ingesta."""
    return {"Authorization": "Bearer test-sync-secret-abc123",
            "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def bad_auth_headers():
    """Headers con Bearer inválido."""
    return {"Authorization": "Bearer token-incorrecto",
            "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def master_user(app):
    """Crea un usuario Master para tests de dashboard."""
    from app.extensions import db
    from app.models.user import User
    from werkzeug.security import generate_password_hash

    with app.app_context():
        u = User.query.filter_by(email="master@test.com").first()
        if u is None:
            u = User(
                username="test_master",
                email="master@test.com",
                dni="00000000",
                role="Master",
            )
            # Use pbkdf2 — macOS Python 3.9 (LibreSSL) lacks hashlib.scrypt
            u.password_hash = generate_password_hash(
                "test-pass-123", method="pbkdf2:sha256"
            )
            db.session.add(u)
            db.session.commit()
        return u.id


# ── Helpers de payload ────────────────────────────────────────────────────────

def make_comunicacion(
    event_id: str = "evt_comm_001",
    lote_id:  str = "cm_202612_a",
    item_id:  int = 1,
    bandeja:  str = "ggarcia",
    fecha:    str = "2026-12-15",
    email:    str = "test@example.com",
) -> dict:
    return {
        "event_type":    "comunicacion",
        "event_id":      event_id,
        "lote_id":       lote_id,
        "item_id":       item_id,
        "bandeja":       bandeja,
        "fecha_jornada": fecha,
        "email":         email,
        "sector":        "mineria",
        "enviado_en":    "2026-12-15T10:00:00Z",
        "gmail_message_id": f"msg_{event_id}",
    }


def make_rebote(
    event_id: str = "evt_rebote_001",
    lote_id:  str = "cm_202612_a",
    item_id:  int = 2,
    tipo:     str = "hard",
    email:    str = "bad@cfgperu.com",
) -> dict:
    return {
        "event_type":       "rebote",
        "event_id":         event_id,
        "lote_id":          lote_id,
        "item_id":          item_id,
        "rebote_tipo":      tipo,
        "bandeja":          "ggarcia",
        "email":            email,
        "rebote_motivo":    "550 5.1.1 The email account does not exist",
        "rebote_detectado_en": "2026-12-15T11:00:00Z",
    }


def make_respuesta(
    event_id:       str = "evt_resp_001",
    lote_id:        str = "cm_202612_a",
    clasificacion:  str = "respuesta_positiva",
    email:          str = "ceo@empresa.com",
) -> dict:
    return {
        "event_type":          "respuesta",
        "event_id":            event_id,
        "lote_id":             lote_id,
        "clasificacion":       clasificacion,
        "bandeja_receptora":   "ggarcia",
        "item_id":             3,
        "jornada_id":          10,
        "correlacion_metodo":  "gmail_message_id",
        "email":               email,
        "recibido_at":         "2026-12-15T12:00:00Z",
    }


def make_retiro(
    event_id: str = "evt_retiro_001",
    lote_id:  str = "cm_202612_a",
    item_id:  int = 4,
    email:    str = "unsub@empresa.com",
) -> dict:
    return {
        "event_type":   "retiro",
        "event_id":     event_id,
        "lote_id":      lote_id,
        "item_id":      item_id,
        "motivo":       "baja_voluntaria",
        "email":        email,
        "registrado_en": "2026-12-15T13:00:00Z",
    }


def make_estado_lote(
    event_id: str = "evt_estado_001",
    lote_id:  str = "cm_202612_a",
    estado:   str = "en_progreso",
) -> dict:
    return {
        "event_type":    "estado_lote",
        "event_id":      event_id,
        "lote_id":       lote_id,
        "estado":        estado,
        "total_items":   300,
        "total_jornadas": 2,
        "evaluado_en":   "2026-12-15T14:00:00Z",
        "fecha_inicio":  "2026-12-01",
        "fecha_fin":     None,
        "resumen": {
            "enviados":              150,
            "rebotes_hard":          5,
            "rebotes_soft":          2,
            "respuestas_positivas":  3,
            "no_contactar":          1,
            "tasa_entrega_pct":      95.3,
            "tasa_respuesta_pct":    2.0,
        },
    }
