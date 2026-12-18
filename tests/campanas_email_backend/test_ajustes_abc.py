"""
Tests de los ajustes A/B/C — commit db742c69.

ABC-A1  emails_programados=null en /metricas cuando no hay CampanaLote para el mes actual
ABC-A2  emails_programados=N   en /metricas cuando sí hay CampanaLote con worker_total_elegibles
ABC-B1  jornadas_completadas=0 cuando el día tiene envíos pero < _EMAILS_POR_JORNADA (75)
ABC-B2  jornadas_completadas=1 cuando el día tiene envíos >= _EMAILS_POR_JORNADA (75)
ABC-B3  jornadas_completadas no incluye días sin ningún envío (sin_datos ≠ completada)
ABC-C1  sync estado='sin_datos' cuando no hay CampanaSyncMeta con ultimo_evento_at
ABC-C2  sync estado='activo'     cuando ultimo_evento_at es reciente (< 45 min)
ABC-C3  sync estado='observacion' cuando ultimo_evento_at > 1440 min  + alerta presente
ABC-C4  sync NO genera alerta     cuando ultimo_evento_at está entre 150-1440 min (ausencia ≠ caída)
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

# ── Fixtures propias (scope=function para aislamiento total) ──────────────────

for _m in (
    "cloudinary", "cloudinary.uploader", "cloudinary.api",
    "cloudinary.exceptions", "cloudinary.utils",
    "eventlet", "eventlet.green", "eventlet.hubs",
    "flask_socketio",
):
    sys.modules.setdefault(_m, __import__("unittest.mock", fromlist=["MagicMock"]).MagicMock())

os.environ.setdefault("DATABASE_URL",         "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY",           "test-abc-secret")
os.environ.setdefault("WTF_CSRF_SECRET_KEY",  "test-abc-csrf")
os.environ.setdefault("SYNC_SECRET",          "test-sync-secret-abc123")
os.environ.setdefault("ANTHROPIC_API_KEY",    "")
os.environ.setdefault("CLOUDINARY_URL",       "")
os.environ.setdefault("TWILIO_ACCOUNT_SID",   "")
os.environ.setdefault("TWILIO_AUTH_TOKEN",    "")
os.environ.setdefault("TWILIO_PHONE_NUMBER",  "")

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


@pytest.fixture()
def _fapp():
    """App Flask con SQLite :memory: fresca por test (function scope)."""
    from app import create_app
    from app.extensions import db as _db

    _app = create_app({
        "TESTING":                    True,
        "SQLALCHEMY_DATABASE_URI":    "sqlite:///:memory:",
        "WTF_CSRF_ENABLED":           False,
        "SECRET_KEY":                 "test-abc-secret",
        "SYNC_SECRET":                "test-sync-secret-abc123",
        "LOGIN_DISABLED":             False,
        "CC_WRITE_ENABLED":           True,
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
    """Crea usuario Master y abre sesión."""
    from app.extensions import db
    from app.models.user import User
    from werkzeug.security import generate_password_hash

    with _fapp.app_context():
        u = User(username="abc_master", email="abc@test.com",
                 dni="11111111", role="Master")
        u.password_hash = generate_password_hash("pass", method="pbkdf2:sha256")
        db.session.add(u)
        db.session.commit()
        uid = u.id

    with _client.session_transaction() as sess:
        sess["_user_id"] = str(uid)
        sess["_fresh"]   = True

    return _client


# ── Helpers ───────────────────────────────────────────────────────────────────

_INGEST_HEADERS = {
    "Authorization": "Bearer test-sync-secret-abc123",
    "Content-Type":  "application/json",
}
_EMAILS_POR_JORNADA = int(os.environ.get("CAMPANA_EMAILS_POR_JORNADA", "75"))


def _ingest_comms(client, lote_id: str, fecha_jornada: str, n: int, start_id: int = 1):
    """Ingesta N comunicaciones en el lote/fecha dados."""
    eventos = []
    for i in range(n):
        eventos.append({
            "event_type":       "comunicacion",
            "event_id":         f"abc_c_{lote_id}_{fecha_jornada}_{start_id + i}",
            "lote_id":          lote_id,
            "item_id":          start_id + i,
            "fecha_jornada":    fecha_jornada,
            "bandeja":          "ggarcia",
            "email":            f"test{start_id+i}@empresa{start_id+i}.com",
            "sector":           "comercio",
            "enviado_en":       f"{fecha_jornada}T10:00:00Z",
            "gmail_message_id": f"msg_abc_{start_id+i}",
        })
    r = client.post(
        "/api/sync/campana/eventos",
        data=json.dumps({"eventos": eventos}),
        headers=_INGEST_HEADERS,
    )
    assert r.status_code == 200, f"Ingest failed: {r.get_json()}"


# ── ABC-A: emails_programados ──────────────────────────────────────────────────

def test_ABC_A1_programados_null_sin_lote_mensual(_auth):
    """
    Sin ningún CampanaLote para el mes actual, emails_programados debe ser null.
    Evita mostrar '0 de 0 programados' (engañoso) o porcentajes sin sentido.
    """
    r = _auth.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["emails_programados"] is None, (
        f"emails_programados debe ser null sin plan, got {d['emails_programados']!r}"
    )
    assert d["emails_pendientes"] is None, (
        f"emails_pendientes debe ser null sin plan, got {d['emails_pendientes']!r}"
    )


def test_ABC_A2_programados_presente_con_lote_mensual(_fapp, _auth):
    """
    Con un CampanaLote mensual (anio_mes= mes actual, worker_total_elegibles=300),
    emails_programados debe ser 300 (no null).
    """
    from datetime import date
    from app.extensions import db
    from app.campanas_email.models import CampanaLote

    now = date.today()
    anio_mes = f"{now.year}-{now.month:02d}"

    with _fapp.app_context():
        lote = CampanaLote(
            lote_id=f"cm_{anio_mes.replace('-', '')}_a",
            anio_mes=anio_mes,
            estado="activo",
            worker_total_elegibles=300,
            worker_total_items=320,
        )
        db.session.add(lote)
        db.session.commit()

    r = _auth.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["emails_programados"] == 300, (
        f"emails_programados debe ser 300, got {d['emails_programados']!r}"
    )


# ── ABC-B: jornadas_completadas ───────────────────────────────────────────────

def test_ABC_B1_jornadas_completadas_no_cuenta_dias_incompletos(_fapp, _auth):
    """
    Un día con 74 envíos (< 75) no cuenta como jornada completada.
    Antes del fix: se contaba cualquier día con > 0 envíos.
    """
    from datetime import date
    today = date.today().isoformat()

    _ingest_comms(_auth, "cm_test_b1", today, n=_EMAILS_POR_JORNADA - 1, start_id=1000)

    r = _auth.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["jornadas_completadas"] == 0, (
        f"74 envíos < 75 → jornadas_completadas debe ser 0, got {d['jornadas_completadas']}"
    )
    # Pero sí hay actividad
    assert d["jornadas_con_actividad"] >= 1


def test_ABC_B2_jornadas_completadas_cuenta_dia_exacto(_fapp, _auth):
    """
    Un día con exactamente 75 envíos cuenta como jornada completada.
    """
    from datetime import date
    today = date.today().isoformat()

    _ingest_comms(_auth, "cm_test_b2", today, n=_EMAILS_POR_JORNADA, start_id=2000)

    r = _auth.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["jornadas_completadas"] >= 1, (
        f"75 envíos = cuota → jornadas_completadas debe ser >=1, got {d['jornadas_completadas']}"
    )


def test_ABC_B3_jornadas_completadas_cero_sin_actividad(_auth):
    """
    Sin ningún envío, jornadas_completadas = 0.
    Un día sin envíos no es una 'jornada completada'.
    """
    r = _auth.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["jornadas_completadas"] == 0, (
        f"Sin envíos → jornadas_completadas debe ser 0, got {d['jornadas_completadas']}"
    )


# ── ABC-C: estado del worker / sincronización ─────────────────────────────────

def _set_sync_meta(_fapp, minutes_ago):
    """Crea o actualiza la fila global de CampanaSyncMeta."""
    from app.extensions import db
    from app.campanas_email.models import CampanaSyncMeta

    with _fapp.app_context():
        meta = db.session.query(CampanaSyncMeta).filter_by(lote_id=None).first()
        if meta is None:
            meta = CampanaSyncMeta(lote_id=None, eventos_recibidos=1, eventos_procesados=1)
            db.session.add(meta)
        if minutes_ago is None:
            meta.ultimo_evento_at = None
        else:
            meta.ultimo_evento_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        db.session.commit()


def test_ABC_C1_sync_sin_datos_sin_registro(_auth):
    """
    Sin ningún CampanaSyncMeta, el estado de sincronización debe ser 'sin_datos'.
    Ausencia de historial ≠ worker caído.
    """
    r = _auth.get("/api/campanas/salud")
    assert r.status_code == 200
    d = r.get_json()
    sync_svc = next((s for s in d["servicios"] if s["nombre"] == "Sincronización"), None)
    assert sync_svc is not None
    assert sync_svc["estado"] == "sin_datos", (
        f"Sin historial → estado debe ser 'sin_datos', got {sync_svc['estado']!r}"
    )
    assert sync_svc["alerta"] is None, "Sin historial → no debe haber alerta"


def test_ABC_C2_sync_activo_reciente(_fapp, _auth):
    """
    Último evento hace 20 min → estado='activo', sin alerta.
    """
    _set_sync_meta(_fapp, minutes_ago=20)

    r = _auth.get("/api/campanas/salud")
    assert r.status_code == 200
    d = r.get_json()
    sync_svc = next(s for s in d["servicios"] if s["nombre"] == "Sincronización")
    assert sync_svc["estado"] == "activo", (
        f"20 min → estado debe ser 'activo', got {sync_svc['estado']!r}"
    )
    assert sync_svc["alerta"] is None, "20 min → no debe haber alerta"


def test_ABC_C3_sync_observacion_y_alerta_tras_24h(_fapp, _auth):
    """
    Último evento hace 1500 min (25h) → estado='observacion' + alerta activa.
    El worker lleva >24h sin señal: posiblemente detenido.
    """
    _set_sync_meta(_fapp, minutes_ago=1500)

    r = _auth.get("/api/campanas/salud")
    assert r.status_code == 200
    d = r.get_json()
    sync_svc = next(s for s in d["servicios"] if s["nombre"] == "Sincronización")
    assert sync_svc["estado"] == "observacion", (
        f"1500 min → estado debe ser 'observacion', got {sync_svc['estado']!r}"
    )
    assert sync_svc["alerta"] is not None, (
        "1500 min → debe haber alerta de worker sin señal"
    )
    assert "24h" in sync_svc["alerta"] or "señal" in sync_svc["alerta"], (
        f"Alerta debe mencionar '24h' o 'señal': {sync_svc['alerta']!r}"
    )


def test_ABC_C4_sync_no_alerta_entre_150_y_1440_min(_fapp, _auth):
    """
    Último evento hace 150 min (< 24h) → NO debe generarse alerta.
    Ajuste C: umbral de alerta es 1440 min (antes era 120 → false alarm).
    """
    _set_sync_meta(_fapp, minutes_ago=150)

    r = _auth.get("/api/campanas/salud")
    assert r.status_code == 200
    d = r.get_json()
    sync_svc = next(s for s in d["servicios"] if s["nombre"] == "Sincronización")
    # Estado puede ser 'observacion' (> 120 min) pero sin alerta
    assert sync_svc["alerta"] is None, (
        f"150 min < 1440 → no debe haber alerta, got {sync_svc['alerta']!r}"
    )
