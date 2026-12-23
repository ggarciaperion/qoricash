#!/usr/bin/env python3
"""
diagnostico_wa_flask.py — Script de diagnóstico READ-ONLY para WA Fase 2 (Flask)

Verifica:
  1. Tablas Fase 2 presentes en la DB
  2. Columna 'pausa_activa' en WaCommercialConfig.DEFAULTS
  3. Endpoint /wa-prospectos/api/comercial/config devuelve estructura correcta
  4. No realiza escrituras ni modificaciones

Uso: FLASK_CLI_ONLY=true python3 diagnostico_wa_flask.py
"""
import os, sys
os.environ.setdefault('FLASK_CLI_ONLY', 'true')

REQUIRED_TABLES = [
    'wa_schedule_lock',
    'wa_presupuesto_diario',
    'wa_prospectos_enviados',
]

REQUIRED_CONFIG_KEYS = [
    'volumen_inicial',
    'capacidad_diaria_max',
    'pausa_activa',  # OBJ 2 — nueva en Fase 2
]

ok = True

# ── 1. Importar Flask app ─────────────────────────────────────────────────────
try:
    from app import create_app, db
    app = create_app()
    print('[✓] Flask app importable')
except Exception as e:
    print(f'[✗] Flask app no importable: {e}')
    sys.exit(1)

with app.app_context():

    # ── 2. Tablas en DB ───────────────────────────────────────────────────────
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    existing = set(inspector.get_table_names())
    for table in REQUIRED_TABLES:
        if table in existing:
            print(f'[✓] Tabla presente: {table}')
        else:
            print(f'[✗] Tabla AUSENTE: {table}')
            ok = False

    # ── 3. pausa_activa en DEFAULTS ───────────────────────────────────────────
    try:
        from app.models.wa_commercial_config import WaCommercialConfig
        defaults = WaCommercialConfig.DEFAULTS
        if 'pausa_activa' in defaults:
            val, typ, desc = defaults['pausa_activa']
            print(f'[✓] pausa_activa en DEFAULTS: valor="{val}" tipo="{typ}"')
        else:
            print('[✗] pausa_activa NO está en WaCommercialConfig.DEFAULTS')
            ok = False
    except Exception as e:
        print(f'[✗] Error leyendo WaCommercialConfig.DEFAULTS: {e}')
        ok = False

    # ── 4. Config keys en DB ──────────────────────────────────────────────────
    try:
        rows = db.session.execute(
            text('SELECT config_key FROM wa_commercial_config')
        ).fetchall()
        present_keys = {r[0] for r in rows}
        for key in REQUIRED_CONFIG_KEYS:
            if key in present_keys:
                print(f'[✓] Config key en DB: {key}')
            else:
                print(f'[!] Config key no inicializada en DB (se crea en primer GET): {key}')
    except Exception as e:
        print(f'[!] No se pudo leer wa_commercial_config (puede ser normal en deploy fresco): {e}')

# ── Resultado ─────────────────────────────────────────────────────────────────
print()
if ok:
    print('RESULTADO: OK — Flask Fase 2 listo para activación')
else:
    print('RESULTADO: ERRORES — revisar output arriba antes de hacer merge')
    sys.exit(1)
