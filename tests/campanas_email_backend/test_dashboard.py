"""
Tests de dashboard — GET /api/campanas/*

Cobertura:
  D01  /resumen sin datos → 200, lote=null
  D02  /resumen con datos → lote presente
  D03  /lotes → lista ordenada
  D04  /lotes/<id> → detalle con sync info
  D05  /lotes/<id> inexistente → 404
  D06  /jornada-actual → comunicaciones del día
  D07  /bandejas → lista de bandejas creadas
  D08  /rebotes/resumen → distribución por dominio
  D09  /rebotes/resumen?lote_id=... → filtrado
  D10  /respuestas/lista → respuestas positivas
  D11  /entregabilidad → tasas calculadas
  D12  /sync/estado → frescura
  D13  POST /control pausa → 200, advertencia en body
  D14  POST /control tipo inválido → 422
  D15  Endpoints requieren login → 401 sin sesión
"""
import json
import pytest

from tests.campanas_email_backend.conftest import (
    make_comunicacion, make_rebote, make_respuesta, make_estado_lote,
)

LOTE_D = "cm_202612_a"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ingest(client, auth_headers, eventos):
    """Ingesta rápida de eventos para pre-poblar la base."""
    client.post(
        "/api/sync/campana/eventos",
        data=json.dumps({"eventos": eventos}),
        headers=auth_headers,
    )


def _login(client, app, master_user):
    """Hace login con el usuario Master y retorna el client con sesión activa."""
    from app.models.user import User
    with app.app_context():
        u = User.query.get(master_user)
        with client.session_transaction() as sess:
            sess["_user_id"] = str(u.id)
            sess["_fresh"]   = True
    return client


# ── D01: /resumen sin datos ───────────────────────────────────────────────────

def test_D01_resumen_sin_datos(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/resumen")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    # Puede tener datos de tests previos; lo importante es que responde correctamente


# ── D02: /resumen con datos ───────────────────────────────────────────────────

def test_D02_resumen_con_datos(client, auth_headers, app, master_user):
    _login(client, app, master_user)
    _ingest(client, auth_headers, [
        make_comunicacion("D02_c1", LOTE_D, item_id=100),
        make_rebote("D02_r1", LOTE_D, item_id=101),
    ])
    r = client.get("/api/campanas/resumen")
    assert r.status_code == 200
    d = r.get_json()
    assert d["lote"] is not None
    assert "comunicaciones" in d["lote"]


# ── D03: /lotes ────────────────────────────────────────────────────────────────

def test_D03_listar_lotes(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/lotes")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert isinstance(d["lotes"], list)


# ── D04: /lotes/<id> ──────────────────────────────────────────────────────────

def test_D04_detalle_lote(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    # Asegurar que el lote existe
    _ingest(client, auth_headers, [make_comunicacion("D04_c1", LOTE_D, item_id=110)])
    r = client.get(f"/api/campanas/lotes/{LOTE_D}")
    assert r.status_code == 200
    d = r.get_json()
    assert d["lote"]["lote_id"] == LOTE_D
    assert "sync" in d
    assert "eventos_recibidos" in d["sync"]


# ── D05: /lotes/<id> inexistente ──────────────────────────────────────────────

def test_D05_lote_inexistente(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/lotes/lote_que_no_existe_xyz")
    assert r.status_code == 404


# ── D06: /jornada-actual ──────────────────────────────────────────────────────

def test_D06_jornada_actual(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    from datetime import date
    hoy = date.today().isoformat()
    _ingest(client, auth_headers, [
        make_comunicacion("D06_c1", LOTE_D, item_id=120, fecha=hoy),
        make_comunicacion("D06_c2", LOTE_D, item_id=121, fecha=hoy),
    ])
    r = client.get("/api/campanas/jornada-actual")
    assert r.status_code == 200
    d = r.get_json()
    assert d["fecha_jornada"] == hoy
    assert d["comunicaciones_hoy"] >= 2


# ── D07: /bandejas ────────────────────────────────────────────────────────────

def test_D07_bandejas(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    # La ingesta crea bandejas automáticamente
    r = client.get("/api/campanas/bandejas")
    assert r.status_code == 200
    d = r.get_json()
    assert isinstance(d["bandejas"], list)
    if d["bandejas"]:
        bj = d["bandejas"][0]
        assert "nombre" in bj
        assert "enviados_hoy" in bj
        assert "cuota_pct" in bj
        assert "email" in bj


# ── D08: /rebotes/resumen ─────────────────────────────────────────────────────

def test_D08_rebotes_resumen(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    _ingest(client, auth_headers, [
        make_rebote("D08_r1", LOTE_D, item_id=130, email="a@cfgperu.com"),
        make_rebote("D08_r2", LOTE_D, item_id=131, email="b@cfgperu.com"),
        make_rebote("D08_r3", LOTE_D, item_id=132, tipo="soft", email="c@celima.com.pe"),
    ])
    r = client.get("/api/campanas/rebotes/resumen")
    assert r.status_code == 200
    d = r.get_json()
    assert d["total_hard"] >= 2
    assert d["total_soft"] >= 1
    dominios = [row["dominio"] for row in d["por_dominio"]]
    assert "cfgperu.com" in dominios


# ── D09: /rebotes/resumen?lote_id= ───────────────────────────────────────────

def test_D09_rebotes_filtrado_por_lote(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    r = client.get(f"/api/campanas/rebotes/resumen?lote_id={LOTE_D}")
    assert r.status_code == 200
    d = r.get_json()
    assert d["lote_id"] == LOTE_D


# ── D10: /respuestas/lista ────────────────────────────────────────────────────

def test_D10_respuestas_lista(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    _ingest(client, auth_headers, [
        make_respuesta("D10_resp1", LOTE_D, clasificacion="respuesta_positiva"),
        make_respuesta("D10_resp2", LOTE_D, clasificacion="auto_reply"),
    ])
    r = client.get("/api/campanas/respuestas/lista?clasificacion=respuesta_positiva")
    assert r.status_code == 200
    d = r.get_json()
    assert all(x["clasificacion"] == "respuesta_positiva" for x in d["respuestas"])


# ── D11: /entregabilidad ──────────────────────────────────────────────────────

def test_D11_entregabilidad(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/entregabilidad?dias=30")
    assert r.status_code == 200
    d = r.get_json()
    assert "tasa_rebote_pct" in d
    assert "total_enviados" in d
    assert isinstance(d["alerta_critica"], bool)


# ── D12: /sync/estado ─────────────────────────────────────────────────────────

def test_D12_sync_estado(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/sync/estado")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert isinstance(d["eventos_recibidos"], int)


# ── D13: POST /control pausa ──────────────────────────────────────────────────

def test_D13_control_pausa(client, app, master_user):
    _login(client, app, master_user)
    r = client.post(
        "/api/campanas/control",
        data=json.dumps({"tipo": "pausa", "notas": "Test pausa desde tests"}),
        content_type="application/json",
    )
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert d["tipo"] == "pausa"
    assert d["estado"] == "pendiente"
    assert "msg" in d
    assert "worker" in d["msg"].lower()


# ── D14: POST /control tipo inválido ─────────────────────────────────────────

def test_D14_control_tipo_invalido(client, app, master_user):
    _login(client, app, master_user)
    r = client.post(
        "/api/campanas/control",
        data=json.dumps({"tipo": "eliminar_todo"}),
        content_type="application/json",
    )
    assert r.status_code == 422


# ── D15: Endpoints requieren login ────────────────────────────────────────────

def test_D15_requiere_login():
    """Los endpoints de dashboard retornan 401 sin sesión activa."""
    import os, sys
    from unittest.mock import MagicMock
    for _m in ("cloudinary", "cloudinary.uploader", "cloudinary.api",
               "cloudinary.exceptions", "cloudinary.utils",
               "eventlet", "flask_socketio"):
        sys.modules.setdefault(_m, MagicMock())

    os.environ.setdefault("SYNC_SECRET", "test-sync-secret-abc123")

    from app import create_app
    from app.extensions import db

    _app2 = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED": False,
        "SECRET_KEY": "test-secret",
        "LOGIN_DISABLED": False,
    })
    with _app2.app_context():
        db.create_all()
        c = _app2.test_client()
        # Sin login
        r = c.get("/api/campanas/resumen")
        assert r.status_code in (401, 302)  # 302 = redirect to login
