"""
test_browser_csp_clicks.py — Valida controles del Estudio con clics reales de Playwright.
Sin llamadas a métodos de window._estudio — solo lectura de estado vía window._estudio.prop.
Recorre: login, abrir proyecto, crear desde plantilla, cambiar pestaña (verifica CSS),
ejecutar resultado_final, re-ejecutar (mismo propuesta_id), descargar ZIP.
Ejecuta dos sesiones: headless=True y headless=False; reporta diferencias.
"""
import os, sys, time, threading, json, logging
logging.disable(logging.CRITICAL)

_HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(_HERE)

os.environ['FLASK_CLI_ONLY']    = '1'
os.environ['FLASK_ENV']         = 'verify'
os.environ['ANTHROPIC_API_KEY'] = 'mock-key-verify'
os.environ['SECRET_KEY']        = 'verify-csp-clicks-secret'
os.environ['DEV_AUTO_LOGIN']    = 'false'
os.environ['RATELIMIT_ENABLED'] = 'false'
if 'VERIFY_SKIP_AUTH' in os.environ:
    del os.environ['VERIFY_SKIP_AUTH']

_VERIFY_DB  = os.path.join(_HERE, 'verify_csp_clicks.db')
os.environ['DATABASE_URL'] = f'sqlite:///{_VERIFY_DB}'

VERIFY_PORT = int(os.environ.get('VERIFY_PORT', '5560'))
# HEADLESS env controla cuál sesión mostrar: '1'=ambas headless, '0'=visible también
RUN_VISIBLE = os.environ.get('HEADLESS', '1') == '0'

TEST_DNI  = '99999902'
TEST_PASS = 'Test1234!'

# ── Mock IA ──────────────────────────────────────────────────────────────────
import importlib
_ai_client = importlib.import_module('app.services.ai.client')
_RESULTADO_MOCK = json.dumps({
    "titulo": "Inversión en oro — oportunidad del trimestre",
    "red_social": "instagram", "formato": "post",
    "contenido": "El precio del oro superó los $2,000 USD por onza.",
    "hashtags": ["#oro", "#inversión", "#qoricash"],
    "cta": "Escríbenos para más info",
})
_ai_client.ask_with_usage = lambda *a, **kw: (_RESULTADO_MOCK, 10, 20)

# ── Crear app Flask ──────────────────────────────────────────────────────────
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
    from werkzeug.security import generate_password_hash
    import uuid

    u = User.query.filter_by(dni=TEST_DNI).first()
    if not u:
        u = User(username='csp_clicks', email='csp@qoricash.local',
                 dni=TEST_DNI, role='Master', status='Activo')
        u.password_hash = generate_password_hash(TEST_PASS, method='pbkdf2:sha256')
        u.session_token = str(uuid.uuid4())
        db.session.add(u); db.session.commit()
        print(f'[CSP] Usuario creado: dni={TEST_DNI} id={u.id}', flush=True)
    else:
        print(f'[CSP] Usuario existente: dni={TEST_DNI} id={u.id}', flush=True)

    # Proyecto con nodo resultado_final conectado a idea con resultado pre-cargado
    canvas = {"drawflow": {"Home": {"data": {
        "1": {"id": 1, "name": "idea",
              "data": {"titulo": "Oro vs dólar Q4",
                       "texto": "El mercado del oro alcanzó máximos históricos.",
                       "resultado": "Inversión en oro — análisis Q4 completo.",
                       "status": "done", "status_text": "Ejecutado",
                       "preview": "Inversión en oro"},
              "class": "nodo-idea", "html": "idea", "typenode": False,
              "inputs": {}, "outputs": {"output_1": {"connections": []}},
              "pos_x": 80, "pos_y": 180},
        "2": {"id": 2, "name": "resultado_final",
              "data": {"titulo": "Resultado final", "red_social": "instagram",
                       "formato": "post", "status": "idle",
                       "status_text": "Sin ejecutar", "preview": ""},
              "class": "nodo-resultado_final", "html": "resultado_final",
              "typenode": False,
              "inputs": {"input_1": {"connections": [{"node": "1", "output": "output_1"}]}},
              "outputs": {}, "pos_x": 420, "pos_y": 180},
    }}}}

    proy = CreativeProject.query.filter_by(nombre='Proyecto CSP Alpha').first()
    if not proy:
        proy = CreativeProject(nombre='Proyecto CSP Alpha', pilar='mercados',
                               estado='en_desarrollo', canvas_data=canvas,
                               created_by=u.id)
        db.session.add(proy); db.session.commit()
        print(f'[CSP] Proyecto creado: id={proy.id}', flush=True)
    else:
        proy.canvas_data = canvas
        db.session.commit()
        print(f'[CSP] Proyecto actualizado: id={proy.id}', flush=True)

    PROY_ID = proy.id

print(f'[CSP] DB={_VERIFY_DB}  port={VERIFY_PORT}', flush=True)

# ── Servidor Flask ───────────────────────────────────────────────────────────
threading.Thread(target=lambda: app.run(
    host='127.0.0.1', port=VERIFY_PORT, debug=False,
    use_reloader=False, threaded=True), daemon=True).start()

import urllib.request
for _ in range(40):
    try: urllib.request.urlopen(f'http://127.0.0.1:{VERIFY_PORT}/login', timeout=1); break
    except: time.sleep(0.25)
else:
    print('[CSP] ERROR servidor no arrancó'); sys.exit(1)
print('[CSP] Servidor listo', flush=True)

# ── Sesión Playwright ────────────────────────────────────────────────────────
from playwright.sync_api import sync_playwright

BASE   = f'http://127.0.0.1:{VERIFY_PORT}'
PASS_M = '\033[32mPASS\033[0m'
FAIL_M = '\033[31mFAIL\033[0m'


def run_session(headless: bool):
    label = 'H' if headless else 'V'
    res   = []
    csp_v = []
    errs  = []

    def ck(name, ok, detail=''):
        mark = PASS_M if ok else FAIL_M
        print(f'  {mark}  [{label}] {name}' + (f' — {detail}' if detail else ''), flush=True)
        res.append((name, ok, detail))
        return ok

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        page    = browser.new_page()

        def _on_console(msg):
            if msg.type == 'error':
                t = msg.text
                errs.append(t)
                if 'Content Security Policy' in t or 'Refused to' in t:
                    csp_v.append(t)
        page.on('console', _on_console)

        # T1 — Login real (DNI) ───────────────────────────────────────────────
        print(f'[CSP/{label}] T1 login…', flush=True)
        page.goto(f'{BASE}/login', wait_until='load', timeout=15000)
        page.fill('input[name="username"]', TEST_DNI)
        page.fill('input[name="password"]', TEST_PASS)
        with page.expect_navigation(wait_until='load', timeout=12000):
            page.click('button[type="submit"]')
        ck('T1 login real (DNI)', '/login' not in page.url, f'URL={page.url}')

        # T2 — Cargar /contenido/hoy ──────────────────────────────────────────
        print(f'[CSP/{label}] T2 /contenido/hoy…', flush=True)
        page.goto(f'{BASE}/contenido/hoy', wait_until='load', timeout=15000)
        page.wait_for_timeout(2500)
        ck('T2 carga /contenido/hoy', '/contenido/hoy' in page.url, page.url)

        # T3 — Alpine activo, sin bloqueo CSP
        xd = page.evaluate('() => document.querySelectorAll("[x-data]").length')
        ck('T3 Alpine sin bloqueo CSP', len(csp_v) == 0 and xd > 0,
           f'csp={len(csp_v)}, x-data={xd}')

        # T4 — Tab Nodo activo por defecto (CSS) ──────────────────────────────
        active_bodies = page.evaluate(
            '() => document.querySelectorAll(".p-tab-body.active").length')
        ck('T4 tab inicial activo (CSS)', active_bodies >= 1, f'active={active_bodies}')

        # T5 — Drawflow canvas presente ───────────────────────────────────────
        df_ok = page.locator('#drawflow').count() > 0 and page.locator('#drawflow').is_visible()
        ck('T5 Drawflow canvas visible', df_ok)

        # T6 — Proyectos y plantillas en sidebar ──────────────────────────────
        items = page.locator('.proy-item, .plant-item').count()
        ck('T6 items en sidebar', items > 0, f'{items} items')

        # T7 — Abrir proyecto desde lista (clic real) ─────────────────────────
        print(f'[CSP/{label}] T7 abrir proyecto desde lista…', flush=True)
        proy_btn = page.locator('.proy-item').filter(has_text='CSP Alpha').first
        if proy_btn.count() == 0:
            proy_btn = page.locator('.proy-item').first
        if proy_btn.count() > 0:
            proy_btn.click()
            page.wait_for_timeout(2500)
            # Onboarding debe quedar oculto via proyOculto()
            onb_hidden = page.locator('.canvas-onboarding.hidden').count() > 0
            nodes_count = page.evaluate(
                '() => document.querySelectorAll(".drawflow-node").length')
            ck('T7 proyecto abierto → onboarding oculto', onb_hidden)
            ck('T7 proyecto abierto → nodos en canvas', nodes_count > 0,
               f'{nodes_count} nodos')
        else:
            ck('T7 proyecto abierto → onboarding oculto', False, 'sin .proy-item')
            ck('T7 proyecto abierto → nodos en canvas',   False, 'sin .proy-item')

        # T8 — Crear proyecto desde plantilla (clic real en .plant-item) ──────
        print(f'[CSP/{label}] T8 crear desde plantilla…', flush=True)
        # Expandir sección plantillas si colapsada
        plant_section = page.locator('.pnl-section').filter(has_text='PLANTILLAS').first
        if plant_section.count() > 0:
            plant_body = plant_section.locator('.pnl-body')
            if not plant_body.is_visible():
                plant_section.locator('.pnl-header').click()
                page.wait_for_timeout(400)

        plant_btn = page.locator('.plant-item').first
        if plant_btn.count() > 0 and plant_btn.is_visible():
            plant_btn.click()
            page.wait_for_timeout(2500)
            proy_set = page.evaluate('() => !!window._estudio?.proy')
            ck('T8 crear desde plantilla → proy activo', proy_set)
        else:
            ck('T8 crear desde plantilla → proy activo', False,
               f'plant_item visible={plant_btn.is_visible() if plant_btn.count() > 0 else "N/A"}')

        # Volver al Proyecto CSP Alpha para T9–T12
        proy_btn2 = page.locator('.proy-item').filter(has_text='CSP Alpha').first
        if proy_btn2.count() > 0:
            proy_btn2.click()
            page.wait_for_timeout(2000)

        # T9 — Cambiar pestañas y verificar estado visual ─────────────────────
        print(f'[CSP/{label}] T9 cambiar pestañas…', flush=True)
        # Ir a tab IA
        tab_ia = page.locator('.p-tab').filter(has_text='IA').first
        if tab_ia.count() > 0:
            tab_ia.click()
            page.wait_for_timeout(400)
            tab_d = page.evaluate('() => window._estudio?.tabD')
            active_count = page.evaluate(
                '() => document.querySelectorAll(".p-tab-body.active").length')
            ck('T9 tab IA → tabD=ia', tab_d == 'ia', f'tabD={tab_d}')
            ck('T9 tab IA → CSS active aplicado', active_count == 1,
               f'active_bodies={active_count}')
        else:
            ck('T9 tab IA → tabD=ia',       False, 'sin .p-tab IA')
            ck('T9 tab IA → CSS active',    False, 'sin .p-tab IA')

        # Ir a tab Resultado
        tab_res = page.locator('.p-tab').filter(has_text='Resultado').first
        if tab_res.count() > 0:
            tab_res.click()
            page.wait_for_timeout(400)
            tab_d2 = page.evaluate('() => window._estudio?.tabD')
            active_count2 = page.evaluate(
                '() => document.querySelectorAll(".p-tab-body.active").length')
            ck('T9 tab Resultado → tabD=result', tab_d2 == 'result', f'tabD={tab_d2}')
            ck('T9 tab Resultado → CSS active',  active_count2 == 1,
               f'active_bodies={active_count2}')
        else:
            ck('T9 tab Resultado → tabD=result', False, 'sin .p-tab Resultado')
            ck('T9 tab Resultado → CSS active',  False, 'sin .p-tab Resultado')

        # T10 — Ir a tab Nodo y ejecutar resultado_final ──────────────────────
        print(f'[CSP/{label}] T10 ejecutar resultado_final…', flush=True)
        tab_nodo = page.locator('.p-tab').filter(has_text='Nodo').first
        if tab_nodo.count() > 0:
            tab_nodo.click()
            page.wait_for_timeout(300)

        res_node = page.locator('.drawflow-node.nodo-resultado_final').first
        if res_node.count() == 0:
            res_node = page.locator('.drawflow-node').last

        prop_id = None
        if res_node.count() > 0:
            res_node.click()
            page.wait_for_timeout(1500)
            nsel_name = page.evaluate('() => window._estudio?.nsel?.name')
            ck('T10 clic nodo → nsel set', nsel_name is not None,
               f'nsel.name={nsel_name}')

            exec_btn = page.locator('.btn-exec').first
            exec_visible = exec_btn.count() > 0 and exec_btn.is_visible()
            ck('T10 btn-exec visible', exec_visible)

            if exec_visible:
                exec_btn.click()
                page.wait_for_timeout(4000)
                tab_after = page.evaluate('() => window._estudio?.tabD')
                prop_id   = page.evaluate(
                    '() => window._estudio?.ultimo?.resultado?.propuesta_id')
                active_after = page.evaluate(
                    '() => document.querySelectorAll(".p-tab-body.active").length')
                ck('T10 ejecutar → tabD=result',    tab_after == 'result',
                   f'tabD={tab_after}')
                ck('T10 ejecutar → propuesta_id',   prop_id is not None,
                   f'propuesta_id={prop_id}')
                ck('T10 ejecutar → result CSS active', active_after == 1,
                   f'active_bodies={active_after}')
            else:
                for t in ['T10 ejecutar → tabD', 'T10 ejecutar → propuesta_id',
                          'T10 ejecutar → result CSS']:
                    ck(t, False, 'btn-exec no visible')
        else:
            for t in ['T10 clic nodo → nsel', 'T10 btn-exec', 'T10 ejecutar → tabD',
                      'T10 ejecutar → propuesta_id', 'T10 ejecutar → result CSS']:
                ck(t, False, 'sin .drawflow-node')

        # T11 — Re-ejecutar mismo nodo → mismo propuesta_id ──────────────────
        print(f'[CSP/{label}] T11 re-ejecutar → mismo ID…', flush=True)
        if prop_id is not None:
            tab_nodo2 = page.locator('.p-tab').filter(has_text='Nodo').first
            if tab_nodo2.count() > 0:
                tab_nodo2.click()
                page.wait_for_timeout(300)

            res_node2 = page.locator('.drawflow-node.nodo-resultado_final').first
            if res_node2.count() == 0:
                res_node2 = page.locator('.drawflow-node').last

            if res_node2.count() > 0:
                res_node2.click()
                page.wait_for_timeout(1000)
                exec_btn2 = page.locator('.btn-exec').first
                if exec_btn2.count() > 0 and exec_btn2.is_visible():
                    exec_btn2.click()
                    page.wait_for_timeout(3500)
                    prop_id2 = page.evaluate(
                        '() => window._estudio?.ultimo?.resultado?.propuesta_id')
                    ck('T11 re-ejecutar → mismo propuesta_id', prop_id == prop_id2,
                       f'first={prop_id}, second={prop_id2}')
                else:
                    ck('T11 re-ejecutar', False, 'btn-exec no visible segunda vez')
            else:
                ck('T11 re-ejecutar', False, 'sin nodo segunda vez')
        else:
            ck('T11 re-ejecutar', False, 'T10 no tuvo propuesta_id')

        # T12 — Descargar ZIP desde botón (clic real) ─────────────────────────
        print(f'[CSP/{label}] T12 descargar ZIP…', flush=True)
        tab_exp = page.locator('.p-tab').filter(has_text='Exportar').first
        if tab_exp.count() > 0:
            tab_exp.click()
            page.wait_for_timeout(500)
            tab_d_exp = page.evaluate('() => window._estudio?.tabD')
            exp_active = page.evaluate(
                '() => document.querySelectorAll(".p-tab-body.active").length')
            ck('T12 tab Exportar → tabD=export', tab_d_exp == 'export',
               f'tabD={tab_d_exp}')
            ck('T12 tab Exportar → CSS active', exp_active == 1,
               f'active_bodies={exp_active}')

            gen_btn = page.locator('.p-tab-body.active .btn-exec').filter(
                has_text='Generar').first
            if gen_btn.count() == 0:
                gen_btn = page.locator('.p-tab-body.active button').filter(
                    has_text='Generar').first

            if gen_btn.count() > 0 and gen_btn.is_visible():
                gen_btn.click()
                page.wait_for_timeout(3000)
                zip_btn = page.locator('.p-tab-body.active button').filter(
                    has_text='ZIP').first
                if zip_btn.count() > 0 and zip_btn.is_visible():
                    try:
                        with page.expect_download(timeout=8000) as dl_info:
                            zip_btn.click()
                        dl = dl_info.value
                        ck('T12 descarga ZIP', dl.suggested_filename.endswith('.zip'),
                           dl.suggested_filename)
                    except Exception as ex:
                        ck('T12 descarga ZIP', False, str(ex)[:80])
                else:
                    ck('T12 botón ZIP', False,
                       f'count={zip_btn.count()}, visible={zip_btn.is_visible() if zip_btn.count()>0 else "N/A"}')
            else:
                ck('T12 botón Generar', False,
                   f'count={gen_btn.count()}')
        else:
            ck('T12 tab Exportar',      False, 'sin .p-tab Exportar')
            ck('T12 tab Exportar CSS',  False, 'sin .p-tab Exportar')
            ck('T12 botón Generar',     False, 'sin .p-tab Exportar')

        # T13 — Cero violaciones CSP en toda la sesión ────────────────────────
        ck('T13 cero violaciones CSP', len(csp_v) == 0,
           '; '.join(csp_v[:2]) if csp_v else 'ninguna')

        if errs:
            print(f'  [info/{label}] errores de consola ({len(errs)}):')
            for e in errs[:3]:
                print(f'    • {e[:100]}')

        browser.close()

    return res, csp_v


# ── Ejecutar sesiones ────────────────────────────────────────────────────────
print('\n══ HEADLESS=1 ════════════════════════════════════════════════', flush=True)
h_res, h_csp = run_session(headless=True)

v_res, v_csp = [], []
if RUN_VISIBLE:
    print('\n══ HEADLESS=0 (browser visible) ══════════════════════════════', flush=True)
    v_res, v_csp = run_session(headless=False)

# ── Resumen ──────────────────────────────────────────────────────────────────
print('\n══ Resumen Browser CSP Clicks ════════════════════════════════', flush=True)
h_pass  = sum(1 for _, ok, _ in h_res if ok)
h_total = len(h_res)
print(f'\n  Headless:  {h_pass}/{h_total} PASS')
for name, ok, detail in h_res:
    suffix = f' — {detail}' if detail and not ok else ''
    print(f'    {"PASS" if ok else "FAIL"}  {name}{suffix}')

if v_res:
    v_pass  = sum(1 for _, ok, _ in v_res if ok)
    v_total = len(v_res)
    print(f'\n  Visible:   {v_pass}/{v_total} PASS')
    print('\n  Diferencias headless vs visible:')
    diffs = [(n, hok, vok) for (n, hok, _), (_, vok, _) in zip(h_res, v_res)
             if hok != vok]
    if diffs:
        for name, hok, vok in diffs:
            print(f'    DIFF  {name}: headless={hok} visible={vok}')
    else:
        print('    (ninguna — comportamiento idéntico)')

all_ok = h_pass == h_total and (not v_res or sum(1 for _, ok, _ in v_res if ok) == len(v_res))
sys.exit(0 if all_ok else 1)
