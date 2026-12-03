"""
Scraper para Kambista — kambista.com

Cambio 2026-12: la página /tc fue eliminada y redirige al homepage.
Las tasas están embebidas directamente en el homepage como:
  var rates = { bid: 3.429, ask: 3.455 };
  bid = compra (USD → PEN), ask = venta (PEN → USD)
Los spans #kmc-bid y #kmc-ask en el DOM muestran los mismos valores.
"""
import re
import time
from app.utils.formatters import now_peru
from .base import BaseScraper, RateResult

_RATES_RE = re.compile(
    r'var\s+rates\s*=\s*\{\s*bid\s*:\s*([\d.]+)\s*,\s*ask\s*:\s*([\d.]+)\s*\}'
)


class KambistaScraper(BaseScraper):
    slug = "kambista"
    url  = "https://kambista.com"

    def fetch(self) -> RateResult:
        t0   = time.monotonic()
        sess = self.get_session()
        resp = sess.get(self.url, headers=self.get_headers(), timeout=12, verify=False)
        ms   = int((time.monotonic() - t0) * 1000)
        resp.raise_for_status()

        m = _RATES_RE.search(resp.text)
        if not m:
            raise ValueError(
                "Kambista: no se encontró 'var rates = { bid: X, ask: Y }' en el homepage"
            )

        buy  = self._parse_rate(m.group(1))   # bid = compra
        sell = self._parse_rate(m.group(2))   # ask = venta

        return RateResult(slug=self.slug, buy_rate=buy, sell_rate=sell,
                          scraped_at=now_peru(), response_ms=ms)
