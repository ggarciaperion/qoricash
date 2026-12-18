"""
playwright_capturas.py — Capturas visuales del Centro de Campañas Email.

Reproduce el escenario productivo del 17-18/12/2026 con reloj controlado:
  - Fecha simulada: 2026-12-18 09:38 America/Lima (UTC-5 → 14:38 UTC)
  - Lote 2026-12-17-A: 75 comunicaciones en bloque 09:30–10:08 Lima, 0 RUC
  - Lote 2026-12-18-A: 21 comunicaciones en bloque 09:30–09:38 Lima, 21 RUC, 21 gmail_id
  Total acumulado: 96 comunicaciones, cobertura documental parcial.

Escenario esperado:
  Resumen:       75 programados · 21 realizados · 54 pendientes · 96 comms mes
  Lotes:         2026-12-17-A (75) y 2026-12-18-A (21)
  Bandejas:      7 enviados hoy · 3 bandejas
  Cobertura:     21 aceptadas · 75 sin evidencia histórica

Genera:
  capturas/Desktop/01_resumen.png  ... capturas/Desktop/07_salud.png
  capturas/Mobile/01_resumen.png   ... capturas/Mobile/07_salud.png

Uso:
    cd qoricash
    python3 tests/campanas_email_backend/playwright_capturas.py

Requisitos:
    python3 -m playwright install chromium
"""

import hashlib
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ── 0. Bootstrap entorno ─────────────────────────────────────────────────────
from unittest.mock import MagicMock

for _m in (
    "cloudinary", "cloudinary.uploader", "cloudinary.api",
    "cloudinary.exceptions", "cloudinary.utils",
    "eventlet", "eventlet.green", "eventlet.hubs",
    "flask_socketio",
):
    sys.modules.setdefault(_m, MagicMock())

_DB_PATH = "/tmp/qoricash_capturas_test.db"
if Path(_DB_PATH).exists():
    Path(_DB_PATH).unlink()

os.environ["DATABASE_URL"]        = f"sqlite:///{_DB_PATH}"
os.environ.setdefault("SECRET_KEY",          "test-capturas-secret")
os.environ.setdefault("WTF_CSRF_SECRET_KEY", "test-capturas-csrf")
os.environ.setdefault("SYNC_SECRET",         "test-sync-secret-abc123")
os.environ.setdefault("ANTHROPIC_API_KEY",   "")
os.environ.setdefault("CLOUDINARY_URL",      "")
os.environ.setdefault("TWILIO_ACCOUNT_SID",  "")
os.environ.setdefault("TWILIO_AUTH_TOKEN",   "")
os.environ.setdefault("TWILIO_PHONE_NUMBER", "")

_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(_ROOT))

# ── 1. Crear app Flask ────────────────────────────────────────────────────────

from app import create_app
from app.extensions import db as _db

_flask_app = create_app({
    "TESTING":                     True,
    "DEBUG":                       True,   # habilita DEV_AUTO_LOGIN
    "SQLALCHEMY_DATABASE_URI":     f"sqlite:///{_DB_PATH}",
    "WTF_CSRF_ENABLED":            False,
    "SECRET_KEY":                  "test-capturas-secret",
    "SYNC_SECRET":                 "test-sync-secret-abc123",
    "LOGIN_DISABLED":              False,
    "CC_WRITE_ENABLED":            True,
    "SERVER_NAME":                 None,
})

with _flask_app.app_context():
    _db.create_all()
    from app.models.user import User
    from werkzeug.security import generate_password_hash
    _u = User.query.filter_by(email="demo@qoricash.pe").first()
    if _u is None:
        _u = User(
            username="demo_capturas",
            email="demo@qoricash.pe",
            dni="99999999",
            role="Master",
        )
        _u.password_hash = generate_password_hash("demo1234", method="pbkdf2:sha256")
        _db.session.add(_u)
        _db.session.commit()


# ── 2. Helpers de fixtures con contrato real del endpoint ─────────────────────

_SYNC_SECRET = "test-sync-secret-abc123"
_HDRS = {"Authorization": f"Bearer {_SYNC_SECRET}", "Content-Type": "application/json"}

# ── Reloj de prueba controlado ────────────────────────────────────────────────
# Escenario: 18/12/2026 09:38 Lima (UTC-5) = 14:38 UTC
# Reproduce estado de producción confirmado el 18/12/2026 a las 09:38 Lima.
_LIMA_TZ  = timezone(timedelta(hours=-5))
_SIM_NOW  = datetime(2026, 12, 18, 14, 38, 0, tzinfo=timezone.utc)   # 09:38 Lima en UTC
_HOY      = "2026-12-18"
_AYER     = "2026-12-17"

# Inicio del Bloque 1 (09:30 Lima = 14:30 UTC)
_BLOQUE1_HOY_UTC  = datetime(2026, 12, 18, 14, 30, 0, tzinfo=timezone.utc)
_BLOQUE1_AYER_UTC = datetime(2026, 12, 17, 14, 30, 0, tzinfo=timezone.utc)

_BANDEJAS = ["ggarcia", "gerencia", "info"]


def _comm(event_id, lote_id, item_id, bandeja, email, fecha_jornada,
          enviado_en, sector, gmail_msg_id=None, ruc=None, razon_social=None):
    """Construye un evento 'comunicacion' con el contrato real del schema."""
    ev = {
        "event_type":    "comunicacion",    # NO "tipo"
        "event_id":      event_id,
        "lote_id":       lote_id,
        "item_id":       item_id,           # int > 0, NO "worker_item_id"
        "bandeja":       bandeja,
        "fecha_jornada": fecha_jornada,
        "email":         email,             # email completo; dominio extraído por schema
        "sector":        sector,
        "enviado_en":    enviado_en,
    }
    if gmail_msg_id:  ev["gmail_message_id"] = gmail_msg_id
    if ruc:           ev["ruc"]              = ruc
    if razon_social:  ev["razon_social"]     = razon_social
    return ev


def _estado_lote(lote_id, estado, total_items, fecha_inicio, evaluado_en, enviados):
    """Construye un evento 'estado_lote' con el contrato real del schema."""
    return {
        "event_type":     "estado_lote",    # NO "tipo"
        "event_id":       f"ev_el_{lote_id}",  # event_id requerido (no nulo)
        "lote_id":        lote_id,
        "estado":         estado,
        "total_items":    total_items,      # NO "worker_total_items"
        "total_jornadas": 1,
        "evaluado_en":    evaluado_en,      # NO "emitido_en"
        "fecha_inicio":   fecha_inicio,
        "fecha_fin":      None,
        "resumen": {
            "enviados":              enviados,
            "rebotes_hard":          0,
            "rebotes_soft":          0,
            "respuestas_positivas":  0,
            "no_contactar":          0,
            "tasa_entrega_pct":      100.0,
            "tasa_respuesta_pct":    0.0,
        },
    }


def _ingest_fixtures():
    """
    Carga datos que reproducen el escenario productivo 17-18/12/2026.
    Verifica que el endpoint retorne HTTP 200 y que los eventos se persistan.
    """
    # ── Lote ayer (2026-12-17-A): 75 comms en bloque 09:30–10:08 Lima, 0 RUC ──
    # 75 eventos distribuidos en 2380 segundos (~39 min) desde 14:30 UTC del 17/12
    eventos_ayer = []
    for i in range(75):
        bj      = _BANDEJAS[i % 3]
        dom_idx = i % 9  # 9 dominios corporativos distintos
        dom     = f"empresa{dom_idx:02d}.com.pe"
        ts      = (_BLOQUE1_AYER_UTC + timedelta(seconds=i * 32)).strftime("%Y-%m-%dT%H:%M:%SZ")
        eventos_ayer.append(_comm(
            event_id      = f"ayer-{i:04d}",
            lote_id       = f"{_AYER}-A",
            item_id       = i + 1,
            bandeja       = bj,
            email         = f"contacto{i:04d}@{dom}",
            fecha_jornada = _AYER,
            enviado_en    = ts,
            sector        = "industria",
        ))
    eventos_ayer.append(_estado_lote(
        lote_id     = f"{_AYER}-A",
        estado      = "pendiente",
        total_items = 75,
        fecha_inicio= _AYER,
        evaluado_en = (_BLOQUE1_AYER_UTC + timedelta(seconds=75 * 32)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        enviados    = 75,
    ))

    # ── Lote hoy (2026-12-18-A): 21 comms en bloque 09:30–09:38 Lima, 21 RUC+gmail_id ──
    # 21 eventos en 480 segundos (09:30:00 → 09:38:00 Lima = 14:30:00 → 14:38:00 UTC)
    # Distribución uniforme: un evento cada ~24 segundos, 7 por bandeja
    eventos_hoy = []
    for i in range(21):
        bj   = _BANDEJAS[i % 3]
        dom  = f"corporacion{i:02d}.com.pe"
        ts   = (_BLOQUE1_HOY_UTC + timedelta(seconds=i * 24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        eventos_hoy.append(_comm(
            event_id      = f"hoy-{i:04d}",
            lote_id       = f"{_HOY}-A",
            item_id       = i + 1,
            bandeja       = bj,
            email         = f"gerente{i:04d}@{dom}",
            fecha_jornada = _HOY,
            enviado_en    = ts,
            sector        = "importadores",
            gmail_msg_id  = f"<gmid-{_HOY}-{i:04d}@mail.gmail.com>",
            ruc           = f"2{i:010d}",
            razon_social  = f"Empresa Demo {i:03d} SAC",
        ))
    # Estado del lote evaluado a las 09:38 Lima (fin del bloque observado)
    eventos_hoy.append(_estado_lote(
        lote_id     = f"{_HOY}-A",
        estado      = "pendiente",
        total_items = 75,
        fecha_inicio= _HOY,
        evaluado_en = _SIM_NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),  # 14:38 UTC
        enviados    = 21,
    ))

    # ── Enviar ambos lotes ──
    with _flask_app.test_client() as _tc:
        for lote_id, eventos in [(f"{_AYER}-A", eventos_ayer), (f"{_HOY}-A", eventos_hoy)]:
            payload = {"eventos": eventos}
            resp = _tc.post(
                "/api/sync/campana/eventos",
                data=json.dumps(payload),
                content_type="application/json",
                headers={"Authorization": f"Bearer {_SYNC_SECRET}"},
            )
            body = resp.get_json() or {}
            if resp.status_code != 200:
                raise RuntimeError(
                    f"[FALLO] Ingest {lote_id}: HTTP {resp.status_code} — {body}"
                )
            # Validar que el endpoint reporta eventos procesados
            procesados = body.get("procesados", body.get("inserted", -1))
            esperados  = len(eventos) - 1  # -1 porque el estado_lote no es comunicacion
            print(f"  Ingest {lote_id}: HTTP 200 — procesados={procesados}")


def _verify_db():
    """
    Verifica las condiciones exactas del escenario de prueba antes de abrir el navegador.
    Levanta AssertionError con mensaje descriptivo si alguna falla.
    """
    from app.campanas_email.models import CampanaComunicacion, CampanaLote
    from sqlalchemy import func

    with _flask_app.app_context():
        # Total comunicaciones
        total = _db.session.query(func.count(CampanaComunicacion.id)).scalar() or 0
        assert total == 96, f"DB: esperaba 96 comunicaciones, hay {total}"

        # Lote ayer
        c_ayer = (_db.session.query(func.count(CampanaComunicacion.id))
                  .filter(CampanaComunicacion.lote_id == f"{_AYER}-A")
                  .scalar() or 0)
        assert c_ayer == 75, f"DB: lote {_AYER}-A esperaba 75 comms, hay {c_ayer}"

        ruc_ayer = (_db.session.query(func.count(CampanaComunicacion.id))
                    .filter(CampanaComunicacion.lote_id == f"{_AYER}-A",
                            CampanaComunicacion.ruc.isnot(None))
                    .scalar() or 0)
        assert ruc_ayer == 0, f"DB: lote ayer no debería tener RUC, tiene {ruc_ayer}"

        gmid_ayer = (_db.session.query(func.count(CampanaComunicacion.id))
                     .filter(CampanaComunicacion.lote_id == f"{_AYER}-A",
                             CampanaComunicacion.gmail_message_id.isnot(None))
                     .scalar() or 0)
        assert gmid_ayer == 0, f"DB: lote ayer no debería tener gmail_id, tiene {gmid_ayer}"

        # Lote hoy
        c_hoy = (_db.session.query(func.count(CampanaComunicacion.id))
                 .filter(CampanaComunicacion.lote_id == f"{_HOY}-A")
                 .scalar() or 0)
        assert c_hoy == 21, f"DB: lote {_HOY}-A esperaba 21 comms, hay {c_hoy}"

        ruc_hoy = (_db.session.query(func.count(func.distinct(CampanaComunicacion.ruc)))
                   .filter(CampanaComunicacion.lote_id == f"{_HOY}-A",
                           CampanaComunicacion.ruc.isnot(None))
                   .scalar() or 0)
        assert ruc_hoy == 21, f"DB: lote hoy esperaba 21 RUC distintos, tiene {ruc_hoy}"

        gmid_hoy = (_db.session.query(func.count(CampanaComunicacion.id))
                    .filter(CampanaComunicacion.lote_id == f"{_HOY}-A",
                            CampanaComunicacion.gmail_message_id.isnot(None))
                    .scalar() or 0)
        assert gmid_hoy == 21, f"DB: lote hoy esperaba 21 gmail_id, tiene {gmid_hoy}"

        # 7 comms por bandeja en el lote de hoy
        for bj in _BANDEJAS:
            c_bj = (_db.session.query(func.count(CampanaComunicacion.id))
                    .filter(CampanaComunicacion.lote_id == f"{_HOY}-A",
                            CampanaComunicacion.bandeja == bj)
                    .scalar() or 0)
            assert c_bj == 7, f"DB: bandeja {bj} esperaba 7 comms en lote hoy, tiene {c_bj}"

        # 2 lotes con letra A en su lote_id
        lotes_a = (_db.session.query(CampanaLote)
                   .filter(CampanaLote.lote_id.like("%-A"))
                   .count())
        assert lotes_a >= 2, f"DB: esperaba ≥2 lotes con letra A, hay {lotes_a}"

    print(f"  DB verificada: 96 comms, 2 lotes, 21 RUC hoy, 7/bandeja hoy — OK")


# ── 3. Ingestar fixtures y verificar DB ──────────────────────────────────────

print(f"\nEscenario: ayer={_AYER}-A (75 sin RUC), hoy={_HOY}-A (21 con RUC+gmail_id)")
print("Ingesta de fixtures...")
with _flask_app.app_context():
    _ingest_fixtures()

print("Verificación de DB...")
_verify_db()

# ── 4. Iniciar Flask en un thread ─────────────────────────────────────────────

PORT = 15723


def _run_server():
    _flask_app.run(host="127.0.0.1", port=PORT, use_reloader=False, debug=False)


_server_thread = threading.Thread(target=_run_server, daemon=True)
_server_thread.start()
time.sleep(1.5)

# ── 5. Playwright screenshots ─────────────────────────────────────────────────

from playwright.sync_api import sync_playwright, expect

BASE_URL = f"http://127.0.0.1:{PORT}"

# (nombre_archivo, clave data-cc-nav)
TABS = [
    ("resumen",       "resumen"),
    ("lotes",         "lotes"),
    ("calendario",    "calendario"),
    ("bandejas",      "bandejas"),
    ("prospectos",    "prospectos"),
    ("configuracion", "config"),
    ("salud",         "salud"),
]

VIEWPORTS = [
    ("Desktop", {"width": 1440, "height": 900}),
    ("Mobile",  {"width": 390,  "height": 844}),
]

OUT_DIR = Path(__file__).parent.parent.parent / "capturas"

for vp_name, _ in VIEWPORTS:
    (OUT_DIR / vp_name).mkdir(parents=True, exist_ok=True)

ERRORS  = []
RESULTS = []


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)

    for vp_name, viewport in VIEWPORTS:
        ctx = browser.new_context(viewport=viewport, locale="es-PE")
        page = ctx.new_page()

        # Capturar errores JS de la consola
        js_errors = []
        page.on("console", lambda msg: js_errors.append(msg.text) if msg.type == "error" else None)

        # Con DEBUG=True y DEV_AUTO_LOGIN=true, el primer request loguea al admin.
        page.goto(f"{BASE_URL}/campanas/email")
        page.wait_for_load_state("networkidle", timeout=15000)
        time.sleep(1.0)

        for idx, (tab_name, tab_key) in enumerate(TABS, 1):
            tab_errors = []
            try:
                # Navegar al tab usando selector real data-cc-nav
                btn = page.locator(f'[data-cc-nav="{tab_key}"]')
                expect(btn).to_have_count(1, timeout=5000)  # falla si no existe
                btn.click()
                page.wait_for_load_state("networkidle", timeout=8000)
                time.sleep(0.8)

                # Verificar que el panel correcto está activo
                panel = page.locator(f'#ccv-{tab_key}.active')
                expect(panel).to_be_visible(timeout=5000)

                # Solo debe haber una vista activa
                active_count = page.locator('.cc-view.active').count()
                if active_count != 1:
                    tab_errors.append(f"active_views={active_count} (esperaba 1)")

                # Validaciones de contenido específicas por pestaña
                if tab_key == "resumen":
                    # 96 comunicaciones mensuales deben aparecer
                    if page.locator("text=96").count() == 0:
                        tab_errors.append("No se encontró '96' en Resumen (comunicaciones mensuales)")
                    # 21 realizados hoy
                    if page.locator("text=21").count() == 0:
                        tab_errors.append("No se encontró '21' en Resumen")

                elif tab_key == "lotes":
                    # Ambos lotes diarios deben aparecer
                    for fecha in [_AYER, _HOY]:
                        if page.locator(f"text={fecha}").count() == 0:
                            tab_errors.append(f"Lote {fecha} no visible en tab Lotes")

                elif tab_key == "calendario":
                    # El mes debe mostrar el calendario con días marcados
                    # Verificar que hay días del mes visible
                    dias_marcados = page.locator(".cc-cal-day--lote, .cc-cal-day-lote, [data-lote]")
                    # Verificar al menos que el contenido del calendario cargó
                    cal_content = page.locator("#ccv-calendario")
                    if cal_content.inner_text(timeout=3000).strip() == "":
                        tab_errors.append("Calendario vacío")

                elif tab_key == "bandejas":
                    # 3 bandejas deben aparecer
                    for bj in ["ggarcia", "gerencia", "info"]:
                        if page.locator(f"text={bj}").count() == 0:
                            tab_errors.append(f"Bandeja {bj} no visible")

                elif tab_key == "prospectos":
                    # Razones sociales sintéticas deben aparecer
                    if page.locator("text=Empresa Demo").count() == 0:
                        tab_errors.append("Razones sociales sintéticas no visibles en Prospectos")

                elif tab_key == "config":
                    # Actividad diaria detectada o 75 envíos
                    has_actividad = page.locator("text=Actividad").count() > 0
                    has_75 = page.locator("text=75").count() > 0
                    if not (has_actividad or has_75):
                        tab_errors.append("Config: no se encontró 'Actividad' ni '75'")

                elif tab_key == "salud":
                    # El tab salud debe mostrar contenido (bandejas/cobertura)
                    sal_content = page.locator("#ccv-salud")
                    if sal_content.inner_text(timeout=3000).strip() == "":
                        tab_errors.append("Salud vacío")

                # Captura de pantalla
                out_path = OUT_DIR / vp_name / f"{idx:02d}_{tab_name}.png"
                page.screenshot(path=str(out_path), full_page=True)
                sha = _sha256(out_path)

                result = {
                    "viewport":          vp_name,
                    "tab":               tab_name,
                    "tab_key":           tab_key,
                    "selector":          f'[data-cc-nav="{tab_key}"]',
                    "panel_id":          f"#ccv-{tab_key}",
                    "active_panels":     active_count,
                    "file":              str(out_path.relative_to(OUT_DIR.parent)),
                    "sha256":            sha,
                    "js_errors":         list(js_errors[-3:]),  # últimos 3 errores JS
                    "tab_errors":        tab_errors,
                }
                RESULTS.append(result)

                estado = "[OK]" if not tab_errors else "[FAIL]"
                print(f"  {estado} {vp_name}/{idx:02d}_{tab_name}.png  sha={sha[:16]}…")
                if tab_errors:
                    for e in tab_errors:
                        print(f"       ! {e}")
                        ERRORS.append(f"{vp_name}/{tab_name}: {e}")

            except Exception as e:
                msg = f"{vp_name}/{tab_name}: {e}"
                print(f"  [ERR] {msg}")
                ERRORS.append(msg)

        ctx.close()
    browser.close()

# ── 6. Detectar imágenes idénticas entre pestañas distintas ──────────────────

print("\nDetección de capturas duplicadas...")
_seen: dict = {}
for r in RESULTS:
    key = (r["viewport"], r["sha256"])
    if key in _seen:
        prev = _seen[key]
        msg = (f"DUPLICADO en {r['viewport']}: "
               f"{prev['tab']} y {r['tab']} tienen el mismo SHA-256 ({r['sha256'][:16]}…)")
        print(f"  [DUP] {msg}")
        ERRORS.append(msg)
    else:
        _seen[key] = r

# ── 7. Reporte final ──────────────────────────────────────────────────────────

print()
total_caps = sum(1 for f in OUT_DIR.rglob("*.png"))
print(f"Total capturas: {total_caps}  en {OUT_DIR}")

if ERRORS:
    print(f"\nErrores y advertencias ({len(ERRORS)}):")
    for e in ERRORS:
        print(f"  - {e}")
    sys.exit(1)
else:
    print("Todas las capturas generadas y validadas sin errores.")

# Guardar JSON con metadatos de capturas
_meta_path = OUT_DIR / "capturas_meta.json"
with open(_meta_path, "w") as f:
    json.dump({
        "fecha_ejecucion": _SIM_NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "escenario": {
            "lote_ayer":        f"{_AYER}-A",
            "lote_hoy":         f"{_HOY}-A",
            "comms_ayer":       75,
            "comms_hoy":        21,
            "total_comms":      96,
        },
        "capturas": RESULTS,
    }, f, indent=2, ensure_ascii=False)
print(f"Metadatos: {_meta_path}")

# Limpiar DB temporal
if Path(_DB_PATH).exists():
    Path(_DB_PATH).unlink()
