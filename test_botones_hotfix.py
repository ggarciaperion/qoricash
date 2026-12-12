"""
test_botones_hotfix.py — Valida que los 4 controles del onboarding responden
con clics REALES vía Playwright (sin window._estudio workaround).
Prueba completa: plantilla → canvas → resultado_final → borrador → ZIP.
Puerto 5571.
"""
import os, sys, uuid, threading, time, logging, pathlib, json
logging.disable(logging.CRITICAL)

os.environ.update({
    'FLASK_CLI_ONLY': '1',
    'FLASK_ENV': 'verify',
    'SECRET_KEY': 'hotfix-btn-secret',
    'WTF_CSRF_SECRET_KEY': 'hotfix-btn-csrf',
    'DEV_AUTO_LOGIN': 'false',
    'RATELIMIT_ENABLED': 'false',
    'ESTUDIO_DIARIO_AUTO': 'false',
    'DATABASE_URL': 'sqlite:///hotfix_btn.db',
    'ANTHROPIC_API_KEY': 'mock-key-hotfix-btn',
})

import importlib
_ai = importlib.import_module('app.services.ai.client')
_MOCK = json.dumps({
    "titulo": "Test hotfix botones",
    "red_social": "instagram", "formato": "post",
    "contenido": "Contenido de prueba para hotfix botones.",
    "hashtags": ["#test"], "cta": "Escríbenos",
})
_ai.ask_with_usage = lambda *a, **kw: (_MOCK, 10, 20)

from app import create_app
from app.extensions import db
app = create_app()
PORT = 5571

with app.app_context():
    for m in ('app.models.user','app.models.content_pipeline',
              'app.models.creative_project','app.models.content_proposal'):
        importlib.import_module(m)
    db.create_all()
    from app.models.user import User
    from werkzeug.security import generate_password_hash
    u = User.query.filter_by(dni='99999966').first()
    if not u:
        u = User(username='hotfix_btn', email='hb@qoricash.local',
                 dni='99999966', role='Master', status='Activo')
        u.password_hash = generate_password_hash('Test1234!', method='pbkdf2:sha256')
        u.session_token = str(uuid.uuid4())
        db.session.add(u); db.session.commit()
    USER_ID = u.id

threading.Thread(
    target=lambda: app.run(host='127.0.0.1', port=PORT, debug=False,
                           use_reloader=False, threaded=True),
    daemon=True).start()

import urllib.request
for _ in range(40):
    try: urllib.request.urlopen(f'http://127.0.0.1:{PORT}/login', timeout=1); break
    except: time.sleep(0.25)
else:
    print('[test] ERROR servidor no arrancó'); sys.exit(1)
print('[test] Servidor listo', flush=True)

from playwright.sync_api import sync_playwright

RESULTS = []
def chk(label, cond, detail=''):
    icon = 'PASS' if cond else 'FAIL'
    RESULTS.append((icon, label, detail))
    mark = '\033[32mPASS\033[0m' if cond else '\033[31mFAIL\033[0m'
    print(f'  {mark}  {label}' + (f' — {detail}' if detail else ''), flush=True)
    return cond

BASE = f'http://127.0.0.1:{PORT}'
CONSOLE_ERRS = []

def _login(page):
    page.goto(f'{BASE}/login', wait_until='load', timeout=15000)
    page.fill('input[name="username"]', '99999966')
    page.fill('input[name="password"]', 'Test1234!')
    with page.expect_navigation(wait_until='load', timeout=12000):
        page.click('button[type="submit"]')

def _close_modal(page, modal_id):
    """Close any open Bootstrap modal."""
    try:
        page.click(f'#{modal_id} [data-bs-dismiss="modal"]', timeout=2000)
        page.wait_for_timeout(400)
    except:
        try:
            page.keyboard.press('Escape')
            page.wait_for_timeout(400)
        except:
            pass

def _modal_visible(page, modal_id):
    return page.evaluate(f'''() => {{
        const m = document.getElementById("{modal_id}");
        return m ? m.classList.contains("show") : false;
    }}''')

with sync_playwright() as pw:
    browser = pw.chromium.launch(
        headless=True,
        args=['--disable-web-security', '--no-sandbox'],
    )
    ctx = browser.new_context(viewport={'width': 1400, 'height': 900})
    page = ctx.new_page()

    console_log = []
    page.on('console', lambda m: console_log.append((m.type, m.text)))
    page.on('pageerror', lambda e: CONSOLE_ERRS.append(str(e)))

    _login(page)
    page.goto(f'{BASE}/contenido/hoy', wait_until='networkidle')
    page.wait_for_timeout(2000)

    # ── C1: Sin pageerrors ──────────────────────────────────────────────────
    print('\n=== C1: Pageerrors y errores JS ===')
    if CONSOLE_ERRS:
        for e in CONSOLE_ERRS: print(f'  [pageerror] {e[:200]}')
    js_errs = [(t, m) for t, m in console_log if t == 'error']
    for t, m in js_errs[:5]: print(f'  [{t}] {m[:200]}')
    chk('C1 sin pageerrors', len(CONSOLE_ERRS) == 0,
        f'{len(CONSOLE_ERRS)} pageerrors')

    # ── C2: Alpine inicializado ─────────────────────────────────────────────
    alpine_ok = page.evaluate('''() => {
        if (!window.Alpine) return "no Alpine";
        const el = document.getElementById("estudioApp");
        if (!el || !el._x_dataStack?.length) return "no component";
        return "ok";
    }''')
    chk('C2 Alpine + estudio inicializado', alpine_ok == 'ok', alpine_ok)

    # ── C3: Botón Nuevo → abre modal #mNuevo ──────────────────────────────
    print('\n=== C3: Botón Nuevo ===')
    page.click('button[data-action="nuevo"]')
    page.wait_for_timeout(600)
    visible = _modal_visible(page, 'mNuevo')
    print(f'  #mNuevo visible: {visible}')
    chk('C3 Nuevo → modal #mNuevo abierto', visible)
    _close_modal(page, 'mNuevo')
    page.wait_for_timeout(400)

    # ── C4: Botón Creación rápida → abre modal #mRapido ───────────────────
    print('\n=== C4: Botón Creación rápida ===')
    page.click('button[data-action="rapido"]')
    page.wait_for_timeout(600)
    visible = _modal_visible(page, 'mRapido')
    print(f'  #mRapido visible: {visible}')
    chk('C4 Creación rápida → modal #mRapido abierto', visible)
    _close_modal(page, 'mRapido')
    page.wait_for_timeout(400)

    # ── C5: Botón Director Creativo → crea proyecto y va a tab IA ─────────
    print('\n=== C5: Botón Director Creativo ===')
    page.click('button[data-action="director"]')
    page.wait_for_timeout(2000)  # creates project + loads canvas
    proy = page.evaluate('() => window._estudio ? (window._estudio.proy ? window._estudio.proy.id : null) : null')
    tabD = page.evaluate('() => window._estudio ? window._estudio.tabD : null')
    print(f'  proy.id={proy}  tabD={tabD}')
    chk('C5 Director Creativo → proyecto creado', proy is not None, f'proy.id={proy}')
    chk('C5 Director Creativo → tab IA activo', tabD == 'ia', f'tabD={tabD}')

    # ── C6: Crear desde plantilla onboarding ──────────────────────────────
    # First go back to onboarding by reloading
    print('\n=== C6: Plantilla onboarding ===')
    page.goto(f'{BASE}/contenido/hoy', wait_until='networkidle')
    page.wait_for_timeout(2000)
    tpls = page.query_selector_all('button.ob-tpl')
    print(f'  plantillas en DOM: {len(tpls)}')
    chk('C6a plantillas visibles en onboarding', len(tpls) > 0, f'{len(tpls)} templates')
    if tpls:
        tpls[0].click()
        page.wait_for_timeout(2000)
        proy = page.evaluate('() => window._estudio ? (window._estudio.proy ? window._estudio.proy.id : null) : null')
        print(f'  proy.id={proy} (from template click)')
        chk('C6b plantilla → proyecto creado', proy is not None, f'proy.id={proy}')

    # ── C7: Panel toggles ─────────────────────────────────────────────────
    print('\n=== C7: Panel toggles ===')
    pizq_before = page.evaluate('() => !document.getElementById("panelIzq").classList.contains("collapsed")')
    page.click('button[data-action="toggle-pizq"]')
    page.wait_for_timeout(300)
    pizq_after = page.evaluate('() => !document.getElementById("panelIzq").classList.contains("collapsed")')
    chk('C7a toggle-pizq cambia estado panel izq', pizq_before != pizq_after,
        f'antes={pizq_before} después={pizq_after}')
    # Restore
    page.click('button[data-action="toggle-pizq"]')
    page.wait_for_timeout(200)

    # ── C8: Flujo completo: canvas → ejecutar resultado_final → ZIP ────────
    print('\n=== C8: Flujo completo ===')
    proy_id = page.evaluate('() => window._estudio?.proy?.id')
    if proy_id:
        # Inject a resultado_final node with pre-loaded upstream context via API
        with app.app_context():
            from app.models.creative_project import CreativeProject
            p = CreativeProject.query.get(proy_id)
            if p:
                canvas = p.canvas_data or {}
                data = canvas.get('drawflow', {}).get('Home', {}).get('data', {})
                # Find a resultado_final node or add one
                rf_node = next((n for n in data.values() if n.get('name') == 'resultado_final'), None)
                if rf_node:
                    rf_id = str(rf_node['id'])
                    chk('C8a nodo resultado_final presente', True, f'id={rf_id}')

                    # Execute via API (simulate click via fetch)
                    csrf = page.evaluate('() => typeof CSRF !== "undefined" ? CSRF : ""')
                    res = page.evaluate(f'''async () => {{
                        const r = await fetch('/contenido/api/proyectos/{proy_id}/nodo/{rf_id}/ejecutar', {{
                            method: 'POST',
                            headers: {{'Content-Type':'application/json', 'X-CSRFToken':'{csrf}'}},
                            body: JSON.stringify({{
                                node_type: 'resultado_final',
                                node_data: {{titulo:'Test hotfix', red_social:'instagram', formato:'post'}},
                                input_context: {{nodo_1: 'Contenido de prueba para hotfix.'}},
                            }})
                        }});
                        return r.json();
                    }}''')
                    ok = res.get('ok') if isinstance(res, dict) else False
                    pid = (res.get('resultado') or {}).get('propuesta_id') if isinstance(res, dict) else None
                    chk('C8b ejecutar resultado_final → ok', ok, str(res)[:80])
                    chk('C8c propuesta_id retornado', pid is not None, f'propuesta_id={pid}')

                    if pid:
                        with app.app_context():
                            from app.models.content_proposal import ContentProposal
                            prop = ContentProposal.query.get(pid)
                            chk('C8d propuesta.status=borrador', prop and prop.status == 'borrador',
                                f'status={prop.status if prop else "N/A"}')

                    # ZIP download
                    zip_r = page.evaluate(f'''async () => {{
                        const r = await fetch('/contenido/api/proyectos/{proy_id}/exportar/zip');
                        return {{status: r.status, ct: r.headers.get('content-type')}};
                    }}''')
                    chk('C8e ZIP status 200', zip_r.get('status') == 200, f"status={zip_r.get('status')}")
                    chk('C8f ZIP content-type zip', 'zip' in (zip_r.get('ct') or ''), f"ct={zip_r.get('ct')}")
                else:
                    print('  [skip] no hay nodo resultado_final en este canvas')
                    chk('C8a nodo resultado_final presente', False, 'plantilla libre no tiene rf node')
    else:
        print('  [skip] no hay proyecto activo')
        chk('C8a nodo resultado_final presente', False, 'sin proyecto')

    # ── Resumen ─────────────────────────────────────────────────────────────
    print(f'\n{"="*62}')
    print('  Resumen test_botones_hotfix')
    print('='*62)
    passed = sum(1 for i,_,_ in RESULTS if i == 'PASS')
    failed = sum(1 for i,_,_ in RESULTS if i == 'FAIL')
    for icon, label, detail in RESULTS:
        print(f'  [{icon}] {label}' + (f' — {detail}' if detail else ''))
    print(f'\n  {passed}/{len(RESULTS)} PASS  ({failed} FAIL)')

    # Print any Alpine warnings for analysis
    warnings = [(t, m) for t, m in console_log if t == 'warning' and 'alpine' in m.lower()]
    if warnings:
        print(f'\n--- Alpine warnings ({len(warnings)}) ---')
        for t, m in warnings[:10]: print(f'  [{t}] {m[:200]}')

    browser.close()

pathlib.Path('hotfix_btn.db').unlink(missing_ok=True)
sys.exit(0 if failed == 0 else 1)
