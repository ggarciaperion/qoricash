"""
QORICASH — CENTRO DE CAMPAÑAS EMAIL
Servidor local de pruebas — Fase 14C

Sirve los templates reales de app/templates/campanas_email/
sin modificar el registro global de Flask.

Uso:
    cd /ruta/a/qoricash-campanas-frontend
    python3 tests/campanas_email_frontend/server.py

URL local: http://localhost:3018

IMPORTANTE:
- Este servidor es SOLO para pruebas visuales y funcionales locales.
- No conecta a base de datos real.
- No envía emails.
- No modifica ningún dato de producción.
- Usar flask run en la app principal para pruebas de integración real.
"""

import os
import sys
from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parents[2]          # raíz del repo
TEMPLATES_APP  = ROOT / "app" / "templates"          # templates reales
TEMPLATES_LOCAL= Path(__file__).parent / "templates" # base_local.html
STATIC_DIR     = ROOT / "app" / "static"             # static real

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))  # permite: from campanas_email_frontend import ...

# ── Mock data ──────────────────────────────────────────────────────────
from campanas_email_frontend import api_mock as mock

from flask import (
    Flask, render_template, jsonify, request,
    redirect, url_for, session,
)

# ── Flask app ──────────────────────────────────────────────────────
app = Flask(
    __name__,
    template_folder=str(TEMPLATES_APP),
    static_folder=str(STATIC_DIR),
    static_url_path="/static",
)
app.secret_key = "cc-test-local-dev-only"

# Registrar directorio de templates locales (para base_local.html)
app.jinja_loader.searchpath.insert(
    0, str(TEMPLATES_LOCAL)
)

# ── Autenticación mínima para test ────────────────────────────────
class _FakeUser:
    is_authenticated = True
    role = "Master"
    username = "demo_user"

@app.context_processor
def _inject_user():
    return {"current_user": _FakeUser()}

@app.context_processor
def _inject_helpers():
    from datetime import datetime
    return {"now": datetime.now}

# ── Ruta principal ─────────────────────────────────────────────────
@app.route("/campanas/email")
@app.route("/campanas/email/")
def campanas_index():
    paused = mock.is_paused()
    return render_template(
        "campanas_email/index.html",
        cc_mode="demo",
        cc_mes="Diciembre 2026",
        cc_jornadas_completadas=8,
        cc_jornadas_totales=21,
        cc_write_enabled=True,
    )

@app.route("/")
def index():
    return redirect(url_for("campanas_index"))

# ── API MOCK — /api/campanas/* ─────────────────────────────────────
@app.route("/api/campanas/status")
def api_status():
    data = dict(mock.STATUS)
    data["campaign_paused"] = mock.is_paused()
    return jsonify(data)

@app.route("/api/campanas/metricas")
def api_metricas():
    return jsonify(mock.METRICAS)

@app.route("/api/campanas/lotes")
def api_lotes():
    return jsonify(mock.LOTES)

@app.route("/api/campanas/calendario")
def api_calendario():
    return jsonify(mock.CALENDARIO)

@app.route("/api/campanas/bandejas")
def api_bandejas():
    return jsonify(mock.BANDEJAS)

@app.route("/api/campanas/prospectos")
def api_prospectos():
    page     = int(request.args.get("page", 1))
    per_page = int(request.args.get("per_page", 20))
    estado   = request.args.get("estado", "")
    lote     = request.args.get("lote", "")
    q        = request.args.get("q", "")
    return jsonify(mock.get_prospectos(page, per_page, estado, lote, q))

@app.route("/api/campanas/prospectos/<int:pid>")
def api_prospecto_detail(pid):
    p = mock.get_prospecto(pid)
    if not p:
        return jsonify({"error": "No encontrado"}), 404
    return jsonify(p)

@app.route("/api/campanas/config")
def api_config():
    return jsonify(mock.CONFIG)

@app.route("/api/campanas/salud")
def api_salud():
    return jsonify(mock.SALUD)

@app.route("/api/campanas/alertas")
def api_alertas():
    return jsonify(mock.ALERTAS)

@app.route("/api/campanas/entregabilidad")
def api_entregabilidad():
    return jsonify(mock.ENTREGABILIDAD)

@app.route("/api/campanas/concentracion")
def api_concentracion():
    return jsonify(mock.CONCENTRACION)

# ── Control: pausa / reanudación ──────────────────────────────────
@app.route("/api/campanas/pausa", methods=["POST"])
def api_pausa():
    return jsonify(mock.pause_campaign())

@app.route("/api/campanas/reanudar", methods=["POST"])
def api_reanudar():
    return jsonify(mock.resume_campaign())

# ── Stubs de URLs requeridos por base.html ─────────────────────────
@app.route("/dashboard/")
def dashboard_index():
    return redirect(url_for("campanas_index"))

@app.route("/static/images/logo.png")
def logo_stub():
    # Devuelve placeholder si no existe el logo
    from flask import Response
    return Response(b"", mimetype="image/png")

# ── Helpers de base.html que no queremos romper ────────────────────
@app.context_processor
def _csrf():
    def csrf_token(): return "demo-csrf-token"
    return {"csrf_token": csrf_token}


# ── Dev server ─────────────────────────────────────────────────────
if __name__ == "__main__":
    port = int(os.environ.get("CC_PORT", 3018))
    print(f"\n  Centro de Campañas — test server")
    print(f"  → http://localhost:{port}/campanas/email")
    print(f"  → Modo: DEMO (datos simulados)")
    print(f"  → Ctrl+C para detener\n")
    app.run(debug=True, port=port, use_reloader=True)
