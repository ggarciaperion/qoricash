"""
Playwright screenshots — WhatsApp Comercial Unificado
Genera capturas desktop/mobile de los 4 tabs del módulo unificado.
Requiere sesión autenticada en producción o servidor local.

Uso:
  python3 tests/playwright_wa_unificado.py [--url http://localhost:5001] [--headless]
"""
import os, sys, argparse
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE_DIR  = Path(__file__).parent.parent
SHOTS_DIR = BASE_DIR / 'tests' / 'screenshots' / 'wa_unificado'
SHOTS_DIR.mkdir(parents=True, exist_ok=True)

VIEWPORTS = {
    'desktop_1440': {'width': 1440, 'height': 900},
    'laptop_1280':  {'width': 1280, 'height': 800},
    'tablet_768':   {'width': 768,  'height': 1024},
    'mobile_390':   {'width': 390,  'height': 844},
}

TABS = ['conversaciones', 'prospectos', 'campanas', 'configuracion']


def capture(base_url: str, headless: bool = True, skip_login: bool = False):
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)

        for vp_name, vp in VIEWPORTS.items():
            context = browser.new_context(
                viewport=vp,
                user_agent='Mozilla/5.0 (Playwright/QoriCash Screenshots)',
            )
            page = context.new_page()

            if not skip_login:
                # Navega al login
                page.goto(f'{base_url}/auth/login', timeout=30_000)
                page.screenshot(path=str(SHOTS_DIR / f'{vp_name}_00_login.png'))
                # Si hay credenciales de test disponibles, loguear automáticamente
                admin_user = os.environ.get('QORICASH_TEST_USER', '')
                admin_pass = os.environ.get('QORICASH_TEST_PASS', '')
                if admin_user and admin_pass:
                    page.fill('input[name="username"]', admin_user)
                    page.fill('input[name="password"]', admin_pass)
                    page.click('button[type="submit"]')
                    page.wait_for_load_state('networkidle')

            # Navegar al módulo unificado
            page.goto(f'{base_url}/whatsapp-comercial/', timeout=30_000)
            page.wait_for_load_state('networkidle')

            # Captura de cada tab
            for tab in TABS:
                page.goto(f'{base_url}/whatsapp-comercial/', timeout=30_000)
                page.wait_for_load_state('networkidle')
                # Click en el tab correspondiente
                page.click(f'[data-tab="{tab}"]', timeout=5_000)
                page.wait_for_timeout(800)
                fname = SHOTS_DIR / f'{vp_name}_{tab}.png'
                page.screenshot(path=str(fname), full_page=(vp_name.startswith('mobile')))
                print(f'  ✓ {fname.name}')

            context.close()

        browser.close()
    print(f'\nCapturas generadas en: {SHOTS_DIR}')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default='https://app.qoricash.pe', help='URL base')
    ap.add_argument('--headless', action='store_true', default=True)
    ap.add_argument('--skip-login', action='store_true', default=False)
    args = ap.parse_args()
    capture(args.url, args.headless, args.skip_login)
