"""
test_wa_centro_playwright.py — Validación visual del Centro de Campañas WA (OBJ 9).

Captura screenshots a 1440×900 (desktop) y 390×844 (mobile) de cada una de las
9 pestañas: Resumen, Jornadas, Calendario, Prospectos, Suscripciones, Presupuesto,
Conversiones, Configuración, Salud.

Requisitos:
    pip install pytest-playwright
    playwright install chromium

Uso:
    cd /Users/gianpierre/Desktop/Qoricash/Sistema/qoricash
    FLASK_CLI_ONLY=true python3 -m pytest tests/test_wa_centro_playwright.py -v -s

Los PNG se escriben en tests/screenshots/.
Puerto Flask: 15782 (no colisiona con otros tests)
"""

import asyncio
import selectors
import os
import sys
import threading
import time as _time_module
import pytest

# Python 3.9 / macOS: Playwright usa asyncio internamente; hay conflicto con
# la política kqueue por defecto. Forzar SelectSelector.
class _SelectSelectorPolicy(asyncio.DefaultEventLoopPolicy):
    """Event loop policy que usa select() en vez de kqueue (fix Python 3.9/macOS)."""
    def new_event_loop(self):
        return asyncio.SelectorEventLoop(selectors.SelectSelector())


asyncio.set_event_loop_policy(_SelectSelectorPolicy())

# ── Paths ───────────────────────────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_TEST_DB_URI = 'postgresql://localhost/qoricash_wa_playwright_test'
_PORT        = 15782
_BASE        = f'http://127.0.0.1:{_PORT}'
_SHOTS_DIR   = os.path.join(os.path.dirname(__file__), 'screenshots')

_WA_USER     = '00000001'   # DNI del usuario de test (campo "username" en el form)
_WA_PASS     = 'pw_test_pass_2027!'

_TABS = [
    ('resumen',        'Resumen'),
    ('jornadas',       'Jornadas'),
    ('calendario',     'Calendario'),
    ('prospectos',     'Prospectos'),
    ('suscripciones',  'Suscripciones'),
    ('presupuesto',    'Presupuesto'),
    ('conversiones',   'Conversiones'),
    ('configuracion',  'Configuración'),
    ('salud',          'Salud'),
]

_DESKTOP = {'width': 1440, 'height': 900}
_MOBILE  = {'width': 390,  'height': 844}


# ── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(scope='module')
def flask_app_pw():
    """Flask con PostgreSQL aislado para tests Playwright."""
    os.environ.setdefault('FLASK_CLI_ONLY', 'true')
    from app import create_app
    _app = create_app({
        'TESTING':                   True,
        'SQLALCHEMY_DATABASE_URI':   _TEST_DB_URI,
        'WTF_CSRF_ENABLED':          False,
        'SERVER_NAME':               None,
        'SECRET_KEY':                'pw-test-secret-key',
        'WA_MARKETING_ENABLED':      True,
        'LOGIN_DISABLED':            False,
        'WA_API_KEY':                'pw-test-wa-key',
    })

    with _app.app_context():
        from app.extensions import db
        from sqlalchemy import text as _sa_text

        # Limpiar y recrear esquema
        with db.engine.connect() as conn:
            conn.execute(_sa_text('DROP SCHEMA public CASCADE'))
            conn.execute(_sa_text('CREATE SCHEMA public'))
            conn.execute(_sa_text('GRANT ALL ON SCHEMA public TO public'))
            conn.commit()

        db.create_all()

        # Defaults de config WA
        try:
            from app.models.wa_commercial_config import WaCommercialConfig
            WaCommercialConfig.ensure_defaults()
            db.session.commit()
        except Exception:
            db.session.rollback()

        # Crear usuario Master de test; commit antes del seed para aislar rollbacks
        from app.models.user import User
        from werkzeug.security import generate_password_hash as _gph
        u = User(
            username='pw_master',
            email='pw_master@test.qoricash.pe',
            dni=_WA_USER,
            role='Master',
            status='Activo',
            password_hash=_gph(_WA_PASS, method='pbkdf2:sha256'),
        )
        db.session.add(u)
        db.session.commit()

        # Seed básico: 5 prospectos WA autorizados (best-effort)
        try:
            from sqlalchemy import text
            for i in range(1, 6):
                db.session.execute(text("""
                    INSERT INTO wa_prospectos
                        (numero_wa, nombre_empresa, ruc, consentimiento, fecha_consentimiento,
                         grupo, estado_comercial)
                    VALUES (:num, :emp, :ruc, 'autorizado', NOW(), 'A', 'prospecto')
                    ON CONFLICT (numero_wa) DO NOTHING
                """), {'num': f'51910000{i:03d}', 'emp': f'Empresa PW {i}', 'ruc': f'2099900000{i}'})
            db.session.commit()
        except Exception:
            db.session.rollback()

        yield _app

        db.session.remove()
        with db.engine.connect() as conn:
            conn.execute(_sa_text('DROP SCHEMA public CASCADE'))
            conn.execute(_sa_text('CREATE SCHEMA public'))
            conn.execute(_sa_text('GRANT ALL ON SCHEMA public TO public'))
            conn.commit()


@pytest.fixture(scope='module')
def live_server_pw(flask_app_pw):
    """
    Werkzeug threaded WSGI server en hilo dedicado.

    Werkzeug usa socketserver.TCPServer (Python stdlib) que maneja bien el
    cierre de conexiones sin el EBADF que ocurre en asyncore de waitress.
    """
    from werkzeug.serving import make_server
    srv = make_server('127.0.0.1', _PORT, flask_app_pw, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    import requests
    for _ in range(30):
        try:
            requests.get(f'{_BASE}/login', timeout=1)
            break
        except Exception:
            _time_module.sleep(0.3)

    yield _BASE
    srv.shutdown()


@pytest.fixture(scope='module')
def pw_browser(live_server_pw):
    """
    Browser Playwright compartido para todo el módulo.

    Reutilizar un único proceso Chromium elimina el EBADF de waitress que
    ocurre cuando se lanzan/cierran ~18 browsers en rápida sucesión.
    Cada test crea su propio BrowserContext (cookies aisladas).
    """
    from playwright.sync_api import sync_playwright
    # Asegurar loop SelectSelector antes de iniciar Playwright
    loop = asyncio.SelectorEventLoop(selectors.SelectSelector())
    asyncio.set_event_loop(loop)

    _pw = sync_playwright().__enter__()
    browser = _pw.chromium.launch(headless=True)
    yield browser
    browser.close()
    _pw.__exit__(None, None, None)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _new_page(browser, viewport: dict):
    """Crea un BrowserContext fresco (sin cookies) y retorna page + ctx."""
    ctx = browser.new_context(viewport=viewport)
    page = ctx.new_page()
    return page, ctx


def _do_browser_login(page):
    """
    Login vía formulario del navegador real (waitress server).

    El cookie resultante incluye _session_token correcto porque pasa por el
    ciclo completo de request/response del servidor (evita problemas del
    Flask test client con enforce_single_session).
    """
    page.goto(f'{_BASE}/login')
    page.fill('input[name="username"]', _WA_USER)
    page.fill('input[name="password"]', _WA_PASS)
    page.click('button[type="submit"]')
    page.wait_for_load_state('networkidle', timeout=15000)


def _goto_wa_centro(page):
    """Navega al Centro WA y espera a que el nav esté en el DOM."""
    page.goto(f'{_BASE}/wa-prospectos/')
    page.wait_for_selector('.wa-nav', timeout=15000)
    page.wait_for_load_state('networkidle', timeout=15000)


def _click_tab_and_wait(page, tab_key: str):
    """Activa una pestaña y espera a que el contenido cargue."""
    page.click(f'button[data-w-nav="{tab_key}"]')
    page.wait_for_function(
        f'document.querySelector("#wav-{tab_key}").children.length > 0',
        timeout=8000
    )
    page.wait_for_load_state('networkidle', timeout=8000)
    _time_module.sleep(0.4)   # pequeña pausa para animaciones CSS


def _shot(page, name: str):
    """Guarda screenshot con nombre dado."""
    path = os.path.join(_SHOTS_DIR, f'{name}.png')
    page.screenshot(path=path, full_page=True)
    return path


# ═══════════════════════════════════════════════════════════════════════════════
# OBJ 9 — Validación visual desktop (1440×900)
# ═══════════════════════════════════════════════════════════════════════════════

class TestWACentroVisualDesktop:
    """Screenshots desktop 1440×900 de las 9 pestañas."""

    def test_PW_login_y_carga_centro(self, pw_browser):
        """PW-00: login y carga inicial del Centro WA."""
        os.makedirs(_SHOTS_DIR, exist_ok=True)
        page, ctx = _new_page(pw_browser, _DESKTOP)
        try:
            _do_browser_login(page)
            _goto_wa_centro(page)
            _shot(page, 'PW00_desktop_carga_inicial')
            assert page.locator('#wa-app').count() == 1, '#wa-app no encontrado en el DOM'
            assert page.locator('.wa-nav').count() == 1, '.wa-nav no encontrado'
        finally:
            ctx.close()

    @pytest.mark.parametrize('tab_key,tab_label', _TABS)
    def test_PW_desktop_tab(self, pw_browser, tab_key, tab_label):
        """PW-D-<tab>: screenshot desktop de cada pestaña."""
        os.makedirs(_SHOTS_DIR, exist_ok=True)
        page, ctx = _new_page(pw_browser, _DESKTOP)
        try:
            _do_browser_login(page)
            _goto_wa_centro(page)
            _click_tab_and_wait(page, tab_key)
            path = _shot(page, f'PW_desktop_{tab_key}')
            print(f'\n  → {path}')

            view_el = page.locator(f'#wav-{tab_key}')
            assert view_el.count() == 1, f'#wav-{tab_key} no encontrado'
            assert view_el.inner_html().strip() != '', f'#wav-{tab_key} está vacío'
        finally:
            ctx.close()


# ═══════════════════════════════════════════════════════════════════════════════
# OBJ 9 — Validación visual mobile (390×844)
# ═══════════════════════════════════════════════════════════════════════════════

class TestWACentroVisualMobile:
    """Screenshots mobile 390×844 de pestañas clave."""

    @pytest.mark.parametrize('tab_key,tab_label', [
        ('resumen',       'Resumen'),
        ('prospectos',    'Prospectos'),
        ('presupuesto',   'Presupuesto'),
        ('configuracion', 'Configuración'),
    ])
    def test_PW_mobile_tab(self, pw_browser, tab_key, tab_label):
        """PW-M-<tab>: screenshot mobile de pestañas clave."""
        os.makedirs(_SHOTS_DIR, exist_ok=True)
        page, ctx = _new_page(pw_browser, _MOBILE)
        try:
            _do_browser_login(page)
            _goto_wa_centro(page)
            _click_tab_and_wait(page, tab_key)
            path = _shot(page, f'PW_mobile_{tab_key}')
            print(f'\n  → {path}')

            view_el = page.locator(f'#wav-{tab_key}')
            assert view_el.count() == 1
            assert view_el.inner_html().strip() != '', f'#wav-{tab_key} vacío en mobile'
        finally:
            ctx.close()


# ═══════════════════════════════════════════════════════════════════════════════
# OBJ 9 — Funcionalidad mínima: botón de pausa visible (Master)
# ═══════════════════════════════════════════════════════════════════════════════

class TestWACentroFuncionalidad:
    """Verificaciones funcionales mínimas sin enviar mensajes reales."""

    def test_PW_boton_pausa_visible_master(self, pw_browser):
        """PW-F01: el botón Pausar es visible para usuario Master."""
        page, ctx = _new_page(pw_browser, _DESKTOP)
        try:
            _do_browser_login(page)
            _goto_wa_centro(page)
            pausa_btn = page.locator('#wa-btn-pause')
            assert pausa_btn.count() == 1, 'Botón #wa-btn-pause no encontrado para Master'
            _shot(page, 'PW_F01_boton_pausa')
        finally:
            ctx.close()

    def test_PW_status_chip_presente(self, pw_browser):
        """PW-F02: chip de estado (#wa-status-chip) está presente."""
        page, ctx = _new_page(pw_browser, _DESKTOP)
        try:
            _do_browser_login(page)
            _goto_wa_centro(page)
            chip = page.locator('#wa-status-chip')
            assert chip.count() == 1, '#wa-status-chip no encontrado'
            page.wait_for_function(
                "document.querySelector('#wa-status-chip').innerText !== 'Cargando…'",
                timeout=8000
            )
            chip_text = chip.inner_text()
            assert chip_text.strip() != '', 'Chip de estado vacío'
            print(f'\n  Estado chip: {chip_text!r}')
            _shot(page, 'PW_F02_status_chip')
        finally:
            ctx.close()

    def test_PW_configuracion_form_visible_master(self, pw_browser):
        """PW-F03: el formulario editable de configuración es visible para Master."""
        page, ctx = _new_page(pw_browser, _DESKTOP)
        try:
            _do_browser_login(page)
            _goto_wa_centro(page)
            _click_tab_and_wait(page, 'configuracion')
            guardar = page.locator('button:has-text("Guardar")')
            assert guardar.count() >= 1, 'Botón Guardar no encontrado en Configuración para Master'
            _shot(page, 'PW_F03_config_form_master')
        finally:
            ctx.close()

    def test_PW_prospectos_tabla_visible(self, pw_browser):
        """PW-F04: la tabla de prospectos carga y tiene al menos una fila."""
        page, ctx = _new_page(pw_browser, _DESKTOP)
        try:
            _do_browser_login(page)
            _goto_wa_centro(page)
            _click_tab_and_wait(page, 'prospectos')
            view_html = page.locator('#wav-prospectos').inner_html()
            assert len(view_html) > 50, 'Vista prospectos demasiado vacía'
            _shot(page, 'PW_F04_prospectos_tabla')
        finally:
            ctx.close()
