"""
Tests de los 11 endpoints nuevos del dashboard — fase 14C.

Cobertura:
  N01  GET  /status           → estructura hoy, bandejas, tipo_cambio
  N02  GET  /metricas         → mes_label, jornadas, emails, concentración
  N03  GET  /calendario       → días del mes, feriados peruanos dic-2026
  N04  GET  /concentracion    → mes, semana, umbrales
  N05  GET  /config           → bloques, tc_fuente, emails_por_jornada
  N06  GET  /salud            → servicios, log_eventos
  N07  GET  /alertas          → lista (puede estar vacía)
  N08  GET  /prospectos       → lista paginada con meta
  N09  GET  /prospectos/<id>  → 404 para id inexistente
  N10  POST /pausa            → orden tipo=pausa, estado=pendiente
  N11  POST /reanudar         → orden tipo=reanudacion, estado=pendiente
  N12  Autenticación          → 401/302 sin sesión para todos los nuevos endpoints
"""
import json
import pytest

from tests.campanas_email_backend.conftest import make_comunicacion, make_rebote


LOTE_N = "cm_202612_b"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _login(client, app, master_user):
    from app.models.user import User
    with app.app_context():
        u = User.query.get(master_user)
        with client.session_transaction() as sess:
            sess["_user_id"] = str(u.id)
            sess["_fresh"]   = True
    return client


def _ingest(client, auth_headers, eventos):
    client.post(
        "/api/sync/campana/eventos",
        data=json.dumps({"eventos": eventos}),
        headers=auth_headers,
    )


# ── N01: /status ──────────────────────────────────────────────────────────────

def test_N01_status(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/status")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True

    hoy = d["hoy"]
    assert "fecha" in hoy
    assert "bloques_completados" in hoy
    assert "bloques_totales" in hoy
    assert isinstance(hoy["bloques_horarios"], list)
    assert len(hoy["bloques_horarios"]) == 4
    assert "programados_hoy" in hoy
    assert "aceptados_hoy" in hoy
    assert "rebotados_hoy" in hoy

    assert "config" in d
    assert "lote_activo" in d["config"]

    assert isinstance(d["bandejas"], list)
    if d["bandejas"]:
        bj = d["bandejas"][0]
        assert "email" in bj
        assert "cuota_pct" in bj
        assert "cuota_max" in bj

    assert "campaign_paused" in d
    assert isinstance(d["campaign_paused"], bool)
    assert "tipo_cambio" in d
    assert "compra" in d["tipo_cambio"]
    assert "vigente" in d["tipo_cambio"]


def test_N01b_programados_invariant(client, app, master_user):
    """programados_jornada es el plan configurado; pendientes = max(0, plan - realizados)."""
    _login(client, app, master_user)
    r = client.get("/api/campanas/status")
    assert r.status_code == 200
    hoy = r.get_json()["hoy"]
    pj = hoy["programados_jornada"]
    rh = hoy["realizados_hoy"]
    ph = hoy["pendientes_hoy"]
    # El plan debe ser positivo (constante configurada)
    assert pj > 0, "programados_jornada debe ser > 0 (plan configurado, no proyección)"
    # Invariante: pendientes = plan - realizados (no negativo)
    assert ph == max(0, pj - rh), (
        f"pendientes={ph} ≠ max(0, {pj}-{rh})={max(0,pj-rh)} — verificar fórmula"
    )
    # Con 0 realizados: programados debe ser el plan completo (default 75 = 25/bandeja × 3)
    if rh == 0:
        assert pj >= 75, "sin datos: programados_jornada debe ser ≥ 75 (_EMAILS_POR_JORNADA)"


# ── N02: /metricas ────────────────────────────────────────────────────────────

def test_N02_metricas(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    _ingest(client, auth_headers, [
        make_comunicacion("N02_c1", LOTE_N, item_id=200),
        make_comunicacion("N02_c2", LOTE_N, item_id=201),
    ])
    r = client.get("/api/campanas/metricas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True

    assert "mes_label" in d
    assert isinstance(d["mes_label"], str)
    assert "jornadas_completadas" in d
    assert "jornadas_totales" in d
    assert isinstance(d["jornadas_totales"], int)
    assert d["jornadas_totales"] > 0
    assert "emails_enviados" in d
    assert "emails_rebotados" in d
    assert "concentracion_top3_pct" in d
    assert "empresas_objetivo" in d
    assert d["respondidos_disponible"] is True


# ── N03: /calendario ──────────────────────────────────────────────────────────

def test_N03_calendario_diciembre_2026(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/calendario?anio=2026&mes=12")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    # /calendario retorna mes como nombre en español ("Diciembre"), no entero
    assert d["anio"] == 2026
    assert isinstance(d["mes"], str)  # "Diciembre"

    dias = d["dias"]
    assert isinstance(dias, list)
    assert len(dias) == 31  # diciembre tiene 31 días

    # Dec 8 y 9 deben ser feriados (Inmaculada + Ayacucho)
    dias_map = {dia["d"]: dia for dia in dias}
    assert dias_map[8]["holiday"] is not None, "Dec 8 debe ser feriado"
    assert dias_map[9]["holiday"] is not None, "Dec 9 debe ser feriado"
    assert dias_map[25]["holiday"] is not None, "Dec 25 debe ser feriado"

    # Dec 1 (martes) no es feriado
    assert dias_map[1]["holiday"] is None

    # Días hábiles: diciembre 2026 tiene 20
    dias_habiles = [dia for dia in dias if not dia.get("weekend") and not dia.get("holiday")]
    assert len(dias_habiles) == 20, f"Esperados 20 días hábiles, got {len(dias_habiles)}"

    # Verificar alternación A/B — primer día hábil (1) = A
    assert dias_map[1]["lote"] == "A", "Dec 1 (hábil #1) debe ser Lote A"
    assert dias_map[2]["lote"] == "B", "Dec 2 (hábil #2) debe ser Lote B"
    assert dias_map[3]["lote"] == "A", "Dec 3 (hábil #3) debe ser Lote A"
    assert dias_map[4]["lote"] == "B", "Dec 4 (hábil #4) debe ser Lote B"
    # Dec 5 (sábado) → no hábil
    assert dias_map[5].get("weekend") is True
    # Dec 7 (lunes) → hábil #5 → A
    assert dias_map[7]["lote"] == "A", "Dec 7 (hábil #5) debe ser Lote A"

    assert "jornadas_totales" in d
    assert d["jornadas_totales"] == 20


def test_N03_calendario_mes_actual(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/calendario")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert isinstance(d["dias"], list)
    assert len(d["dias"]) >= 28


# ── N04: /concentracion ───────────────────────────────────────────────────────

def test_N04_concentracion(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/concentracion")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert "mes" in d
    assert "semana" in d
    assert "umbral_alerta_pct" in d
    assert "umbral_riesgo_pct" in d
    assert d["umbral_alerta_pct"] == 15
    assert d["umbral_riesgo_pct"] == 30

    # El período mes debe tener estructura válida
    mes = d["mes"]
    assert "estado" in mes
    assert "concentracion_top3_pct" in mes


# ── N05: /config ──────────────────────────────────────────────────────────────

def test_N05_config(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/config")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert "bloques" in d
    assert isinstance(d["bloques"], list)
    assert len(d["bloques"]) == 4

    bloque = d["bloques"][0]
    assert "inicio" in bloque
    assert "fin" in bloque
    assert "bandejas" in bloque
    assert "emails_por_bloque" in bloque
    assert isinstance(bloque["bandejas"], list)

    assert "QoriCash" in d["tc_fuente"]  # e.g. "ExchangeRate (precio comercial QoriCash)"
    assert d["tc_vigencia_min"] == 45  # Alineado con worker: TC_FRESHNESS_HOURS=0.75
    assert d["emails_por_jornada"] == 75  # 25/bandeja × 3 bandejas (CAMPANA_EMAILS_POR_JORNADA)
    assert d["total_bloques"] == 4
    assert isinstance(d["jornadas_mes"], int)
    assert d["jornadas_mes"] > 0


# ── N06: /salud ───────────────────────────────────────────────────────────────

def test_N06_salud(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/salud")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert "servicios" in d
    assert isinstance(d["servicios"], list)
    assert len(d["servicios"]) >= 3  # db, worker, tc

    for svc in d["servicios"]:
        assert "nombre" in svc
        assert "estado" in svc
        assert svc["estado"] in ("activo", "advertencia", "alerta", "inactivo", "error",
                                  "sin_datos", "desconocido")

    assert "log" in d
    assert isinstance(d["log"], list)


# ── N07: /alertas ─────────────────────────────────────────────────────────────

def test_N07_alertas(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/alertas")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert isinstance(d["alertas"], list)

    for alerta in d["alertas"]:
        assert "titulo" in alerta
        assert "nivel" in alerta
        assert alerta["nivel"] in ("warn", "error", "info")


def test_N07_alertas_pausa_activa(client, app, master_user):
    """Verifica que se genera alerta cuando campaign está pausada."""
    _login(client, app, master_user)

    # Crear orden de pausa
    client.post(
        "/api/campanas/control",
        data=json.dumps({"tipo": "pausa", "notas": "test alerta"}),
        content_type="application/json",
    )
    # Simular que worker confirmó la pausa
    from app.campanas_email.services import get_sync_meta
    with app.app_context():
        meta = get_sync_meta(None)
        meta.worker_pause_mode = True
        from app.extensions import db
        db.session.commit()

    r = client.get("/api/campanas/alertas")
    d = r.get_json()
    titulos = [a["titulo"] for a in d["alertas"]]
    assert any("pausa" in t.lower() for t in titulos), f"Esperada alerta pausa, got {titulos}"

    # Limpiar: restaurar pause_mode=False
    with app.app_context():
        meta = get_sync_meta(None)
        meta.worker_pause_mode = False
        from app.extensions import db
        db.session.commit()


# ── N08: /prospectos ──────────────────────────────────────────────────────────

def test_N08_prospectos_lista(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    _ingest(client, auth_headers, [
        make_comunicacion("N08_c1", LOTE_N, item_id=210),
        make_comunicacion("N08_c2", LOTE_N, item_id=211),
        make_comunicacion("N08_c3", LOTE_N, item_id=212),
    ])
    r = client.get("/api/campanas/prospectos?page=1&per_page=50")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    # El endpoint usa "items" como clave de la lista paginada
    assert "items" in d
    assert isinstance(d["items"], list)
    assert "total" in d
    assert "page" in d
    assert "total_pages" in d


def test_N08_prospectos_filtros(client, app, master_user):
    _login(client, app, master_user)
    # Filtro por lote
    r = client.get(f"/api/campanas/prospectos?lote_id={LOTE_N}")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert "items" in d

    # Filtro por bandeja
    r2 = client.get("/api/campanas/prospectos?bandeja=ggarcia")
    assert r2.status_code == 200


# ── N09: /prospectos/<id> ─────────────────────────────────────────────────────

def test_N09_prospecto_inexistente(client, app, master_user):
    _login(client, app, master_user)
    r = client.get("/api/campanas/prospectos/999999")
    assert r.status_code == 404


def test_N09_prospecto_existente(client, app, master_user, auth_headers):
    _login(client, app, master_user)
    _ingest(client, auth_headers, [
        make_comunicacion("N09_c1", LOTE_N, item_id=220),
    ])
    r = client.get("/api/campanas/prospectos?lote_id=" + LOTE_N)
    d = r.get_json()
    if d.get("items"):
        item_id = d["items"][0]["id"]   # El endpoint usa "id" (= worker_item_id)
        r2 = client.get(f"/api/campanas/prospectos/{item_id}")
        assert r2.status_code == 200
        det = r2.get_json()
        assert det["ok"] is True
        # La respuesta es plana (sin clave "prospecto"), incluye "id"
        assert "id" in det
        assert det["id"] == item_id


# ── N10: POST /pausa ──────────────────────────────────────────────────────────

def test_N10_pausa(client, app, master_user):
    _login(client, app, master_user)
    r = client.post("/api/campanas/pausa", content_type="application/json")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert d["tipo"] == "pausa"
    assert d["estado"] == "pendiente"
    assert "id" in d


def test_N10_pausa_genera_orden_en_db(client, app, master_user):
    """Verifica que la orden de pausa queda almacenada con tipo correcto."""
    _login(client, app, master_user)
    r = client.post("/api/campanas/pausa", content_type="application/json")
    orden_id = r.get_json()["id"]

    # Confirmar a través del endpoint de worker
    auth_hdr = {"Authorization": "Bearer test-sync-secret-abc123",
                "Content-Type": "application/json"}
    r2 = client.get("/api/sync/campana/control/pendiente", headers=auth_hdr)
    orden = r2.get_json()["orden"]
    # La orden más reciente pendiente debe ser pausa o reanudacion
    assert orden is not None
    assert orden["tipo"] in ("pausa", "reanudacion")


# ── N11: POST /reanudar ───────────────────────────────────────────────────────

def test_N11_reanudar(client, app, master_user):
    _login(client, app, master_user)
    r = client.post("/api/campanas/reanudar", content_type="application/json")
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert d["tipo"] == "reanudacion"
    assert d["estado"] == "pendiente"
    assert "id" in d


# ── N12: Autenticación requerida ──────────────────────────────────────────────

def test_N12_sin_sesion_nuevos_endpoints():
    """Todos los endpoints nuevos deben rechazar peticiones sin sesión."""
    import os, sys
    from unittest.mock import MagicMock
    for _m in ("cloudinary", "cloudinary.uploader", "cloudinary.api",
               "cloudinary.exceptions", "cloudinary.utils",
               "eventlet", "flask_socketio"):
        sys.modules.setdefault(_m, MagicMock())

    os.environ.setdefault("SYNC_SECRET", "test-sync-secret-abc123")

    from app import create_app
    from app.extensions import db

    _app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED": False,
        "SECRET_KEY": "test-secret",
        "LOGIN_DISABLED": False,
    })
    with _app.app_context():
        db.create_all()
        c = _app.test_client()
        endpoints = [
            ("GET",  "/api/campanas/status"),
            ("GET",  "/api/campanas/metricas"),
            ("GET",  "/api/campanas/calendario"),
            ("GET",  "/api/campanas/concentracion"),
            ("GET",  "/api/campanas/config"),
            ("GET",  "/api/campanas/salud"),
            ("GET",  "/api/campanas/alertas"),
            ("GET",  "/api/campanas/prospectos"),
            ("GET",  "/api/campanas/prospectos/1"),
            ("POST", "/api/campanas/pausa"),
            ("POST", "/api/campanas/reanudar"),
        ]
        for method, path in endpoints:
            if method == "GET":
                r = c.get(path)
            else:
                r = c.post(path, content_type="application/json")
            assert r.status_code in (401, 302), (
                f"{method} {path} devolvió {r.status_code}, esperado 401 o 302"
            )
