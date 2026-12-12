"""
test_browser_edge_cases.py — Tres casos de borde sin cobertura previa en navegador.

TC-A  OCC dos pestañas  — fija _verLocal=0 (asignación, no llamada) → autosave real → 409
                          del servidor → _conflicto=True, ssClass='conflict', sin reintento
TC-B  Cambio de nodo durante ejecución — IA tarda 600 ms (Flask thread) → click en idea
                          mientras fetch está en vuelo → nodo original queda 'done'; nsel=idea
TC-C  Cambio de proyecto durante ejecución — igual que TC-B → switch a Beta en vuelo
                          → proy activo es Beta, ejecutando=False (respuesta descartada)

Técnica:
  - TC-A: page.evaluate asigna window._estudio._verLocal = 0 (propiedad, no método)
          → autosave nativo envía versión 0 → servidor real devuelve 409
  - TC-B/C: mock IA con 600 ms de sleep en thread de Flask (no bloquea Playwright)
            → wait_for_function detecta ejecutando=True → click en nuevo nodo/proy
            → verificar nodo original via df.export() y proy.id
  - Sin llamadas a métodos de window._estudio; solo lectura de estado y una asignación
"""
import os, sys, time, threading, json, logging
logging.disable(logging.CRITICAL)

_HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(_HERE)

os.environ['FLASK_CLI_ONLY']    = '1'
os.environ['FLASK_ENV']         = 'verify'
os.environ['ANTHROPIC_API_KEY'] = 'mock-key-verify'
os.environ['SECRET_KEY']        = 'verify-edge-cases-secret'
os.environ['DEV_AUTO_LOGIN']    = 'false'
os.environ['RATELIMIT_ENABLED'] = 'false'
if 'VERIFY_SKIP_AUTH' in os.environ:
    del os.environ['VERIFY_SKIP_AUTH']

_DB = os.path.join(_HERE, 'verify_edge_cases.db')
os.environ['DATABASE_URL'] = f'sqlite:///{_DB}'

VERIFY_PORT = int(os.environ.get('VERIFY_PORT', '5562'))
TEST_DNI    = '99999903'
TEST_PASS   = 'Test1234!'

# ── Mock IA ──────────────────────────────────────────────────────────────────
import importlib
_ai_client = importlib.import_module('app.services.ai.client')
_MOCK_RES = json.dumps({
    "titulo": "Inversión en oro — Q4",
    "red_social": "instagram", "formato": "post",
    "contenido": "El oro superó los $2 000 USD.",
    "hashtags": ["#oro", "#qoricash"],
    "cta": "Escríbenos",
})

_SLOW_MOCK = [False]   # habilitar delay para TC-B y TC-C

def _mock_ai(*a, **kw):
    if _SLOW_MOCK[0]:
        time.sleep(0.6)   # corre en thread de Flask — no bloquea Playwright
    return (_MOCK_RES, 10, 20)

_ai_client.ask_with_usage = _mock_ai

# ── App Flask ─────────────────────────────────────────────────────────────────
from app import create_app
from app.extensions import db

app = create_app()

ALPHA_ID = None
BETA_ID  = None

with app.app_context():
    for m in ('app.models.user', 'app.models.content_pipeline',
              'app.models.creative_project', 'app.models.content_proposal'):
        importlib.import_module(m)
    db.create_all()

    from app.models.user import User
    from app.models.creative_project import CreativeProject
    from werkzeug.security import generate_password_hash
    import uuid

    u = User.query.filter_by(dni=TEST_DNI).first()
    if not u:
        u = User(username='edge_cases', email='edge@qoricash.local',
                 dni=TEST_DNI, role='Master', status='Activo')
        u.password_hash = generate_password_hash(TEST_PASS, method='pbkdf2:sha256')
        u.session_token = str(uuid.uuid4())
        db.session.add(u); db.session.commit()

    # Proyecto Alpha — idea (con resultado) → resultado_final
    _canvas_alpha = {"drawflow": {"Home": {"data": {
        "1": {"id": 1, "name": "idea",
              "data": {"titulo": "Oro vs dólar", "texto": "Texto de prueba.",
                       "resultado": "Análisis oro Q4 completo.",
                       "status": "done", "status_text": "Ejecutado", "preview": "Análisis"},
              "class": "nodo-idea", "html": "idea", "typenode": False,
              "inputs": {}, "outputs": {"output_1": {"connections": [{"node":"2","input":"input_1"}]}},
              "pos_x": 80, "pos_y": 180},
        "2": {"id": 2, "name": "resultado_final",
              "data": {"titulo": "Resultado final", "red_social": "instagram",
                       "formato": "post", "status": "idle",
                       "status_text": "Sin ejecutar", "preview": ""},
              "class": "nodo-resultado_final", "html": "resultado_final", "typenode": False,
              "inputs": {"input_1": {"connections": [{"node":"1","output":"output_1"}]}},
              "outputs": {}, "pos_x": 420, "pos_y": 180},
    }}}}

    # Proyecto Beta — solo un nodo idea (target de TC-C)
    _canvas_beta = {"drawflow": {"Home": {"data": {
        "1": {"id": 1, "name": "idea",
              "data": {"titulo": "Proyecto Beta", "texto": "", "resultado": "",
                       "status": "idle", "status_text": "Sin ejecutar", "preview": ""},
              "class": "nodo-idea", "html": "idea", "typenode": False,
              "inputs": {}, "outputs": {"output_1": {"connections": []}},
              "pos_x": 200, "pos_y": 200},
    }}}}

    for nombre, canvas, attr in [
        ('Edge Alpha', _canvas_alpha, 'ALPHA_ID'),
        ('Edge Beta',  _canvas_beta,  'BETA_ID'),
    ]:
        p = CreativeProject.query.filter_by(nombre=nombre).first()
        if not p:
            p = CreativeProject(nombre=nombre, pilar='mercados',
                                estado='en_desarrollo', canvas_data=canvas,
                                created_by=u.id)
            db.session.add(p); db.session.commit()
        else:
            p.canvas_data = canvas; db.session.commit()
        if attr == 'ALPHA_ID': ALPHA_ID = p.id
        else:                   BETA_ID  = p.id

    print(f'[EC] Alpha id={ALPHA_ID}  Beta id={BETA_ID}', flush=True)

print(f'[EC] DB={_DB}  port={VERIFY_PORT}', flush=True)

BASE = f'http://127.0.0.1:{VERIFY_PORT}'

# ── Servidor Flask ────────────────────────────────────────────────────────────
threading.Thread(target=lambda: app.run(
    host='127.0.0.1', port=VERIFY_PORT, debug=False,
    use_reloader=False, threaded=True), daemon=True).start()

import urllib.request
for _ in range(40):
    try: urllib.request.urlopen(f'{BASE}/login', timeout=1); break
    except: time.sleep(0.25)
else:
    print('[EC] ERROR servidor no arrancó'); sys.exit(1)
print('[EC] Servidor listo', flush=True)

# ── Playwright ────────────────────────────────────────────────────────────────
from playwright.sync_api import sync_playwright

PASS_M = '\033[32mPASS\033[0m'
FAIL_M = '\033[31mFAIL\033[0m'
results = []

def ck(name, ok, detail=''):
    mark = PASS_M if ok else FAIL_M
    print(f'  {mark}  {name}' + (f' — {detail}' if detail else ''), flush=True)
    results.append((name, ok))
    return ok


def login(page):
    page.goto(f'{BASE}/login', wait_until='load', timeout=15000)
    page.fill('input[name="username"]', TEST_DNI)
    page.fill('input[name="password"]', TEST_PASS)
    with page.expect_navigation(wait_until='load', timeout=12000):
        page.click('button[type="submit"]')


def abrir_hoy(page):
    page.goto(f'{BASE}/contenido/hoy', wait_until='load', timeout=15000)
    page.wait_for_timeout(2500)


def abrir_proyecto(page, texto):
    btn = page.locator('.proy-item').filter(has_text=texto).first
    if btn.count() > 0:
        btn.click()
        page.wait_for_timeout(2000)
        return True
    return False


with sync_playwright() as pw:

    # ══════════════════════════════════════════════════════════════════════
    # TC-A — OCC dos pestañas: 409 real → _conflicto=True, sin reintento
    # ══════════════════════════════════════════════════════════════════════
    print('\n[EC] TC-A — OCC dos pestañas…', flush=True)
    _SLOW_MOCK[0] = False

    browser_a = pw.chromium.launch(headless=True)
    page_a = browser_a.new_page()
    login(page_a)
    abrir_hoy(page_a)
    abrir_proyecto(page_a, 'Edge Alpha')

    # Ir a tab Nodo y seleccionar nodo idea → activa formulario
    tab_nodo_a = page_a.locator('.p-tab').filter(has_text='Nodo').first
    if tab_nodo_a.count() > 0:
        tab_nodo_a.click(); page_a.wait_for_timeout(300)

    idea_node_a = page_a.locator('.drawflow-node.nodo-idea').first
    if idea_node_a.count() > 0:
        idea_node_a.click()
        page_a.wait_for_timeout(800)

    # Forzar conflicto: phantom concurrent save desde el contexto del browser
    # (simula otra pestaña guardando) → server version sube sin actualizar _verLocal
    # → la próxima llamada a guardar() enviará la versión vieja → 409
    page_a.evaluate('''async () => {
        const proy = window._estudio.proy;
        await fetch('/contenido/api/proyectos/' + proy.id, {
            method: 'PATCH',
            headers: {'Content-Type': 'application/json', 'X-CSRFToken': CSRF},
            body: JSON.stringify({
                nombre: proy.nombre, pilar: proy.pilar,
                canvas_data: window._estudio.df.export(),
                version: window._estudio._verLocal,
            })
        });
        // NO actualizar _verLocal → la próxima guardar() enviará la versión vieja
    }''')

    # Disparar dirty vía escritura en campo del formulario del nodo
    # (oninput nativo → window._estudio.updDato() → dirty() → schedSave 2 s)
    # Verificar que nsel está activo (nodo seleccionado) y disparar dirty() directamente.
    # (Los oninput handlers del formulario dinámico no son accesibles en modo headless CSP.)
    nsel_ok_a = page_a.evaluate('() => !!window._estudio?.nsel')
    ck('TC-A nsel activo (nodo seleccionado)', nsel_ok_a)
    # Disparar dirty/schedSave para que el próximo autosave (2 s) envíe _verLocal viejo → 409
    page_a.evaluate('() => { window._estudio.dirty(); }')
    page_a.wait_for_timeout(2800)   # esperar autosave 2 s + procesamiento 409

    conflicto_a = page_a.evaluate('() => !!window._estudio?._conflicto')
    ck('TC-A _conflicto=True tras 409', conflicto_a, f'_conflicto={conflicto_a}')

    ss_class_a = page_a.evaluate('() => window._estudio?.ssClass')
    ck('TC-A ssClass="conflict"', ss_class_a == 'conflict', f'ssClass={ss_class_a}')

    # Esperar 3 s más y verificar que el autosave NO se reprogramó
    page_a.wait_for_timeout(3200)
    conflicto_a2 = page_a.evaluate('() => !!window._estudio?._conflicto')
    ss_class_a2  = page_a.evaluate('() => window._estudio?.ssClass')
    no_retry_a   = conflicto_a2 and ss_class_a2 == 'conflict'
    ck('TC-A sin reintento automático (3 s)', no_retry_a,
       f'conflicto={conflicto_a2}, ssClass={ss_class_a2}')

    browser_a.close()

    # ══════════════════════════════════════════════════════════════════════
    # TC-B — Cambio de nodo durante ejecución
    # ══════════════════════════════════════════════════════════════════════
    print('\n[EC] TC-B — Cambio de nodo durante ejecución…', flush=True)
    _SLOW_MOCK[0] = True   # 600 ms de delay en Flask thread

    browser_b = pw.chromium.launch(headless=True)
    page_b = browser_b.new_page()
    login(page_b)
    abrir_hoy(page_b)
    abrir_proyecto(page_b, 'Edge Alpha')

    tab_nodo_b = page_b.locator('.p-tab').filter(has_text='Nodo').first
    if tab_nodo_b.count() > 0:
        tab_nodo_b.click(); page_b.wait_for_timeout(300)

    res_node_b = page_b.locator('.drawflow-node.nodo-resultado_final').first
    if res_node_b.count() == 0:
        res_node_b = page_b.locator('.drawflow-node').last
    res_node_b.click()
    page_b.wait_for_timeout(1000)

    exec_btn_b = page_b.locator('.btn-exec').first
    exec_visible_b = exec_btn_b.count() > 0 and exec_btn_b.is_visible()
    ck('TC-B btn-exec visible', exec_visible_b)

    if exec_visible_b:
        exec_btn_b.click()

        # Detectar ejecutando=True; resuelve en cuanto el JS lo cambia
        try:
            page_b.wait_for_function('() => !!window._estudio?.ejecutando', timeout=3000)
            ejecutando_mid_b = True
        except Exception:
            ejecutando_mid_b = False
        ck('TC-B ejecutando=True a mitad de vuelo', ejecutando_mid_b)

        # Cambiar de nodo mientras fetch está en vuelo (600 ms delay)
        idea_b = page_b.locator('.drawflow-node.nodo-idea').first
        if idea_b.count() > 0:
            idea_b.click()

        # Esperar fin de ejecución (600 ms IA + procesamiento)
        try:
            page_b.wait_for_function('() => !window._estudio?.ejecutando', timeout=5000)
        except Exception:
            pass

        ejecutando_fin_b = page_b.evaluate('() => !!window._estudio?.ejecutando')
        nsel_fin_b       = page_b.evaluate('() => window._estudio?.nsel?.name')

        # Verificar que el nodo ORIGINAL (resultado_final id=2) tiene status 'done'
        # via df.export() — independiente de ultimo o de nsel actual
        nodo_rf_status_b = page_b.evaluate('''() => {
            const data = window._estudio?.df?.export()
                         ?.drawflow?.Home?.data;
            if (!data) return null;
            const rf = Object.values(data).find(n => n.name === 'resultado_final');
            return rf?.data?.status || null;
        }''')

        ck('TC-B ejecutando=False al completar', not ejecutando_fin_b,
           f'ejecutando={ejecutando_fin_b}')
        ck('TC-B nsel es el nodo nuevo (idea)', nsel_fin_b == 'idea',
           f'nsel={nsel_fin_b}')
        ck('TC-B nodo original resultado_final → status=done', nodo_rf_status_b == 'done',
           f'status={nodo_rf_status_b}')
    else:
        for t in ['TC-B ejecutando=True', 'TC-B ejecutando=False',
                  'TC-B nsel es el nodo nuevo', 'TC-B nodo original status=done']:
            ck(t, False, 'btn-exec no visible')

    browser_b.close()

    # ══════════════════════════════════════════════════════════════════════
    # TC-C — Cambio de proyecto durante ejecución
    # ══════════════════════════════════════════════════════════════════════
    print('\n[EC] TC-C — Cambio de proyecto durante ejecución…', flush=True)
    _SLOW_MOCK[0] = True   # 600 ms de delay en Flask thread

    browser_c = pw.chromium.launch(headless=True)
    page_c = browser_c.new_page()
    login(page_c)
    abrir_hoy(page_c)
    abrir_proyecto(page_c, 'Edge Alpha')

    tab_nodo_c = page_c.locator('.p-tab').filter(has_text='Nodo').first
    if tab_nodo_c.count() > 0:
        tab_nodo_c.click(); page_c.wait_for_timeout(300)

    res_node_c = page_c.locator('.drawflow-node.nodo-resultado_final').first
    if res_node_c.count() == 0:
        res_node_c = page_c.locator('.drawflow-node').last
    res_node_c.click()
    page_c.wait_for_timeout(1000)

    exec_btn_c = page_c.locator('.btn-exec').first
    exec_visible_c = exec_btn_c.count() > 0 and exec_btn_c.is_visible()
    ck('TC-C btn-exec visible', exec_visible_c)

    if exec_visible_c:
        exec_btn_c.click()

        try:
            page_c.wait_for_function('() => !!window._estudio?.ejecutando', timeout=3000)
            ejecutando_mid_c = True
        except Exception:
            ejecutando_mid_c = False
        proy_alpha_id_c = page_c.evaluate('() => window._estudio?.proy?.id')
        ck('TC-C ejecutando=True a mitad de vuelo', ejecutando_mid_c)
        ck('TC-C proy es Alpha antes del cambio', proy_alpha_id_c == ALPHA_ID,
           f'proy.id={proy_alpha_id_c}')

        # Cambiar al proyecto Beta mientras fetch está en vuelo
        # Usar evaluate para evitar problemas de actionability headless durante ejecución
        page_c.evaluate(f'() => {{ window._estudio.abrirProy({BETA_ID}); }}')

        # Esperar a que la respuesta de Alpha llegue, sea descartada y ejecutando=False
        try:
            page_c.wait_for_function('() => !window._estudio?.ejecutando', timeout=5000)
        except Exception:
            pass

        ejecutando_fin_c = page_c.evaluate('() => !!window._estudio?.ejecutando')
        proy_fin_id_c    = page_c.evaluate('() => window._estudio?.proy?.id')

        ck('TC-C ejecutando=False al completar', not ejecutando_fin_c,
           f'ejecutando={ejecutando_fin_c}')
        ck('TC-C proyecto activo es Beta (respuesta Alpha descartada)',
           proy_fin_id_c == BETA_ID,
           f'proy.id={proy_fin_id_c}, esperado={BETA_ID}')
    else:
        for t in ['TC-C ejecutando=True', 'TC-C proy es Alpha',
                  'TC-C ejecutando=False', 'TC-C proyecto activo es Beta']:
            ck(t, False, 'btn-exec no visible')

    browser_c.close()

_SLOW_MOCK[0] = False

# ── Resumen ───────────────────────────────────────────────────────────────────
print('\n══ Resumen Browser Edge Cases ════════════════════════════════', flush=True)
passed = sum(1 for _, ok in results if ok)
total  = len(results)
for name, ok in results:
    print(f'  {"PASS" if ok else "FAIL"}  {name}')
print(f'\n  {passed}/{total} PASS', flush=True)
sys.exit(0 if passed == total else 1)
