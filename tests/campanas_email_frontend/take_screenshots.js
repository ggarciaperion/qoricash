/**
 * Screenshot generator — Fase 14C Flask integration
 * 7 vistas × 4 viewports = 28 screenshots
 *
 * Requisito: test server corriendo en puerto 3018
 *   python3 tests/campanas_email_frontend/server.py
 *
 * Uso:
 *   node tests/campanas_email_frontend/take_screenshots.js
 */
const { chromium } = require('/Users/gianpierre/.npm/_npx/705bc6b22212b352/node_modules/playwright');
const path = require('path');
const fs   = require('fs');

const BASE_URL = 'http://localhost:3018/campanas/email';
const OUT_DIR  = path.join(__dirname, 'screenshots');

const VIEWS = ['resumen', 'lotes', 'calendario', 'bandejas', 'prospectos', 'config', 'salud'];

const VIEWPORTS = [
  { width: 1440, height: 900,  label: '1440' },
  { width: 1280, height: 800,  label: '1280' },
  { width: 768,  height: 1024, label: '768'  },
  { width: 390,  height: 844,  label: '390'  },
];

if (!fs.existsSync(OUT_DIR)) fs.mkdirSync(OUT_DIR, { recursive: true });

(async () => {
  const browser = await chromium.launch({
    executablePath: '/Users/gianpierre/Library/Caches/ms-playwright/chromium_headless_shell-1259/chrome-headless-shell-mac-arm64/chrome-headless-shell',
  });
  let count = 0;

  for (const vp of VIEWPORTS) {
    const ctx  = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
    const page = await ctx.newPage();

    await page.goto(BASE_URL, { waitUntil: 'networkidle' });
    await page.waitForTimeout(800);  // let JS render initial view

    for (const view of VIEWS) {
      // Navigate via CC.Router
      await page.evaluate(v => {
        if (window.CC && CC.Router) CC.Router.go(v);
      }, view);
      await page.waitForTimeout(500);  // let API calls + render complete

      const file = path.join(OUT_DIR, `${vp.label}_${view}.png`);
      await page.screenshot({ path: file, fullPage: false });
      count++;
      process.stdout.write(`  [${count}/28] ${vp.label}px · ${view}\n`);
    }

    await ctx.close();
  }

  await browser.close();
  console.log(`\nDone — ${count} screenshots in ${OUT_DIR}`);
})();
