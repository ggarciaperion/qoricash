"""
playwright_capturas.py — Capturas visuales del Centro de Campañas Email.

Reproduce el escenario productivo del 17-18/12/2026:
  - Lote 2026-12-17-A: 75 comunicaciones, 0 RUC (histórico sin cobertura)
  - Lote 2026-12-18-A: 21 comunicaciones, 21 RUC, 21 gmail_id
  Total acumulado: 96 comunicaciones, cobertura documental parcial.

Genera:
  capturas/Desktop/01_resumen.png  ... capturas/Desktop/07_salud.png
  capturas/Mobile/01_resumen.png   ... capturas/Mobile/07_salud.png

Uso:
    cd qoricash
    python3 tests/campanas_email_backend/playwright_capturas.py

Requisitos:
    python3 -m playwright install chromium
"""

import os
import sys
import time
import threading
import hashlib
from datetime import datetime, timezone, timedelta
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

# Usar archivo SQLite temporal para que el server HTTP y el test client compartan DB
_DB_PATH = "/tmp/qoricash_capturas_test.db"
# Limpiar run anterior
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

# ── 1. Crear app Flask con fixtures ──────────────────────────────────────────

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

# Crear tablas y usuario de prueba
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


def _ingest_fixtures():
    """Carga datos que reproducen el escenario productivo 17-18/12/2026."""

    now_utc = datetime.now(timezone.utc)
    # Desplazar la jornada al día actual para que el calendario lo muestre bien
    # hoy Lima (simulado como el día actual)
    hoy = now_utc.date().isoformat()
    ayer = (now_utc.date() - timedelta(days=1)).isoformat()

    bandejas = ["ggarcia", "gerencia", "info"]

    def _event_id(lote, seq):
        return hashlib.sha256(f"{lote}-{seq}".encode()).hexdigest()[:32]

    # ── Lote ayer (simula 17/12): 75 comms, sin RUC ni gmail_id ──────────────
    eventos_ayer = []
    for i in range(75):
        bj = bandejas[i % 3]
        dom_idx = i % 9  # 9 dominios distintos
        dom = f"empresa{dom_idx:02d}.com.pe"
        eventos_ayer.append({
            "tipo": "comunicacion",
            "event_id":        _event_id(f"{ayer}-A", i),
            "lote_id":         f"{ayer}-A",
            "worker_item_id":  f"{ayer}-item-{i:04d}",
            "fecha_jornada":   ayer,
            "enviado_en":      (now_utc - timedelta(days=1, hours=2, minutes=i)).isoformat(),
            "bandeja":         bj,
            "sector":          "industria",
            "email_dominio":   dom,
            "gmail_message_id": None,  # sin cobertura histórica
            "ruc":             None,
            "razon_social":    None,
        })
    # Evento estado_lote
    eventos_ayer.append({
        "tipo":     "estado_lote",
        "lote_id":  f"{ayer}-A",
        "estado":   "pendiente",
        "worker_total_elegibles": 559,
        "worker_total_items":     75,
        "emitido_en": (now_utc - timedelta(days=1)).isoformat(),
    })
    payload_ayer = {
        "schema_version": "1.0",
        "emitido_en":     (now_utc - timedelta(days=1)).isoformat(),
        "lote_id":        f"{ayer}-A",
        "es_prueba":      False,
        "eventos":        eventos_ayer,
    }

    # ── Lote hoy (simula 18/12): 21 comms, 21 RUC, 21 gmail_id ──────────────
    eventos_hoy = []
    for i in range(21):
        bj = bandejas[i % 3]
        dom = f"corporacion{i:02d}.com.pe"
        eventos_hoy.append({
            "tipo": "comunicacion",
            "event_id":        _event_id(f"{hoy}-A", i),
            "lote_id":         f"{hoy}-A",
            "worker_item_id":  f"{hoy}-item-{i:04d}",
            "fecha_jornada":   hoy,
            "enviado_en":      (now_utc - timedelta(minutes=90-i*4)).isoformat(),
            "bandeja":         bj,
            "sector":          "importadores",
            "email_dominio":   dom,
            "gmail_message_id": f"<gmid-{hoy}-{i:04d}@mail.gmail.com>",
            "ruc":             f"2{i:010d}",   # RUC ficticio 11 dígitos
            "razon_social":    f"Empresa Demo {i:03d} SAC",
        })
    eventos_hoy.append({
        "tipo":     "estado_lote",
        "lote_id":  f"{hoy}-A",
        "estado":   "pendiente",
        "worker_total_elegibles": 559,
        "worker_total_items":     75,
        "emitido_en": now_utc.isoformat(),
    })
    payload_hoy = {
        "schema_version": "1.0",
        "emitido_en":     now_utc.isoformat(),
        "lote_id":        f"{hoy}-A",
        "es_prueba":      False,
        "eventos":        eventos_hoy,
    }

    import json as _json
    with _flask_app.test_client() as _tc:
        for payload in [payload_ayer, payload_hoy]:
            resp = _tc.post(
                "/api/sync/campana/eventos",
                data=_json.dumps(payload),
                content_type="application/json",
                headers={"Authorization": "Bearer test-sync-secret-abc123"},
            )
            print("  Ingest {}: HTTP {}".format(payload["lote_id"], resp.status_code))


with _flask_app.app_context():
    _ingest_fixtures()

# ── 2. Iniciar Flask en un thread ─────────────────────────────────────────────

PORT = 15723

def _run_server():
    _flask_app.run(host="127.0.0.1", port=PORT, use_reloader=False, debug=False)

_server_thread = threading.Thread(target=_run_server, daemon=True)
_server_thread.start()
time.sleep(1.5)  # dar tiempo a que levante

# ── 3. Playwright screenshots ─────────────────────────────────────────────────

from playwright.sync_api import sync_playwright

BASE_URL = f"http://127.0.0.1:{PORT}"

TABS = [
    ("resumen",       "#tab-resumen"),
    ("lotes",         "#tab-lotes"),
    ("calendario",    "#tab-calendario"),
    ("bandejas",      "#tab-bandejas"),
    ("prospectos",    "#tab-prospectos"),
    ("configuracion", "#tab-configuracion"),
    ("salud",         "#tab-salud"),
]

VIEWPORTS = [
    ("Desktop", {"width": 1440, "height": 900}),
    ("Mobile",  {"width": 390,  "height": 844}),
]

OUT_DIR = Path(__file__).parent.parent.parent / "capturas"

for vp_name, _ in VIEWPORTS:
    (OUT_DIR / vp_name).mkdir(parents=True, exist_ok=True)

ERRORS = []

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)

    for vp_name, viewport in VIEWPORTS:
        ctx = browser.new_context(
            viewport=viewport,
            locale="es-PE",
        )
        page = ctx.new_page()

        # Con DEBUG=True y DEV_AUTO_LOGIN=true, el primer request loguea al admin.
        # Ir al dashboard directamente
        page.goto(f"{BASE_URL}/campanas/email")
        page.wait_for_load_state("networkidle", timeout=15000)
        time.sleep(1.0)  # esperar renders JS asíncronos

        for idx, (tab_name, tab_sel) in enumerate(TABS, 1):
            try:
                # Hacer clic en la pestaña
                btn = page.locator(tab_sel)
                if btn.count() > 0:
                    btn.click()
                    page.wait_for_load_state("networkidle", timeout=8000)
                    time.sleep(0.8)

                out_path = OUT_DIR / vp_name / f"{idx:02d}_{tab_name}.png"
                page.screenshot(path=str(out_path), full_page=True)
                print(f"  [OK] {vp_name}/{idx:02d}_{tab_name}.png")

            except Exception as e:
                msg = f"  [ERR] {vp_name}/{tab_name}: {e}"
                print(msg)
                ERRORS.append(msg)

        ctx.close()
    browser.close()

print()
if ERRORS:
    print(f"Errores ({len(ERRORS)}):")
    for e in ERRORS:
        print(e)
else:
    print("Todas las capturas generadas sin errores.")

total_caps = sum(1 for f in OUT_DIR.rglob("*.png"))
print(f"Total capturas: {total_caps}  en {OUT_DIR}")

# Limpiar DB temporal
if Path(_DB_PATH).exists():
    Path(_DB_PATH).unlink()
