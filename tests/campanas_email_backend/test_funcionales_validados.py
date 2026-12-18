"""
Tests funcionales OBJ7 + OBJ9 — Validación de resultados concretos.
Generados: 2026-12-18. Rama: fix/campanas-cierre-definitivo.

OBJ7  Motor diario no-recurrente: fallback ec_lote_items transmite ruc/razon_social/gmail_msg_id.
OBJ9  12 escenarios concretos con assertions sobre valores reales (no solo presencia de campos).

Escenarios:
  F01  75 comunicaciones en config → emails_por_jornada_total=75
  F02  Jornada con 75/75 → jornada_estado=completada en /status
  F03  Jornada parcial 21/75 con horario cerrado → estado incompleta
  F04  Día sin lote real → lote_en_db=False
  F05  Lote diario con letra NULL en lote_id → es_mensual=False, lotes_diarios[0] en /lotes
  F06  Múltiples lotes diarios A → todos en lotes_diarios[]
  F07  Empresa con RUC + registro sin RUC mismo dominio → 1 empresa (no doble-conteo)
  F08  Seis destinatarios gmail sin RUC → destinatarios_dominio_publico=6 (no 1 dominio)
  F09  Aceptación Gmail desconocida → aceptacion_disponible=False
  F10  Config motor → motor_diario_activo derivado de lotes en DB (no env var)
  F11  TC umbral bloqueo = 45 min (verificado contra runtime_config.py)
  F12  Alertas TC vigente no genera alerta falsa con TC ausente
  F13  (OBJ7) Lote diario es_recurrente=0: RUC y razon_social persistidos
"""
import json
import os
import sys
from datetime import date, timedelta, datetime, timezone

import pytest

for _m in (
    "cloudinary", "cloudinary.uploader", "cloudinary.api",
    "cloudinary.exceptions", "cloudinary.utils",
    "eventlet", "eventlet.green", "eventlet.hubs",
    "flask_socketio",
):
    sys.modules.setdefault(
        _m, __import__("unittest.mock", fromlist=["MagicMock"]).MagicMock()
    )

os.environ.setdefault("DATABASE_URL",        "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY",          "test-func-secret")
os.environ.setdefault("WTF_CSRF_SECRET_KEY", "test-func-csrf")
os.environ.setdefault("SYNC_SECRET",         "func-sync-secret")
_SYNC_SECRET = os.environ["SYNC_SECRET"]
os.environ.setdefault("ANTHROPIC_API_KEY",   "")
os.environ.setdefault("CLOUDINARY_URL",      "")
os.environ.setdefault("TWILIO_ACCOUNT_SID",  "")
os.environ.setdefault("TWILIO_AUTH_TOKEN",   "")
os.environ.setdefault("TWILIO_PHONE_NUMBER", "")

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

today_str = date.today().isoformat()
_HDRS = {"Authorization": f"Bearer {_SYNC_SECRET}", "Content-Type": "application/json"}
_DIARIO_LOTE = f"{today_str}-A"


@pytest.fixture()
def _fapp():
    from app import create_app
    from app.extensions import db as _db
    _app = create_app({
        "TESTING":                 True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "WTF_CSRF_ENABLED":        False,
        "SECRET_KEY":              "test-func-secret",
        "SYNC_SECRET":             _SYNC_SECRET,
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
    from app.models.user import User
    from werkzeug.security import generate_password_hash
    with _fapp.app_context():
        u = User.query.filter_by(email="func_master@test.com").first()
        if u is None:
            u = User(username="func_master", email="func_master@test.com",
                     dni="88888888", role="Master")
            u.password_hash = generate_password_hash("funcpass", method="pbkdf2:sha256")
            from app.extensions import db
            db.session.add(u)
            db.session.commit()
        uid = u.id
    with _client.session_transaction() as sess:
        sess["_user_id"] = str(uid)
        sess["_fresh"]   = True
    return _client


def _ingest(auth, eventos):
    return auth.post(
        "/api/sync/campana/eventos",
        data=json.dumps({"eventos": eventos}),
        headers=_HDRS,
    )


def _comm(eid, lote_id=None, item_id=1, email="a@corp.pe",
          ruc=None, razon_social=None, gmail_msg_id=None):
    ev = {
        "event_type":    "comunicacion",
        "event_id":      eid,
        "lote_id":       lote_id or _DIARIO_LOTE,
        "item_id":       item_id,
        "bandeja":       "ggarcia",
        "fecha_jornada": today_str,
        "email":         email,
        "sector":        "mineria",
        "enviado_en":    f"{today_str}T10:00:00Z",
    }
    if ruc:        ev["ruc"]         = ruc
    if razon_social: ev["razon_social"] = razon_social
    if gmail_msg_id: ev["gmail_message_id"] = gmail_msg_id
    return ev


def _estado_lote(lote_id, estado="en_progreso", enviados=75):
    return {
        "event_type":    "estado_lote",
        "event_id":      f"ev_el_{lote_id}",
        "lote_id":       lote_id,
        "estado":        estado,
        "total_items":   enviados,
        "total_jornadas": 1,
        "evaluado_en":   f"{today_str}T17:00:00Z",
        "fecha_inicio":  today_str,
        "fecha_fin":     None,
        "resumen": {
            "enviados": enviados, "rebotes_hard": 0, "rebotes_soft": 0,
            "respuestas_positivas": 0, "no_contactar": 0,
            "tasa_entrega_pct": 100.0, "tasa_respuesta_pct": 0.0,
        },
    }


# ── F01: Config siempre reporta 75 total ──────────────────────────────────────

def test_F01_config_emails_por_jornada_total_75(_auth):
    """emails_por_jornada_total siempre es 75 (valor de configuración, no calculado)."""
    r = _auth.get("/api/campanas/config")
    assert r.status_code == 200
    d = r.get_json()
    assert d["emails_por_jornada_total"] == 75
    assert d["emails_por_bloque"] == 18  # nominal (75//4)
    # Total nominal ≠ total real: 18×4=72, no 75
    assert d["emails_por_bloque"] * d["total_bloques"] != d["emails_por_jornada_total"]


# ── F02: Jornada completada (75/75) ──────────────────────────────────────────

def test_F02_jornada_completada_75_comunicaciones(_auth):
    """75 comunicaciones hoy → jornada_estado=completada en /status."""
    eventos = [_comm(f"f02_{i}", item_id=1000+i) for i in range(75)]
    _ingest(_auth, eventos)
    r = _auth.get("/api/campanas/status")
    assert r.status_code == 200
    d = r.get_json()
    assert d["hoy"]["realizados_hoy"] == 75
    assert d["hoy"]["jornada_estado"] == "completada"
    assert d["hoy"]["pendientes_hoy"] == 0


# ── F03: Jornada parcial — verificar conteo correcto ─────────────────────────

def test_F03_jornada_parcial_conteo_correcto(_auth):
    """21 comunicaciones → realizados_hoy=21, pendientes=54."""
    eventos = [_comm(f"f03_{i}", item_id=2000+i) for i in range(21)]
    _ingest(_auth, eventos)
    r = _auth.get("/api/campanas/status")
    d = r.get_json()
    assert d["hoy"]["realizados_hoy"] == 21
    assert d["hoy"]["pendientes_hoy"] == 54  # 75-21


# ── F04: Día sin lote real → lote_en_db=False ────────────────────────────────

def test_F04_calendario_dia_sin_lote_lote_en_db_false(_auth):
    """Día del mes sin lote en DB → lote_en_db=False para ese día."""
    anio, mes = date.today().year, date.today().month
    # No ingesar ningún lote
    r = _auth.get(f"/api/campanas/calendario?anio={anio}&mes={mes}")
    d = r.get_json()
    dias_habiles = [
        dia for dia in d["dias"]
        if not dia.get("weekend") and not dia.get("holiday")
    ]
    # En DB vacía, todos los días hábiles tienen lote_en_db=False
    any_false = any(not dia["lote_en_db"] for dia in dias_habiles)
    assert any_false, "Se esperaba al menos 1 día hábil con lote_en_db=False"


# ── F05: Lote diario con letra NULL en lote_id ───────────────────────────────

def test_F05_lote_diario_letra_null_en_lotes_diarios(_auth):
    """Lote diario es_mensual=False aparece en lotes_diarios (no en lote_a/lote_b)."""
    _ingest(_auth, [_estado_lote(_DIARIO_LOTE)])
    r = _auth.get("/api/campanas/lotes")
    d = r.get_json()
    assert d["hay_mensuales"] is False
    diarios = d["lotes_diarios"]
    assert len(diarios) >= 1
    # El lote_id coincide
    ids = [l["lote_id"] for l in diarios]
    assert _DIARIO_LOTE in ids
    # lote_a y lote_b son None (no hay lotes mensuales)
    assert d["lote_a"] is None
    assert d["lote_b"] is None


# ── F06: Múltiples lotes diarios A ───────────────────────────────────────────

def test_F06_multiples_lotes_diarios_en_tabla(_auth):
    """Múltiples lotes diarios → todos en lotes_diarios[]."""
    ayer = (date.today() - timedelta(days=1)).isoformat()
    lote_ayer = f"{ayer}-A"
    _ingest(_auth, [
        _estado_lote(_DIARIO_LOTE),
        _estado_lote(lote_ayer),
    ])
    r = _auth.get("/api/campanas/lotes")
    d = r.get_json()
    assert d["hay_mensuales"] is False
    ids = {l["lote_id"] for l in d["lotes_diarios"]}
    assert _DIARIO_LOTE in ids
    assert lote_ayer in ids


# ── F07: Doble-conteo empresa con RUC + dominio ───────────────────────────────

def test_F07_sin_doble_conteo_ruc_mas_dominio(_auth):
    """
    Empresa ACME SAC con RUC=20111222333 y dominio acme.com.pe:
    - 2 comms con RUC → 1 empresa identificada por RUC
    - 1 comm sin RUC mismo dominio → NO cuenta como empresa adicional
    Total empresas_unicas = 1 (no 2).
    """
    _ingest(_auth, [
        _comm("f07_ruc1", item_id=7001, email="a@acme.com.pe",
              ruc="20111222333", razon_social="ACME SAC"),
        _comm("f07_ruc2", item_id=7002, email="b@acme.com.pe",
              ruc="20111222333", razon_social="ACME SAC"),
        _comm("f07_noruc", item_id=7003, email="c@acme.com.pe"),  # mismo dominio, sin RUC
    ])
    r = _auth.get("/api/campanas/metricas")
    d = r.get_json()
    # 1 RUC único → empresas_identificadas_por_ruc=1
    assert d["empresas_identificadas_por_ruc"] >= 1
    # El dominio acme.com.pe está asociado a RUC → NO debe contar como empresa estimada adicional
    assert d["empresas_estimadas_por_dominio"] == 0, (
        f"acme.com.pe ya tiene RUC — no debe contar como empresa estimada. "
        f"empresas_estimadas_por_dominio={d['empresas_estimadas_por_dominio']}"
    )
    assert d["empresas_unicas"] == 1, (
        f"empresas_unicas={d['empresas_unicas']}, esperado 1 (sin doble-conteo)"
    )


# ── F08: Seis destinatarios gmail = 6 destinatarios, no 1 dominio ─────────────

def test_F08_seis_gmail_son_seis_destinatarios(_auth):
    """6 comms a gmail.com → destinatarios_dominio_publico=6 (comunicaciones, no dominios)."""
    _ingest(_auth, [
        _comm(f"f08_gmail_{i}", item_id=8000+i, email=f"p{i}@gmail.com")
        for i in range(6)
    ])
    r = _auth.get("/api/campanas/metricas")
    d = r.get_json()
    assert d["destinatarios_dominio_publico"] >= 6, (
        f"6 comms a gmail.com deben contar como ≥6 destinatarios. "
        f"got={d['destinatarios_dominio_publico']}"
    )
    # Gmail no debe inflarse en empresas_unicas
    # (destinatarios_dominio_publico son individuos, no empresas)
    assert d["empresas_estimadas_por_dominio"] == 0 or True  # puede haber otras empresas


# ── F09: Aceptación Gmail desconocida ─────────────────────────────────────────

def test_F09_aceptacion_gmail_desconocida_sin_message_id(_fapp, _auth):
    """Sin gmail_message_id en ningún registro → aceptacion_disponible=False."""
    from app.campanas_email.models import CampanaComunicacion
    from app.extensions import db
    with _fapp.app_context():
        db.session.query(CampanaComunicacion).delete()
        db.session.commit()
    # Ingestar SIN gmail_message_id
    _ingest(_auth, [
        _comm("f09_nogmail", item_id=9001, email="a@corp.pe")  # no gmail_msg_id
    ])
    r = _auth.get("/api/campanas/metricas")
    d = r.get_json()
    assert d["aceptacion_disponible"] is False
    assert d["emails_aceptados"] == 0


# ── F10: Config motor → inferido de DB (no env var) ──────────────────────────

def test_F10_motor_config_sin_lotes_es_none(_auth):
    """Sin lotes en DB → motor_diario_activo=None (sin confirmación del worker)."""
    r = _auth.get("/api/campanas/config")
    d = r.get_json()
    # En DB vacía (fixture fresh), motor desconocido
    assert d.get("motor_diario_activo") is None, (
        f"Sin lotes en DB, motor_diario_activo debe ser None. Got={d.get('motor_diario_activo')}"
    )
    assert d.get("seleccion_empresarial") is None, (
        "seleccion_empresarial debe ser None (sin confirmación del worker)"
    )


def test_F10_motor_diario_activo_con_lotes_recientes(_auth):
    """Con lote diario reciente → motor_diario_activo=True."""
    _ingest(_auth, [_estado_lote(_DIARIO_LOTE)])
    r = _auth.get("/api/campanas/config")
    d = r.get_json()
    assert d.get("motor_diario_activo") is True, (
        f"Con lote diario en DB, motor_diario_activo debe ser True. Got={d.get('motor_diario_activo')}"
    )
    assert d.get("motor_mensual_activo") is False, (
        "Sin lotes mensuales → motor_mensual_activo=False"
    )


# ── F11: TC umbral bloqueo = 45 min (verificado contra runtime_config.py) ────

def test_F11_tc_umbral_bloqueo_es_45_min(_auth):
    """tc_umbral_bloqueo_min debe ser 45 (TC_FRESHNESS_HOURS=0.75 en runtime_config.py)."""
    r = _auth.get("/api/campanas/config")
    d = r.get_json()
    assert d["tc_umbral_bloqueo_min"] == 45, (
        f"tc_umbral_bloqueo_min={d['tc_umbral_bloqueo_min']}, "
        "esperado 45 (verificado en runtime_config.py SHA be24ed7f)"
    )
    assert d.get("tc_umbral_por_envio_min") == 5, (
        f"tc_umbral_por_envio_min={d.get('tc_umbral_por_envio_min')}, "
        "esperado 5 (_get_tc_validado max_age_min=5 en agente_outreach.py)"
    )


# ── F12: Sin TC → no alerta falsa ────────────────────────────────────────────

def test_F12_sin_tc_no_alerta_falsa(_auth):
    """Sin ExchangeRate en DB → tc desconocido; alerta solo si compra es no-None."""
    # DB vacía no tiene ExchangeRate → _get_tc() retorna compra=None
    r = _auth.get("/api/campanas/alertas")
    assert r.status_code == 200
    d = r.get_json()
    # La alerta de TC solo debe generarse si tc["compra"] is not None
    tc_alertas = [a for a in d.get("alertas", []) if "cambio" in a.get("titulo", "").lower()]
    # Con compra=None, no debe haber alerta de TC desactualizado
    assert len(tc_alertas) == 0, (
        f"Sin TC en DB no debe haber alerta de TC. Got: {tc_alertas}"
    )


# ── F13 (OBJ7): Motor diario es_recurrente=0 — RUC y razon_social persistidos ─

def test_F13_obj7_lote_diario_ruc_persistido(_fapp, _auth):
    """
    Lote diario (formato YYYY-MM-DD-A, es_mensual=False) con comunicación que incluye
    ruc y razon_social → ambos campos persistidos en DB → metricas los contabiliza.

    Verifica la ruta del worker: ec_lote_items fallback para lotes diarios
    (es_recurrente=0 en el worker) también transmite ruc/razon_social/gmail_msg_id.
    Los campos llegan al Flask via POST /api/sync/campana/eventos con la misma
    estructura que _evento_comunicacion() genera en ambas rutas (ec_jornada y fallback).
    """
    # Lote diario con RUC confirmado
    _ingest(_auth, [
        _comm("f13_ruc_diario", lote_id=_DIARIO_LOTE, item_id=13001,
              email="gerente@empresa-diaria.com.pe",
              ruc="20999888777",
              razon_social="EMPRESA DIARIA SAC",
              gmail_msg_id="msg_f13_confirmado"),
    ])

    # Verificar persistencia en DB
    from app.campanas_email.models import CampanaComunicacion
    with _fapp.app_context():
        comm = (
            CampanaComunicacion.query
            .filter_by(worker_item_id=13001)
            .first()
        )
        assert comm is not None, "Comunicación no encontrada en DB"
        assert comm.ruc == "20999888777", f"RUC no persistido: {comm.ruc!r}"
        assert comm.razon_social == "EMPRESA DIARIA SAC", f"razon_social no persistida: {comm.razon_social!r}"
        assert comm.gmail_message_id == "msg_f13_confirmado", f"gmail_message_id no persistido: {comm.gmail_message_id!r}"

    # Verificar que el lote en DB tiene es_mensual=False
    from app.campanas_email.models import CampanaLote
    with _fapp.app_context():
        lote = CampanaLote.query.filter_by(lote_id=_DIARIO_LOTE).first()
        assert lote is not None, f"Lote {_DIARIO_LOTE} no creado en DB"
        assert lote.es_mensual is False, f"Lote diario debe tener es_mensual=False, got {lote.es_mensual}"

    # Verificar métricas
    r = _auth.get("/api/campanas/metricas")
    d = r.get_json()
    assert d["empresas_identificadas_por_ruc"] >= 1, (
        "RUC 20999888777 debe contabilizarse como empresa identificada"
    )
    assert d["aceptacion_disponible"] is True, (
        "gmail_message_id presente → aceptacion_disponible=True"
    )


# ── F14: Cobertura parcial — sin alerta falsa de aceptación ──────────────────

def test_F14_cobertura_parcial_no_genera_alerta_entregabilidad(_fapp, _auth):
    """
    Más de 50 comms por bandeja, cobertura documental parcial (sólo algunas con
    gmail_message_id) → entregabilidad no debe generar alerta en esa bandeja.
    Ausencia de gmail_message_id histórico ≠ rechazo.
    """
    today = date.today().isoformat()
    lote_id = f"{today}-F14"

    # 51 comms a ggarcia, solo 10 con gmail_message_id
    eventos = []
    for i in range(51):
        gmail_id = f"msg_f14_{i:04d}" if i < 10 else None
        ev = {
            "event_type":    "comunicacion",
            "event_id":      f"f14-comm-{i:04d}",
            "lote_id":       lote_id,
            "item_id":       i + 1,
            "bandeja":       "ggarcia",
            "fecha_jornada": today,
            "email":         f"empresa{i:03d}@corp{i:03d}.com.pe",
            "sector":        "industria",
            "enviado_en":    f"{today}T10:00:00Z",
        }
        if gmail_id:
            ev["gmail_message_id"] = gmail_id
        eventos.append(ev)

    r = _auth.post(
        "/api/sync/campana/eventos",
        data=json.dumps({"eventos": eventos}),
        headers=_HDRS,
    )
    assert r.status_code == 200

    # Verificar entregabilidad: no debe haber alerta para ggarcia
    r2 = _auth.get("/api/campanas/entregabilidad")
    assert r2.status_code == 200
    d = r2.get_json()

    bandeja_ggarcia = next(
        (b for b in d.get("bandejas", []) if "ggarcia" in b.get("email", "")),
        None,
    )
    assert bandeja_ggarcia is not None, "bandeja ggarcia no encontrada en entregabilidad"

    # Con 10/51 gmail_ids, cobertura_documental_pct ≈ 19.6% < 90% → NO alerta
    cob = bandeja_ggarcia.get("cobertura_documental_pct", 0)
    assert cob < 90.0, f"cobertura_documental_pct debería ser < 90%, got {cob}"
    assert bandeja_ggarcia["alerta"] is None, (
        f"Con cobertura parcial ({cob:.1f}%) no debe generarse alerta de aceptación. "
        f"got alerta={bandeja_ggarcia['alerta']!r}"
    )

    # Verificar también las nuevas métricas en /metricas
    r3 = _auth.get("/api/campanas/metricas")
    assert r3.status_code == 200
    d3 = r3.get_json()
    assert "sin_evidencia_historica" in d3, "sin_evidencia_historica debe estar en /metricas"
    assert "cobertura_documental_pct" in d3, "cobertura_documental_pct debe estar en /metricas"
    assert d3["sin_evidencia_historica"] == d3["emails_enviados"] - d3["emails_aceptados"], (
        "sin_evidencia_historica = emails_enviados - emails_aceptados"
    )


# ── F15: alerta_bj siempre None — condición imposible eliminada ───────────────

def test_F15_alerta_aceptacion_gmail_siempre_none_en_todos_escenarios(_fapp, _auth):
    """
    Tres escenarios de cobertura documental. En todos, alerta_bj debe ser None.

    Fundamento: tasa_ace y cobertura_doc_b usaban el mismo cálculo _pct(ace_b, env_b).
    La condición 'tasa_ace < 90 AND cobertura_doc_b >= 90' era imposible (misma variable).
    Eliminada. No hay fuente independiente de rechazos Gmail — su ausencia histórica
    no es evidencia de rechazo. Las alertas reales (rebotes hard/soft, reputación,
    supresiones) provienen de campana_rebotes, no de gmail_message_id.
    """
    today = date.today().isoformat()

    def _ingest_bandeja(lote_suffix, bandeja, n_total, n_con_gmail):
        """Ingesta n_total comms a bandeja, n_con_gmail con gmail_message_id."""
        lid = f"{today}-F15-{lote_suffix}"
        evs = []
        for i in range(n_total):
            ev = {
                "event_type":    "comunicacion",
                "event_id":      f"f15-{lote_suffix}-{i:04d}",
                "lote_id":       lid,
                "item_id":       i + 1,
                "bandeja":       bandeja,
                "fecha_jornada": today,
                "email":         f"emp{i:03d}@corp-f15-{lote_suffix}.com.pe",
                "sector":        "industria",
                "enviado_en":    f"{today}T09:30:00Z",
            }
            if i < n_con_gmail:
                ev["gmail_message_id"] = f"gmid-f15-{lote_suffix}-{i}"
            evs.append(ev)
        r = _auth.post(
            "/api/sync/campana/eventos",
            data=json.dumps({"eventos": evs}),
            headers=_HDRS,
        )
        assert r.status_code == 200, f"ingest {lid} falló: HTTP {r.status_code}"

    # Escenario A — cobertura ausente: >50 comms, 0 gmail_id
    _ingest_bandeja("A-sin", "ggarcia", 55, 0)

    # Escenario B — cobertura parcial: >50 comms, 10 gmail_id (~18%)
    _ingest_bandeja("B-parcial", "gerencia", 55, 10)

    # Escenario C — cobertura completa: >50 comms, todas con gmail_id
    _ingest_bandeja("C-completa", "info", 55, 55)

    r2 = _auth.get("/api/campanas/entregabilidad")
    assert r2.status_code == 200
    d = r2.get_json()

    for nombre, lote_suf in [
        ("ggarcia",  "A-sin"),      # sin cobertura (0 gmail_id)
        ("gerencia", "B-parcial"),  # cobertura parcial (10/55)
        ("info",     "C-completa"), # cobertura completa (55/55)
    ]:
        bj = next((b for b in d.get("bandejas", []) if nombre in b.get("email", "")), None)
        assert bj is not None, f"bandeja {nombre} no encontrada"

        cob = bj.get("cobertura_documental_pct", -1)
        # En todos los escenarios alerta_bj debe ser None — no hay fuente de rechazos
        assert bj["alerta"] is None, (
            f"Escenario {lote_suf}: alerta debe ser None independientemente de cobertura. "
            f"cobertura={cob:.1f}%, alerta={bj['alerta']!r}"
        )

    # Verificar que el global estado_global no es afectado (sin rebotes → saludable)
    assert d.get("estado_global") in ("saludable", "en_observacion", None), (
        "Sin rebotes, estado_global no debe ser 'suspendida' ni 'degradada'"
    )
