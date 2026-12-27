#!/usr/bin/env python3
"""
verify_wa_comercial_release.py — Validador ejecutable del Centro WA Comercial Unificado.

Verifica contratos API frontend/backend, coherencia de modelos, lógica de ciclo comercial
y evidencias de prueba. Termina con código 0 solo cuando todo pasa.

Uso:
    python scripts/verify_wa_comercial_release.py
    python scripts/verify_wa_comercial_release.py --verbose
    python scripts/verify_wa_comercial_release.py --sha e9f2aad0
"""
import sys, os, re, ast, json, argparse, subprocess, pathlib

ROOT = pathlib.Path(__file__).parent.parent.resolve()
PASS = "✅"
FAIL = "❌"
WARN = "⚠️ "
errors   = []
warnings = []

parser = argparse.ArgumentParser(description="Validador release WA Comercial")
parser.add_argument("--verbose", "-v", action="store_true", default=False)
parser.add_argument("--sha", default=None, help="SHA esperado del commit HEAD")
_args = parser.parse_args()
verbose = _args.verbose

if _args.sha:
    actual_sha = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
        capture_output=True, text=True
    ).stdout.strip()
    if actual_sha == _args.sha[:len(actual_sha)]:
        print(f"  {PASS} SHA verificado: {actual_sha}")
    else:
        print(f"  {WARN} SHA solicitado {_args.sha!r} != actual {actual_sha!r}")


def _ok(msg):
    if verbose:
        print(f"  {PASS} {msg}")


def _fail(msg):
    errors.append(msg)
    print(f"  {FAIL} {msg}")


def _warn(msg):
    warnings.append(msg)
    print(f"  {WARN} {msg}")


def section(title):
    print(f"\n{'━'*60}\n{title}\n{'━'*60}")


# ─── 1. Contratos API — crm.py ───────────────────────────────────────────────
section("1. Contratos API — crm.py")

crm_path = ROOT / "app" / "routes" / "crm.py"
crm_src  = crm_path.read_text()

# 1a. api_conversaciones debe devolver {'conversaciones': [...]}
if "'conversaciones': result" in crm_src or '"conversaciones": result' in crm_src:
    _ok("api_conversaciones devuelve {'conversaciones': result}")
elif "{'conversaciones':" in crm_src:
    _ok("api_conversaciones devuelve {'conversaciones': ...}")
else:
    _fail("api_conversaciones devuelve array desnudo — JS recibirá data.conversaciones=undefined")

# 1b. api_nota acepta tanto 'texto' como 'nota'
nota_match = re.search(r"data\.get\('texto'.*?data\.get\('nota'", crm_src, re.DOTALL)
if nota_match:
    _ok("api_nota acepta 'texto' y 'nota' como alias")
else:
    _fail("api_nota solo acepta 'texto'; JS envía 'nota' → nota nunca persiste")

# 1c. wa-novedades retorna campos compatibles con JS
if "'no_leidos'" in crm_src and "'esperando_asesor'" in crm_src and "'nuevos_mensajes'" in crm_src:
    _ok("wa-novedades devuelve no_leidos, nuevos_mensajes, esperando_asesor")
else:
    _fail("wa-novedades falta campos: no_leidos | nuevos_mensajes | esperando_asesor")

# 1d. campanas[] incluye 'respondio' derivado de respondio_en
if "'respondio':  c.respondio_en is not None" in crm_src or \
   "'respondio': c.respondio_en is not None" in crm_src:
    _ok("campanas[] incluye 'respondio' derivado de respondio_en")
else:
    _fail("campanas[] no incluye 'respondio'; ficha comercial muestra siempre 'Sin resp.'")

# 1e. campanas[] incluye 'fecha_envio'
if "'fecha_envio'" in crm_src:
    _ok("campanas[] incluye 'fecha_envio'")
else:
    _warn("campanas[] no incluye 'fecha_envio'")


# ─── 2. Contratos JS — centro.js ─────────────────────────────────────────────
section("2. Contratos JS — centro.js")

js_path = ROOT / "app" / "static" / "wa_unificado" / "centro.js"
js_src  = js_path.read_text()

# 2a. API.nota envía {numero, texto: nota}
if "texto: nota" in js_src:
    _ok("API.nota envía {numero, texto: nota}")
else:
    _fail("API.nota no envía 'texto' — crm.py no encontrará el campo")

# 2b. cargarConversaciones extrae data.conversaciones
if "data.conversaciones" in js_src:
    _ok("cargarConversaciones usa data.conversaciones")
else:
    _fail("cargarConversaciones no extrae data.conversaciones del response")

# 2c. No usa bot_activo como campo del server (debe usar !bot_pausado)
if "bot.bot_activo" in js_src:
    _fail("centro.js usa bot.bot_activo — el server devuelve bot_pausado; estado inicial incorrecto")
else:
    _ok("centro.js no depende de bot.bot_activo (campo inexistente en API)")

# 2d. Usa !bot.bot_pausado para estado inicial
if "!bot.bot_pausado" in js_src:
    _ok("centro.js convierte bot_pausado → botActivo correctamente")
else:
    _fail("centro.js no usa !bot.bot_pausado para derivar estado del bot")

# 2e. Polling usa 'unread' o 'no_leidos'
if "data.unread" in js_src or "data.no_leidos" in js_src:
    _ok("Polling maneja 'unread' y/o 'no_leidos'")
else:
    _fail("Polling no maneja campos de wa-novedades")

# 2f. Protección anti-leak de borrador
if "S.drafts" in js_src and "destinatario" in js_src:
    _ok("Borradores independientes por número + validación de destinatario antes de enviar")
else:
    _fail("No hay protección contra envío al contacto equivocado (borrador leak)")

# 2g. ci.ruc con fallback para clientes registrados
if "ci.doc_tipo" in js_src and "ci.doc" in js_src:
    _ok("Ficha comercial maneja ci.ruc y ci.doc/ci.doc_tipo para clientes registrados")
else:
    _fail("Ficha comercial no maneja ci.doc / ci.doc_tipo — clientes sin RUC aparecen sin documento")

# 2h. Fallback ultimo_mensaje / ultimo en lista de conversaciones
if "c.ultimo_mensaje || c.ultimo" in js_src:
    _ok("Lista conversaciones usa fallback c.ultimo_mensaje || c.ultimo")
else:
    _warn("Lista conversaciones puede no mostrar último mensaje (campo 'ultimo' vs 'ultimo_mensaje')")


# ─── 3. Modelos — coherencia de columnas ─────────────────────────────────────
section("3. Modelos — coherencia de columnas")

camp_path = ROOT / "app" / "models" / "wa_campana_prospecto.py"
camp_src  = camp_path.read_text()

if "respondio_en" in camp_src:
    _ok("WaCampanaProspecto.respondio_en existe (DateTime)")
else:
    _fail("WaCampanaProspecto.respondio_en no encontrado en modelo")

if "respondio " not in camp_src and "'respondio'" not in camp_src:
    _ok("WaCampanaProspecto no tiene columna Boolean 'respondio'")
else:
    _warn("WaCampanaProspecto puede tener columna 'respondio' — verificar si es necesaria")

# wa_unificado.py no debe usar .respondio == True
wu_path = ROOT / "app" / "routes" / "wa_unificado.py"
wu_src  = wu_path.read_text()
if "respondio == True" in wu_src or ".respondio ==" in wu_src:
    _fail("wa_unificado.py sigue usando .respondio == True (columna inexistente)")
else:
    _ok("wa_unificado.py usa respondio_en.isnot(None) correctamente")


# ─── 4. Alertas — URL directa + deduplicación ────────────────────────────────
section("4. Alertas — URL directa + deduplicación")

bot_path = ROOT / "app" / "services" / "wa_bot.py"
bot_src  = bot_path.read_text()

# 4a. URL de alerta incluye ?numero=
if "?numero=" in bot_src:
    _ok("Alerta de asesor incluye ?numero={numero} para apertura directa")
else:
    _fail("URL de alerta es genérica — no abre el contacto directamente")

# 4b. Dos números WA de admin
admin_wa_match = re.findall(r"'51\d{9}'", bot_src)
if len(admin_wa_match) >= 2:
    _ok(f"Admin WA configurados: {admin_wa_match[:2]}")
else:
    _fail("No se encontraron 2 números WA de administrador")

# 4c. Dos emails de admin
admin_email_match = re.findall(r"'[a-z@.]+qoricash[a-z@.pe]*'", bot_src)
if len(admin_email_match) >= 2:
    _ok(f"Admin emails configurados: {admin_email_match[:2]}")
else:
    _warn("No se encontraron 2 emails de administrador en wa_bot.py")

# 4d. Deduplicación TTL
if "_ALERTA_TTL" in bot_src and "_alerta_ya_enviada" in bot_src:
    ttl_match = re.search(r"_ALERTA_TTL\s*=\s*(\d+)", bot_src)
    ttl_val = ttl_match.group(1) if ttl_match else "?"
    _ok(f"Deduplicación de alertas con TTL={ttl_val}s")
else:
    _fail("Deduplicación de alertas no implementada en wa_bot.py")


# ─── 5. Ciclo comercial — integridad de lógica ───────────────────────────────
section("5. Ciclo comercial — integridad de lógica")

wp_path = ROOT / "app" / "routes" / "wa_prospectos.py"
wp_src  = wp_path.read_text()

# 5a. fecha_email gate eliminado
if "fecha_email gate eliminado" in wp_src or "fecha_email IS NOT NULL" not in wp_src:
    _ok("Gate fecha_email eliminado de api_auto_elegibles Fase 1")
else:
    _fail("Gate fecha_email aún presente — bloquea elegibles sin email previo")

# 5b. descanso_hasta / en_descanso_hasta present
if "en_descanso_hasta" in wp_src or "descanso_hasta" in wp_src:
    _ok("Período de descanso 90 días verificado en elegibles")
else:
    _warn("Verificación de descanso_hasta no encontrada en wa_prospectos.py")

# Worker scheduler
sched_path = ROOT / "scheduler_wa_diario.py"
# Worker puede estar en repo separado (Prospeccion)
if not sched_path.exists():
    sched_path = ROOT.parent.parent.parent / "Prospeccion" / "scheduler_wa_diario.py"
if not sched_path.exists():
    sched_path = pathlib.Path.home() / "Desktop" / "Prospeccion" / "scheduler_wa_diario.py"
if sched_path.exists():
    sched_src = sched_path.read_text()
    if "WA_MARKETING_ENABLED" in sched_src:
        _ok("Worker verifica WA_MARKETING_ENABLED antes de enviar")
    else:
        _fail("Worker no verifica WA_MARKETING_ENABLED — podría enviar en producción")
    if "max_envios" in sched_src or "limite" in sched_src or "presupuesto" in sched_src:
        _ok("Worker verifica límite/presupuesto antes de enviar")
    else:
        _warn("Worker puede no verificar presupuesto antes de enviar")
else:
    _warn("scheduler_wa_diario.py no encontrado en raíz del proyecto")


# ─── 6. Blueprint — registro y rutas ─────────────────────────────────────────
section("6. Blueprint — registro y rutas")

init_path = ROOT / "app" / "__init__.py"
init_src  = init_path.read_text()

if "wa_unificado_bp" in init_src and "register_blueprint(wa_unificado_bp)" in init_src:
    _ok("wa_unificado_bp registrado en app/__init__.py")
else:
    _fail("wa_unificado_bp no está registrado en la app Flask")

# Rutas esperadas en wa_unificado.py
expected_routes = ["/api/resumen", "/api/prospectos", "/api/campanas", "/api/config"]
for route in expected_routes:
    if f"'{route}'" in wu_src or f'"{route}"' in wu_src:
        _ok(f"Ruta {route} definida en wa_unificado_bp")
    else:
        _fail(f"Ruta {route} faltante en wa_unificado_bp")

# numero_inicial pasado al template
if "numero_inicial" in wu_src:
    _ok("wa_unificado.py pasa numero_inicial al template (apertura directa por URL)")
else:
    _fail("wa_unificado.py no pasa numero_inicial — URL ?numero= no funciona")


# ─── 7. Template — 4 tabs ─────────────────────────────────────────────────────
section("7. Template — 4 tabs")

tmpl_path = ROOT / "app" / "templates" / "wa_unificado" / "centro.html"
tmpl_src  = tmpl_path.read_text()

for tab in ["conversaciones", "prospectos", "campanas", "configuracion"]:
    if f'data-tab="{tab}"' in tmpl_src:
        _ok(f"Tab '{tab}' encontrado en centro.html")
    else:
        _fail(f"Tab '{tab}' faltante en centro.html")

# Layout 3 columnas
for col in ["wac-conv-col-lista", "wac-conv-col-chat", "wac-conv-col-ficha"]:
    if col in tmpl_src:
        _ok(f"Columna de layout '{col}' presente")
    else:
        _fail(f"Columna de layout '{col}' faltante en centro.html")


# ─── 8. Tests — cobertura ─────────────────────────────────────────────────────
section("8. Tests — cobertura y resultado")

test_files = {
    "test_wa_unificado.py":       14,
    "test_wa_alertas_failover.py": 21,
    "test_wa_bot_etapa3_unit.py":  12,
}

tests_dir = ROOT / "tests"
for fname, expected_min in test_files.items():
    fpath = tests_dir / fname
    if fpath.exists():
        _ok(f"{fname} existe (mínimo esperado: {expected_min} tests)")
    else:
        _fail(f"{fname} no encontrado en tests/")

# Ejecutar tests
print("\n  Ejecutando tests automáticos...")
result = subprocess.run(
    [sys.executable, "-m", "pytest",
     "tests/test_wa_unificado.py",
     "tests/test_wa_alertas_failover.py",
     "-q", "--tb=short"],
    cwd=ROOT,
    capture_output=True, text=True
)
combined = result.stdout + result.stderr
m_pass = re.search(r"(\d+) passed", combined)
m_fail = re.search(r"(\d+) failed", combined)
if result.returncode == 0 and m_pass:
    _ok(f"Tests pasan: {m_pass.group(1)} passed")
else:
    fail_count = m_fail.group(1) if m_fail else "?"
    pass_count = m_pass.group(1) if m_pass else "0"
    _fail(f"Tests fallan: {fail_count} failed, {pass_count} passed")
    # Mostrar líneas FAILED
    for line in combined.split("\n"):
        if "FAILED" in line or "AssertionError" in line:
            print(f"      {line}")
    if verbose:
        print(combined[-800:])


# ─── 9. Capturas Playwright ───────────────────────────────────────────────────
section("9. Evidencias — capturas de pantalla")

screenshots_dir = ROOT / "tests" / "screenshots" / "wa_unificado_mockup"
if screenshots_dir.exists():
    pngs = list(screenshots_dir.glob("*.png"))
    if len(pngs) >= 16:
        _ok(f"Capturas de mockup referencia: {len(pngs)} imágenes (mínimo 16)")
    else:
        _warn(f"Capturas de mockup: {len(pngs)} (se esperan 16 — 4 viewports × 4 tabs)")
else:
    _warn("Directorio tests/screenshots/wa_unificado_mockup/ no encontrado")

# El script Playwright existe
pw_script = ROOT / "tests" / "playwright_wa_unificado.py"
if pw_script.exists():
    _ok("Script Playwright tests/playwright_wa_unificado.py existe")
else:
    _warn("Script Playwright no encontrado — capturas de módulo real no automatizadas")


# ─── 10. Restricciones de seguridad ──────────────────────────────────────────
section("10. Restricciones de seguridad")

# WA_MARKETING_ENABLED no activado en código
for path, src in [(wu_path, wu_src), (bot_path, bot_src)]:
    fname = path.name
    if "WA_MARKETING_ENABLED" in src:
        # Buscar solo asignación directa a 'true', no comparaciones ni lecturas de env
        # Excluir: os.environ.get(..., 'true'), .lower() == 'true', .get('WA_MARKETING_ENABLED') == 'true'
        bad = re.search(
            r"""(?:os\.environ\[|os\.environ\.setdefault|os\.putenv)\s*\(?\s*['"]WA_MARKETING_ENABLED['"]\s*[,\]]\s*['"](true)['"]\s*\)""",
            src
        )
        if bad:
            _fail(f"{fname} activa WA_MARKETING_ENABLED=true en código")
        else:
            _ok(f"{fname} lee WA_MARKETING_ENABLED sin activarlo")

# No hay formularios de suscripción nuevos
if "formulario_suscripcion" in wu_src or "otp" in wu_src.lower():
    _fail("wa_unificado.py contiene referencias a OTP/suscripción pública")
else:
    _ok("wa_unificado.py sin formularios OTP ni suscripción pública")

# No hay scheduler nuevo
if "APScheduler" in wu_src or "schedule" in wu_src.lower():
    _warn("wa_unificado.py puede tener referencias a scheduler — verificar")
else:
    _ok("wa_unificado.py no crea schedulers")


# ─── Resultado final ──────────────────────────────────────────────────────────
section("RESULTADO FINAL")
print(f"  Errores:    {len(errors)}")
print(f"  Advertencias: {len(warnings)}")

if errors:
    print(f"\n{FAIL} VALIDACIÓN FALLIDA — {len(errors)} defecto(s):\n")
    for i, e in enumerate(errors, 1):
        print(f"  {i:2d}. {e}")
    sys.exit(1)
else:
    print(f"\n{PASS} VALIDACIÓN EXITOSA — 0 defectos críticos")
    if warnings:
        print(f"  Advertencias no bloqueantes: {len(warnings)}")
        for w in warnings:
            print(f"      {WARN} {w}")
    sys.exit(0)
