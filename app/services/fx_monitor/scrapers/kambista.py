"""
Scraper para Kambista — kambista.com

La web carga tasas en dos pasos:
  1. HTML estático: var rates = { bid: X, ask: Y }  ← PLACEHOLDER desactualizado
  2. XHR al cargar: GET api.kambista.com/v1/exchange/calculates?...
     Responde {"tc":{"bid":3.461,"ask":3.486},...} ← tasas reales del mercado

El scraper llama directamente al API (paso 2). No requiere autenticación.
Verificado 2026-12-03: placeholder difiere ~0.03 del valor real.
"""
import time
from app.utils.formatters import now_peru
from .base import BaseScraper, RateResult

# Mismo endpoint que usa el calculador XHR del homepage.
# amount=100 es el valor por defecto del widget; solo importa para calcular
# el campo "exchange", no para bid/ask que son independientes del monto.
_API_URL  = (
    "https://api.kambista.com/v1/exchange/calculates"
    "?originCurrency=USD&destinationCurrency=PEN&active=S&amount=100"
)
_RATE_MIN = 2.5
_RATE_MAX = 6.0


class KambistaScraper(BaseScraper):
    slug = "kambista"
    url  = "https://kambista.com"

    def fetch(self) -> RateResult:
        t0 = time.monotonic()

        headers = self.get_json_headers()
        headers["Origin"]  = "https://kambista.com"
        headers["Referer"] = "https://kambista.com/"

        sess = self.get_session()
        resp = sess.get(_API_URL, headers=headers, timeout=10, verify=False)
        resp.raise_for_status()

        data = resp.json()
        tc   = data.get("tc", {})
        buy  = float(tc["bid"])   # compra: Kambista compra USD al cliente
        sell = float(tc["ask"])   # venta:  Kambista vende USD al cliente

        if not (_RATE_MIN < buy < _RATE_MAX and _RATE_MIN < sell < _RATE_MAX):
            raise ValueError(
                f"Kambista: tasas fuera de rango buy={buy} sell={sell} "
                f"(esperado {_RATE_MIN}–{_RATE_MAX})"
            )
        if buy >= sell:
            raise ValueError(
                f"Kambista: buy ({buy}) >= sell ({sell}) — dato inválido"
            )

        ms = int((time.monotonic() - t0) * 1000)
        return RateResult(slug=self.slug, buy_rate=buy, sell_rate=sell,
                          scraped_at=now_peru(), response_ms=ms, source="direct")
