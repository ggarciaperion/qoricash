"""
Scraper para Cambio Seguro — cambioseguro.com

Cambio 2026-12: el sitio migró a Nuxt.js (SPA). El HTML ya no contiene tasas
estáticas — el widget JS las carga dinámicamente.

Fuente descubierta: Firebase Realtime Database pública en:
  GET https://cambioseguro-1549467225171.firebaseio.com/rates.json
  Respuesta: {"purchase_price": 3.46, "sale_price": 3.487,
              "created_at": "2026-12-03T15:12:03.168Z", ...}

No requiere autenticación. created_at = timestamp de la última actualización.
"""
import time
import requests
from app.utils.formatters import now_peru
from .base import BaseScraper, RateResult

_API_URL  = "https://cambioseguro-1549467225171.firebaseio.com/rates.json"
_RATE_MIN = 2.5
_RATE_MAX = 6.0


class CambioSeguroScraper(BaseScraper):
    slug = "cambioseguro"
    url  = "https://cambioseguro.com"

    def fetch(self) -> RateResult:
        t0 = time.monotonic()

        headers = self.get_json_headers()
        headers["Referer"] = "https://cambioseguro.com/"
        headers["Origin"]  = "https://cambioseguro.com"

        sess = self.get_session()
        resp = sess.get(_API_URL, headers=headers, timeout=10, verify=False)
        resp.raise_for_status()

        data = resp.json()
        buy  = float(data["purchase_price"])
        sell = float(data["sale_price"])

        if not (_RATE_MIN < buy < _RATE_MAX and _RATE_MIN < sell < _RATE_MAX):
            raise ValueError(
                f"CambioSeguro: tasas fuera de rango buy={buy} sell={sell} "
                f"(esperado {_RATE_MIN}–{_RATE_MAX})"
            )
        if buy >= sell:
            raise ValueError(
                f"CambioSeguro: buy ({buy}) >= sell ({sell}) — dato inválido"
            )

        ms = int((time.monotonic() - t0) * 1000)
        return RateResult(slug=self.slug, buy_rate=buy, sell_rate=sell,
                          scraped_at=now_peru(), response_ms=ms, source="direct")
