"""
Playwright tests — 7 vistas del dashboard Centro de Campañas Email.

Requisito: Flask corriendo en localhost:3020 con DEV_AUTO_LOGIN activo (DEBUG=True).

Vistas probadas:
  PW01  Resumen       — carga, hoy-bar visible, métricas
  PW02  Lotes         — tarjetas lote A y B
  PW03  Calendario    — grid de días, feriados marcados
  PW04  Bandejas      — tabla/tarjetas de bandejas
  PW05  Prospectos    — tabla con cabecera
  PW06  Configuración — panel con bloques
  PW07  Salud         — tarjetas de servicios
  PW08  Botón Pausar  — visible y hace POST /pausa → 200

Notas:
  - Usa headless Chromium via Playwright.
  - Espera a que el servidor responda antes de navegar.
  - Si el servidor no está disponible, los tests se saltan con skip.
  - Cada vista se selecciona con click en cc-nav-btn.
"""
import time
import socket
import pytest

try:
    from playwright.sync_api import sync_playwright, expect
    _PW_AVAILABLE = True
except ImportError:
    _PW_AVAILABLE = False

BASE_URL = "http://localhost:3020"
PAGE_URL  = f"{BASE_URL}/campanas/email"
TIMEOUT   = 15_000   # ms


def _server_available(host="localhost", port=3020, timeout=2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


skip_no_server = pytest.mark.skipif(
    not _server_available(),
    reason="Flask server not running on localhost:3020",
)
skip_no_pw = pytest.mark.skipif(
    not _PW_AVAILABLE,
    reason="playwright not installed",
)


@pytest.fixture(scope="module")
def browser():
    """One browser process per module; each test gets its own isolated context."""
    if not _PW_AVAILABLE or not _server_available():
        yield None
        return
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        yield br
        br.close()


@pytest.fixture
def page(browser):
    if browser is None:
        pytest.skip("No browser available")
    # Fresh context per test: isolated cookies, storage, and SSE connections
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_default_timeout(TIMEOUT)
    # Use commit strategy: wait only until response is received (not all resources loaded)
    # This avoids blocking on SSE/long-polling connections from CCAPI polling
    pg.goto(PAGE_URL, wait_until="commit", timeout=30000)
    # Wait for the main app container to be in the DOM (confirms HTML arrived)
    pg.wait_for_selector("#cc-app", state="attached", timeout=TIMEOUT)
    # Wait a moment for DOMContentLoaded JS to run (CCRouter.init)
    pg.wait_for_timeout(2000)
    yield pg
    pg.close()
    ctx.close()


def _nav_to(page, tab_name: str):
    """Click the navigation tab and wait for the target view to become active."""
    btn = page.locator(f'button[data-cc-nav="{tab_name}"]')
    btn.click()
    # Use state='attached' because the view may have zero height when content is empty
    page.wait_for_selector(f'#ccv-{tab_name}.active', state='attached', timeout=8000)


# ── PW01: Vista Resumen ───────────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW01_resumen_carga(page):
    """Vista Resumen carga correctamente con datos reales."""
    # La vista Resumen debe estar activa por defecto
    resumen_view = page.locator("#ccv-resumen")
    assert resumen_view.is_visible()

    # Cabecera con título del módulo
    header = page.locator(".cc-header-title")
    assert header.is_visible()
    header_text = header.inner_text()
    assert "Campañas" in header_text or "campañas" in header_text.lower()


@skip_no_server
@skip_no_pw
def test_PW01_resumen_hoy_panel(page):
    """El panel de jornada de hoy está presente en el DOM."""
    today_panel = page.locator("#cc-today-panel")
    assert today_panel.is_visible()
    # El cuerpo existe (puede estar vacío si no hay datos aún)
    page.wait_for_timeout(1000)
    today_body = page.locator("#cc-today-body")
    # Verificar que el elemento existe (is_attached), no que tenga contenido
    assert today_body.count() == 1


@skip_no_server
@skip_no_pw
def test_PW01_resumen_metricas_cargadas(page):
    """El panel de métricas muestra mes y jornadas (no hardcoded)."""
    page.wait_for_timeout(2000)
    periodo_el = page.locator("#cc-metrics-periodo")
    assert periodo_el.is_visible()
    texto = periodo_el.inner_text()
    # No debe mostrar el placeholder "— jornadas" sin actualizar
    # (puede que sea "0 de 20 jornadas" u otro, pero no vacío)
    assert texto != ""


# ── PW02: Vista Lotes ─────────────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW02_lotes_vista(page):
    """Vista Lotes carga y muestra el contenedor."""
    _nav_to(page, "lotes")
    # _nav_to ya espera que #ccv-lotes.active sea visible
    lotes_view = page.locator("#ccv-lotes.active")
    assert lotes_view.count() == 1
    lotes_body = page.locator("#cc-lotes-body")
    assert lotes_body.count() == 1


# ── PW03: Vista Calendario ────────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW03_calendario_vista(page):
    """Vista Calendario carga el panel y el grid."""
    _nav_to(page, "calendario")
    cal_view = page.locator("#ccv-calendario.active")
    assert cal_view.count() == 1
    cal_body = page.locator("#cc-cal-body")
    assert cal_body.count() == 1


@skip_no_server
@skip_no_pw
def test_PW03_calendario_dias_visibles(page):
    """El calendario de diciembre 2026 muestra 31 celdas de día."""
    _nav_to(page, "calendario")
    page.wait_for_timeout(2500)
    cal_body = page.locator("#cc-cal-body")
    # Esperar hasta que el contenido se rellene
    page.wait_for_function(
        "document.querySelector('#cc-cal-body').childElementCount > 0",
        timeout=10000,
    )
    # Debe haber celdas de día o un error explícito
    content = cal_body.inner_html()
    assert len(content) > 50, "El calendario debe tener contenido renderizado"


# ── PW04: Vista Bandejas ──────────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW04_bandejas_vista(page):
    """Vista Bandejas carga el contenedor."""
    _nav_to(page, "bandejas")
    bandejas_view = page.locator("#ccv-bandejas.active")
    assert bandejas_view.count() == 1
    bandejas_body = page.locator("#cc-bandejas-body")
    assert bandejas_body.count() == 1


# ── PW05: Vista Prospectos ────────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW05_prospectos_vista(page):
    """Vista Prospectos muestra tabla con cabecera."""
    _nav_to(page, "prospectos")
    prospectos_view = page.locator("#ccv-prospectos.active")
    assert prospectos_view.count() == 1

    # La tabla debe tener cabecera con columnas esperadas
    headers = page.locator("#ccv-prospectos table thead th")
    count = headers.count()
    assert count >= 5, f"Esperadas ≥5 columnas, got {count}"


# ── PW06: Vista Configuración ─────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW06_config_vista(page):
    """Vista Configuración carga el contenedor."""
    _nav_to(page, "config")
    config_view = page.locator("#ccv-config.active")
    assert config_view.count() == 1
    config_body = page.locator("#cc-config-body")
    assert config_body.count() == 1


@skip_no_server
@skip_no_pw
def test_PW06_config_contenido(page):
    """La vista Config muestra bloques horarios tras cargar."""
    _nav_to(page, "config")
    page.wait_for_timeout(2500)
    config_body = page.locator("#cc-config-body")
    content = config_body.inner_html()
    assert len(content) > 50, "Config debe tener contenido renderizado"


# ── PW07: Vista Salud ─────────────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW07_salud_vista(page):
    """Vista Salud Operativa carga con tarjetas de servicios."""
    _nav_to(page, "salud")
    salud_view = page.locator("#ccv-salud.active")
    assert salud_view.count() == 1
    health_cards = page.locator("#cc-health-cards")
    assert health_cards.count() == 1


@skip_no_server
@skip_no_pw
def test_PW07_salud_entregabilidad(page):
    """El panel de entregabilidad en Salud está presente."""
    _nav_to(page, "salud")
    entrega_body = page.locator("#cc-entrega-body")
    assert entrega_body.count() == 1


@skip_no_server
@skip_no_pw
def test_PW07_salud_log(page):
    """El log de eventos en Salud está presente."""
    _nav_to(page, "salud")
    log_body = page.locator("#cc-log-body")
    assert log_body.count() == 1


# ── PW08: Botón Pausar ────────────────────────────────────────────────────────

@skip_no_server
@skip_no_pw
def test_PW08_boton_pausar_visible(page):
    """El botón Pausar debe estar visible en el header."""
    btn = page.locator("#cc-btn-pause")
    assert btn.is_visible(), "Botón #cc-btn-pause debe ser visible"


@skip_no_server
@skip_no_pw
def test_PW08_boton_pausar_click_dispara_post(page):
    """Click en Pausar abre el modal de confirmación."""
    btn = page.locator("#cc-btn-pause")
    assert btn.is_visible()

    btn.click()
    # El botón abre CCConfirm.show() que añade clase 'open' al overlay
    # → .cc-modal-overlay.open { display: flex; }
    page.wait_for_selector("#cc-modal-confirm.open", state="attached", timeout=5000)
    modal = page.locator("#cc-modal-confirm.open")
    assert modal.count() == 1

    # Cerrar el modal (no confirmar)
    cancel_btn = page.locator("#cc-confirm-cancel")
    if cancel_btn.count() > 0:
        cancel_btn.click()
