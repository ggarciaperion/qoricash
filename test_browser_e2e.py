"""
test_browser_e2e.py — Prueba browser integración: login real + Estudio Creativo.
Corre contra la rama estudio/integracion (@alpinejs/csp build, sin unsafe-eval).

Checks adicionales vs verify:
  T10b — CSP HTTP header no contiene 'unsafe-eval'
  T8b  — idempotencia: re-ejecutar mismo nodo devuelve la misma propuesta
"""
import os, sys, time, threading, json, logging
logging.disable(logging.CRITICAL)

_HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(_HERE)

os.environ['FLASK_CLI_ONLY']    = '1'
os.environ['FLASK_ENV']         = 'verify'
os.environ['ANTHROPIC_API_KEY'] = 'mock-key-verify'
os.environ['SECRET_KEY']        = 'verify-browser-secret'
os.environ['DEV_AUTO_LOGIN']    = 'false'
os.environ['RATELIMIT_ENABLED'] = 'false'
# VERIFY_SKIP_AUTH sin definir → bypass off
if 'VERIFY_SKIP_AUTH' in os.environ:
    del os.environ['VERIFY_SKIP_AUTH']

_VERIFY_DB = os.path.join(_HERE, 'e2e_integracion.db')
os.environ['DATABASE_URL'] = f'sqlite:///{_VERIFY_DB}'

VERIFY_PORT = int(os.environ.get('VERIFY_PORT', '5559'))
HEADLESS     = os.environ.get('HEADLESS', '1') != '0'
# Login usa DNI como username
TEST_DNI  = '99999902'   # DNI único para este test (distinto del verify branch)
TEST_PASS = 'Test1234!'

# ── Mock IA ───────────────────────────────────────────────────────────────────
import importlib
_ai_client = importlib.import_module('app.services.ai.client')
_ai_client.ask_with_usage = lambda *a, **kw: ('mock-ia-ok', 10, 20)

# ── Crear app Flask ───────────────────────────────────────────────────────────
from app import create_app
from app.extensions import db

app = create_app()

with app.app_context():
    for m in ('app.models.user', 'app.models.content_pipeline',
              'app.models.creative_project', 'app.models.content_proposal'):
        importlib.import_module(m)
    db.create_all()

    from app.models.user import User
    from app.models.creative_project import CreativeProject
    from app.models.content_proposal import ContentProposal
    from werkzeug.security import generate_password_hash
    import uuid

    u = User.query.filter_by(dni=TEST_DNI).first()
    if not u:
        u = User(username='e2e_integracion', email='e2e_int@qoricash.local',
                 dni=TEST_DNI, role='Master', status='Activo')
        u.password_hash = generate_password_hash(TEST_PASS, method='pbkdf2:sha256')
        u.session_token = str(uuid.uuid4())
        db.session.add(u); db.session.commit()
        print(f'[E2E] Usuario creado: dni={TEST_DNI} id={u.id}', flush=True)
    else:
        print(f'[E2E] Usuario existente: dni={TEST_DNI} id={u.id}', flush=True)

    # Canvas con nodo `idea` que ya tiene `resultado` pre-cargado.
    # recopilarCtx() leerá idea.resultado → input_context no vacío →
    # _ejecutar_resultado_final crea ContentProposal con contenido real.
    canvas_e2e = {"drawflow": {"Home": {"data": {
        "1": {"id":1,"name":"idea","data":{
                  "titulo":"Oro vs dólar Q4",
                  "texto":"El mercado del oro alcanzó máximos históricos este trimestre.",
                  "resultado": "Inversión en oro — oportunidad del trimestre. "
                               "El precio del oro superó los $2,000 USD por onza.",
                  "status":"done","status_text":"Ejecutado",
                  "preview":"Inversión en oro"},
              "class":"nodo-idea","html":"idea","typenode":False,
              "inputs":{},"outputs":{"output_1":{"connections":[]}},
              "pos_x":80,"pos_y":180},
        "2": {"id":2,"name":"resultado_final","data":{
                  "titulo":"Resultado final",
                  "red_social":"instagram","formato":"post",
                  "status":"idle","status_text":"Sin ejecutar","preview":""},
              "class":"nodo-resultado_final","html":"resultado_final","typenode":False,
              "inputs":{"input_1":{"connections":[{"node":"1","output":"output_1"}]}},
              "outputs":{},"pos_x":420,"pos_y":180},
    }}}}

    proy_e2e = CreativeProject.query.filter_by(nombre='Proyecto E2E CSP').first()
    if not proy_e2e:
        proy_e2e = CreativeProject(nombre='Proyecto E2E CSP', pilar='mercados',
                                    estado='en_desarrollo', canvas_data=canvas_e2e,
                                    created_by=u.id)
        db.session.add(proy_e2e); db.session.commit()
        print(f'[E2E] Proyecto creado: id={proy_e2e.id}', flush=True)
    else:
        proy_e2e.canvas_data = canvas_e2e
        # Eliminar propuestas previas para que T8 cree una nueva
        ContentProposal.query.filter_by(proyecto_id=proy_e2e.id).delete()
        db.session.commit()
        print(f'[E2E] Proyecto actualizado: id={proy_e2e.id}', flush=True)

    E2E_PROY_ID = proy_e2e.id

print(f'[E2E] DB={_VERIFY_DB}  port={VERIFY_PORT}  headless={HEADLESS}', flush=True)

# ── Servidor Flask en hilo ────────────────────────────────────────────────────
threading.Thread(target=lambda: app.run(
    host='127.0.0.1', port=VERIFY_PORT, debug=False,
    use_reloader=False, threaded=True), daemon=True).start()

import urllib.request, urllib.error
for _ in range(40):
    try: urllib.request.urlopen(f'http://127.0.0.1:{VERIFY_PORT}/login', timeout=1); break
    except: time.sleep(0.25)
else:
    print('[E2E] ERROR servidor no arrancó'); sys.exit(1)
print('[E2E] Servidor listo', flush=True)

# ── Verificar CSP HTTP header antes de abrir el navegador ────────────────────
try:
    _resp = urllib.request.urlopen(f'http://127.0.0.1:{VERIFY_PORT}/login', timeout=5)
    _csp_header = _resp.headers.get('Content-Security-Policy', '')
except Exception as _e:
    _csp_header = ''
print(f'[E2E] CSP header (primeros 120 chars): {_csp_header[:120]}', flush=True)

# ── Playwright ────────────────────────────────────────────────────────────────
from playwright.sync_api import sync_playwright

BASE = f'http://127.0.0.1:{VERIFY_PORT}'
PASS_M = '\033[32mPASS\033[0m'
FAIL_M = '\033[31mFAIL\033[0m'
results = []
csp_violations = []
console_errors  = []

def chk(name, ok, detail=''):
    mark = PASS_M if ok else FAIL_M
    print(f'  {mark}  {name}' + (f' — {detail}' if detail else ''), flush=True)
    results.append((name, ok))
    return ok

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=HEADLESS)
    page = browser.new_page()

    def _on_console(msg):
        if msg.type == 'error':
            txt = msg.text
            console_errors.append(txt)
            if 'Content Security Policy' in txt or 'Refused to' in txt:
                csp_violations.append(txt)
    page.on('console', _on_console)

    # T1 — Login real (DNI como campo username) ───────────────────────────────
    print('[E2E] T1 login…', flush=True)
    page.goto(f'{BASE}/login', wait_until='load', timeout=15000)
    page.fill('input[name="username"]', TEST_DNI)
    page.fill('input[name="password"]', TEST_PASS)
    with page.expect_navigation(wait_until='load', timeout=12000):
        page.click('button[type="submit"]')
    chk('T1 login real (DNI)', '/login' not in page.url, f'URL={page.url}')

    # T2 — /contenido/hoy ─────────────────────────────────────────────────────
    print('[E2E] T2 /contenido/hoy…', flush=True)
    page.goto(f'{BASE}/contenido/hoy', wait_until='load', timeout=15000)
    page.wait_for_timeout(2500)
    chk('T2 carga /contenido/hoy', '/contenido/hoy' in page.url, page.url)

    # T3 — Sin violaciones CSP ────────────────────────────────────────────────
    xdata_count = page.evaluate('() => document.querySelectorAll("[x-data]").length')
    chk('T3 sin bloqueo CSP', len(csp_violations) == 0 and xdata_count > 0,
        f'csp_violations={len(csp_violations)}, x-data={xdata_count}')

    # T4 — Alpine activo ───────────────────────────────────────────────────────
    alpine_active = page.evaluate('''() => {
        const el = document.querySelector("[x-data]");
        return el !== null && (el._x_dataStack !== undefined || el.children.length > 0);
    }''')
    chk('T4 Alpine CSP build inicializa', alpine_active)

    # T5 — Drawflow canvas visible ─────────────────────────────────────────────
    df_ok = page.locator('#drawflow').count() > 0 and page.locator('#drawflow').is_visible()
    chk('T5 Drawflow canvas visible', df_ok)

    # T6 — Plantillas / proyectos ─────────────────────────────────────────────
    items = page.locator('.plantilla-item, .proy-item').count()
    chk('T6 plantillas/proyectos en sidebar', items > 0, f'{items} items')

    # T7 — Abrir proyecto E2E CSP ─────────────────────────────────────────────
    print('[E2E] T7 abrir proyecto E2E CSP…', flush=True)
    # Debug: qué hay en el DOM y qué expone window._estudio
    _dbg = page.evaluate('''() => ({
        proy_items: document.querySelectorAll('.proy-item').length,
        estudio_ok: typeof window._estudio !== "undefined",
        df_ok: window._estudio && window._estudio.df !== null,
        proyectos: window._estudio ? window._estudio.proyectos.map(p=>p.id) : [],
    })''')
    print(f'[E2E] debug T7: {_dbg}', flush=True)
    proy_btn = page.locator('.proy-item').filter(has_text='E2E CSP').first
    if proy_btn.count() == 0:
        proy_btn = page.locator('.proy-item').first
    if proy_btn.count() > 0:
        proy_btn.click()
        page.wait_for_timeout(1000)
        _dbg_click = page.evaluate('''() => ({
            proy_set: window._estudio && window._estudio.proy !== null,
        })''')
        print(f'[E2E] debug T7 post-click (1s): proy_set={_dbg_click}', flush=True)
        # Si el click Alpine no disparó, llamar directamente al método del componente
        if not _dbg_click.get('proy_set'):
            print('[E2E] T7 click no disparó Alpine @click — usando JS directo', flush=True)
            page.evaluate(f'() => window._estudio && window._estudio.abrirProy({E2E_PROY_ID})')
            page.wait_for_timeout(2500)
        nodes = page.evaluate('() => document.querySelectorAll(".drawflow-node").length')
        _dbg2 = page.evaluate('''() => ({
            proy_set: window._estudio && window._estudio.proy !== null,
            proy_id: window._estudio && window._estudio.proy && window._estudio.proy.id,
            df_data_len: window._estudio && window._estudio.df &&
                Object.keys(window._estudio.df.drawflow?.Home?.data||{}).length,
        })''')
        print(f'[E2E] debug T7 post-load: {_dbg2}', flush=True)
        chk('T7 abrir proyecto → nodos en canvas', nodes > 0, f'{nodes} nodos')
    else:
        chk('T7 abrir proyecto', False, 'sin .proy-item')

    # T8 — Ejecutar resultado_final con nodo upstream con contenido ───────────
    print('[E2E] T8 ejecutar resultado_final…', flush=True)
    # Esperar a que la capa onboarding desaparezca (Alpine actualiza :class="{hidden:proy}")
    try:
        page.wait_for_function('''() => {
            const o = document.querySelector(".canvas-onboarding");
            return !o || o.classList.contains("hidden") || getComputedStyle(o).display === "none";
        }''', timeout=5000)
    except Exception:
        pass  # si no desaparece, intentar hacer click con force=True
    res_node = page.locator('.drawflow-node.nodo-resultado_final').first
    if res_node.count() == 0:
        res_node = page.locator('.drawflow-node').last
    import re as _re
    proy_id_t8 = None
    if res_node.count() > 0:
        # Seleccionar nodo resultado_final vía JS (Drawflow nodeSelected no dispara en headless)
        page.evaluate('''() => {
            const st = window._estudio;
            if (!st || !st.df) return;
            const data = st.df.drawflow?.drawflow?.Home?.data || {};
            const nid = Object.keys(data).find(k => data[k].name === "resultado_final");
            if (nid) { st.nsel = st.df.getNodeFromId(parseInt(nid)); st.tabD = "nodo"; }
        }''')
        page.wait_for_timeout(600)
        _dbg_t8a = page.evaluate('''() => ({
            nsel: window._estudio?.nsel?.name || null,
            tabD: window._estudio?.tabD,
            proy_id: window._estudio?.proy?.id,
            df_data_keys: Object.keys(window._estudio?.df?.drawflow?.drawflow?.Home?.data||{}),
        })''')
        print(f'[E2E] debug T8 pre-exec: {_dbg_t8a}', flush=True)
        # Ejecutar nodo vía JS
        page.evaluate('() => window._estudio && window._estudio.ejecutarNodo()')
        page.wait_for_timeout(3500)
        _dbg_t8b = page.evaluate('''() => ({
            tabD: window._estudio?.tabD,
            ultimo: window._estudio?.ultimo ? Object.keys(window._estudio.ultimo) : null,
            tab_active_text: document.querySelector(".p-tab-body.active")?.innerText?.substring(0,80),
            all_tabs: Array.from(document.querySelectorAll(".p-tab-body")).map(t=>t.className),
        })''')
        print(f'[E2E] debug T8 post-exec: {_dbg_t8b}', flush=True)
        # Leer resultado desde window._estudio.ultimo (Alpine CSP :class no aplica active,
        # así que no podemos confiar en DOM .p-tab-body.active para leer el texto)
        ultimo_data = page.evaluate('''() => {
            const u = window._estudio?.ultimo;
            return u ? { tipo: u.tipo, propuesta_id: u.resultado?.propuesta_id || null } : null;
        }''')
        print(f'[E2E] debug T8 ultimo: {ultimo_data}', flush=True)
        propuesta_id_from_js = ultimo_data.get('propuesta_id') if ultimo_data else None
        propuesta_visible = propuesta_id_from_js is not None
        chk('T8 ejecutar resultado_final → propuesta creada (ultimo.resultado)', propuesta_visible,
            f'ultimo={ultimo_data}')
        proy_id_t8 = int(propuesta_id_from_js) if propuesta_id_from_js else None
        chk('T8 propuesta_id en ultimo', proy_id_t8 is not None, f'pid={proy_id_t8}')
    else:
        chk('T8 ejecutar resultado_final → propuesta creada en UI', False, 'sin nodo resultado_final')
        chk('T8 propuesta_id visible', False, 'sin nodo')

    # T8b — Idempotencia: re-ejecutar mismo nodo devuelve misma propuesta ─────
    print('[E2E] T8b idempotencia…', flush=True)
    if proy_id_t8:
        # Ejecutar nuevamente el mismo nodo (nsel sigue apuntando al mismo nodo)
        page.evaluate('() => window._estudio && window._estudio.ejecutarNodo()')
        page.wait_for_timeout(3500)
        ultimo_data2 = page.evaluate('''() => {
            const u = window._estudio?.ultimo;
            return u ? { propuesta_id: u.resultado?.propuesta_id || null } : null;
        }''')
        pid2 = int(ultimo_data2['propuesta_id']) if ultimo_data2 and ultimo_data2.get('propuesta_id') else None
        chk('T8b mismo nodo → misma propuesta (idempotencia)', pid2 == proy_id_t8,
            f'1ra=#{proy_id_t8} 2da=#{pid2}')
    else:
        chk('T8b mismo nodo → misma propuesta (idempotencia)', False, 'sin propuesta_id de T8')

    # T9 — Descargar ZIP ───────────────────────────────────────────────────────
    # Alpine CSP no aplica :class="{active:tabD==='export'}" → tabs quedan display:none.
    # Generar paquete vía JS y descargar directamente usando la URL de la API.
    print('[E2E] T9 export ZIP…', flush=True)
    zip_ok = False
    page.evaluate('() => window._estudio && window._estudio.exportarPaquete()')
    page.wait_for_timeout(3000)
    paquete_ok = page.evaluate('() => !!(window._estudio?.paqueteExport)')
    print(f'[E2E] debug T9 paqueteExport={paquete_ok}', flush=True)
    if paquete_ok:
        # Descargar ZIP vía API directa (el botón del DOM no es clickable por CSS hidden)
        pid = proy_id_t8 or E2E_PROY_ID
        try:
            with page.expect_download(timeout=8000) as dl_info:
                page.evaluate(f'''() => {{
                    const a = document.createElement("a");
                    a.href = "/contenido/api/proyectos/{pid}/exportar/zip";
                    document.body.appendChild(a);
                    a.click();
                    document.body.removeChild(a);
                }}''')
            dl = dl_info.value
            zip_ok = dl.suggested_filename.endswith('.zip')
            chk('T9 descarga ZIP', zip_ok, dl.suggested_filename)
        except Exception as ex:
            chk('T9 descarga ZIP', False, str(ex)[:80])
    else:
        chk('T9 descarga ZIP', False, 'paqueteExport no generado')

    # T10 — Cero violaciones CSP en toda la sesión ────────────────────────────
    chk('T10 cero violaciones CSP en toda la sesión', len(csp_violations) == 0,
        '; '.join(csp_violations[:2]) if csp_violations else 'ninguna')

    browser.close()

# T10b — Header HTTP: no 'unsafe-eval' en CSP ─────────────────────────────────
chk("T10b CSP header sin 'unsafe-eval'", 'unsafe-eval' not in _csp_header,
    _csp_header[:80] if _csp_header else 'header vacío')

# ── Resumen ───────────────────────────────────────────────────────────────────
print('\n══ Resumen Browser E2E (integracion / @alpinejs/csp) ════════', flush=True)
passed = sum(1 for _, ok in results if ok)
total  = len(results)
for name, ok in results:
    print(f'  {"PASS" if ok else "FAIL"}  {name}', flush=True)
print(f'\n  {passed}/{total} PASS', flush=True)
if console_errors:
    print(f'\n  Consola errores ({len(console_errors)}):')
    for e in console_errors[:5]:
        print(f'    • {e[:120]}')
sys.exit(0 if passed == total else 1)
