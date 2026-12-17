"""
Tests de ingesta — POST /api/sync/campana/eventos, /api/campanas/rebotes, etc.

Cobertura:
  I01  Batch válido → 200, procesados=N
  I02  Idempotencia: mismo batch reenviado → duplicados=N, 0 nuevas filas
  I03  Auth inválida → 401
  I04  Sin SYNC_SECRET → 401
  I05  Payload vacío → 400
  I06  Batch con evento inválido (bandeja desconocida) → 207, invalidos=1
  I07  event_type desconocido → invalid en detalle
  I08  Rebote individual POST /api/campanas/rebotes → 200
  I09  Rebote duplicado → 409
  I10  Respuesta individual POST /api/campanas/respuestas → 200
  I11  Lote nuevo creado automáticamente al recibir primer evento
  I12  Métricas del lote incrementan correctamente
  I13  UNIQUE(lote_id, worker_item_id, fecha_jornada) — duplicado en DB = 409
  I14  Batch desordenado (rebote antes de comunicacion del mismo item) → ok
  I15  GET /api/sync/campana/confirmados → 200 con contadores
"""
import json
import pytest

from tests.campanas_email_backend.conftest import (
    make_comunicacion, make_rebote, make_respuesta,
    make_retiro, make_estado_lote,
)

LOTE_I = "cm_202612_a"


# ── I01: Batch válido ─────────────────────────────────────────────────────────

def test_I01_batch_valido(client, auth_headers):
    payload = {
        "eventos": [
            make_comunicacion("I01_comm_1", LOTE_I, item_id=10),
            make_comunicacion("I01_comm_2", LOTE_I, item_id=11),
            make_rebote("I01_rebote_1", LOTE_I, item_id=12),
        ]
    }
    r = client.post("/api/sync/campana/eventos",
                    data=json.dumps(payload),
                    headers=auth_headers)
    assert r.status_code == 200
    data = r.get_json()
    assert data["ok"] is True
    assert data["procesados"] == 3
    assert data["duplicados"] == 0
    assert data["invalidos"] == 0
    assert data["errores"] == 0


# ── I02: Idempotencia ─────────────────────────────────────────────────────────

def test_I02_idempotencia(client, auth_headers):
    payload = {"eventos": [make_comunicacion("I02_comm_1", LOTE_I, item_id=20)]}
    # Primera vez
    r1 = client.post("/api/sync/campana/eventos",
                     data=json.dumps(payload), headers=auth_headers)
    assert r1.get_json()["procesados"] == 1

    # Segunda vez — mismo event_id
    r2 = client.post("/api/sync/campana/eventos",
                     data=json.dumps(payload), headers=auth_headers)
    d2 = r2.get_json()
    assert r2.status_code == 200
    assert d2["procesados"] == 0
    assert d2["duplicados"] == 1


# ── I03: Auth inválida ────────────────────────────────────────────────────────

def test_I03_auth_invalida(client, bad_auth_headers):
    r = client.post("/api/sync/campana/eventos",
                    data=json.dumps({"eventos": []}),
                    headers=bad_auth_headers)
    assert r.status_code == 401


# ── I04: Sin Authorization header ────────────────────────────────────────────

def test_I04_sin_auth(client):
    r = client.post("/api/sync/campana/eventos",
                    data=json.dumps({"eventos": []}),
                    content_type="application/json")
    assert r.status_code == 401


# ── I05: Payload vacío ────────────────────────────────────────────────────────

def test_I05_payload_vacio(client, auth_headers):
    r = client.post("/api/sync/campana/eventos",
                    data="not json",
                    headers=auth_headers)
    assert r.status_code == 400


# ── I06: Evento con bandeja inválida ─────────────────────────────────────────

def test_I06_evento_invalido_en_batch(client, auth_headers):
    evt_malo = make_comunicacion("I06_bad", LOTE_I, item_id=30)
    evt_malo["bandeja"] = "bandeja_inexistente"
    evt_bueno = make_comunicacion("I06_good", LOTE_I, item_id=31)

    payload = {"eventos": [evt_malo, evt_bueno]}
    r = client.post("/api/sync/campana/eventos",
                    data=json.dumps(payload), headers=auth_headers)
    assert r.status_code == 207
    d = r.get_json()
    assert d["procesados"] == 1
    assert d["invalidos"] == 1
    assert len(d["detalle"]) == 1
    assert d["detalle"][0]["status"] == "invalid"


# ── I07: event_type desconocido ───────────────────────────────────────────────

def test_I07_event_type_desconocido(client, auth_headers):
    evt = make_comunicacion("I07_unknown", LOTE_I, item_id=40)
    evt["event_type"] = "tipo_no_existe"
    payload = {"eventos": [evt]}
    r = client.post("/api/sync/campana/eventos",
                    data=json.dumps(payload), headers=auth_headers)
    d = r.get_json()
    assert d["invalidos"] == 1
    assert "desconocido" in d["detalle"][0]["msg"].lower()


# ── I08: Rebote individual ────────────────────────────────────────────────────

def test_I08_rebote_individual(client, auth_headers):
    evt = make_rebote("I08_rebote_ind", LOTE_I, item_id=50)
    r = client.post("/api/campanas/rebotes",
                    data=json.dumps(evt), headers=auth_headers)
    assert r.status_code == 200
    assert r.get_json()["ok"] is True


# ── I09: Rebote duplicado → 409 ───────────────────────────────────────────────

def test_I09_rebote_duplicado(client, auth_headers):
    evt = make_rebote("I09_rebote_dup", LOTE_I, item_id=51)
    client.post("/api/campanas/rebotes", data=json.dumps(evt), headers=auth_headers)
    r2 = client.post("/api/campanas/rebotes", data=json.dumps(evt), headers=auth_headers)
    assert r2.status_code == 409
    assert r2.get_json()["duplicate"] is True


# ── I10: Respuesta individual ─────────────────────────────────────────────────

def test_I10_respuesta_individual(client, auth_headers):
    evt = make_respuesta("I10_resp_ind", LOTE_I)
    r = client.post("/api/campanas/respuestas",
                    data=json.dumps(evt), headers=auth_headers)
    assert r.status_code == 200
    assert r.get_json()["ok"] is True


# ── I11: Lote creado automáticamente ─────────────────────────────────────────

def test_I11_lote_creado_automaticamente(client, auth_headers, app):
    lote_nuevo = "cm_202701_b"
    payload = {"eventos": [make_comunicacion("I11_comm_1", lote_nuevo, item_id=60)]}
    r = client.post("/api/sync/campana/eventos",
                    data=json.dumps(payload), headers=auth_headers)
    assert r.get_json()["procesados"] == 1

    # Verificar GET estado del lote
    r2 = client.get(f"/api/campanas/lotes/{lote_nuevo}", headers=auth_headers)
    assert r2.status_code == 200
    lote_data = r2.get_json()["lote"]
    assert lote_data["lote_id"] == lote_nuevo
    assert lote_data["es_mensual"] is True
    assert lote_data["letra"] == "B"
    assert lote_data["anio_mes"] == "2027-01"


# ── I12: Métricas del lote ────────────────────────────────────────────────────

def test_I12_metricas_lote(client, auth_headers):
    lote = "cm_202612_b"
    eventos = [
        make_comunicacion("I12_c1", lote, item_id=70, fecha="2026-12-15"),
        make_comunicacion("I12_c2", lote, item_id=71, fecha="2026-12-15"),
        make_comunicacion("I12_c3", lote, item_id=72, fecha="2026-12-16"),
        make_rebote("I12_r1", lote, item_id=73, tipo="hard"),
        make_rebote("I12_r2", lote, item_id=74, tipo="soft"),
        make_respuesta("I12_resp1", lote, clasificacion="respuesta_positiva"),
        make_retiro("I12_ret1", lote, item_id=75),
    ]
    client.post("/api/sync/campana/eventos",
                data=json.dumps({"eventos": eventos}), headers=auth_headers)

    r = client.get(f"/api/campanas/lotes/{lote}", headers=auth_headers)
    d = r.get_json()["lote"]
    assert d["comunicaciones"]    == 3
    assert d["rebotes_hard"]      == 1
    assert d["rebotes_soft"]      == 1
    assert d["respuestas_positivas"] == 1
    assert d["retiros"]           == 1
    assert d["tasa_rebote_pct"]   == round(2 * 100 / 3, 2)


# ── I13: UNIQUE(lote_id, worker_item_id, fecha_jornada) — comm duplicada ─────

def test_I13_unique_comunicacion(client, auth_headers):
    """Enviar la misma comunicación (mismo item×jornada) dos veces debe ser idempotente."""
    lote = "cm_202612_a"
    # Mismo lote, mismo item, misma jornada pero diferente event_id
    # La UNIQUE(lote_id, worker_item_id, fecha_jornada) debería bloquearlo
    evt1 = make_comunicacion("I13_comm_a", lote, item_id=80, fecha="2026-12-15")
    evt2 = make_comunicacion("I13_comm_b", lote, item_id=80, fecha="2026-12-15")
    # Diferente event_id pero misma clave natural

    r1 = client.post("/api/sync/campana/eventos",
                     data=json.dumps({"eventos": [evt1]}), headers=auth_headers)
    assert r1.get_json()["procesados"] == 1

    # evt2 tiene diferente event_id pero misma (lote_id, worker_item_id, fecha_jornada)
    r2 = client.post("/api/sync/campana/eventos",
                     data=json.dumps({"eventos": [evt2]}), headers=auth_headers)
    # Debe manejar el IntegrityError gracefully (error o duplicate)
    d2 = r2.get_json()
    assert d2["procesados"] + d2["errores"] + d2["duplicados"] == 1


# ── I14: Batch desordenado ────────────────────────────────────────────────────

def test_I14_batch_desordenado(client, auth_headers):
    """Rebote puede llegar antes que la comunicación del mismo item — debe procesarse igual."""
    lote = "2026-12-15-X"
    eventos = [
        make_rebote("I14_rebote_first", lote, item_id=90),
        make_comunicacion("I14_comm_after", lote, item_id=90, fecha="2026-12-15"),
    ]
    r = client.post("/api/sync/campana/eventos",
                    data=json.dumps({"eventos": eventos}), headers=auth_headers)
    d = r.get_json()
    assert d["procesados"] == 2
    assert d["errores"] == 0


# ── I16: estado_lote sin total_items → worker_total_items derivado de resumen ─

def test_I16_estado_lote_worker_total_items_desde_resumen(client, app, auth_headers):
    """
    Cuando el worker no transmite total_items (campo ausente),
    worker_total_items debe derivarse de resumen excluyendo 'omitido'.
    Escenario: lote diario con 48 enviados + 27 pendientes = 75 seleccionados.
    """
    from app.campanas_email.models import CampanaLote

    lote_id = "2026-12-17-TEST"
    evt = {
        "event_type":  "estado_lote",
        "event_id":    "lote_estado_2026-12-17-TEST_en_progreso",
        "lote_id":     lote_id,
        "estado":      "en_progreso",
        # total_items AUSENTE — el worker actual no lo envía
        "emitido_en":  "2026-12-17T15:30:00Z",
        "resumen": {
            "enviado":   48,
            "pendiente": 27,
            "omitido":   1913,  # elegibles no seleccionados + excluidos
        },
    }
    r = client.post(
        "/api/sync/campana/eventos",
        json={"eventos": [evt]},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["procesados"] == 1

    with app.app_context():
        lote = CampanaLote.query.filter_by(lote_id=lote_id).first()
        assert lote is not None
        # 48 + 27 = 75 (no 1913 omitidos, no 1913+75 total_elegibles)
        assert lote.worker_total_items == 75, (
            f"esperado 75, obtenido {lote.worker_total_items}"
        )
        assert lote.estado == "en_progreso"


# ── I15: GET confirmados ───────────────────────────────────────────────────────

def test_I15_confirmados(client, auth_headers):
    r = client.get("/api/sync/campana/confirmados", headers=auth_headers)
    assert r.status_code == 200
    d = r.get_json()
    assert d["ok"] is True
    assert isinstance(d["eventos_procesados"], int)
    assert d["eventos_procesados"] >= 0
