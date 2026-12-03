"""
Scraper para Roblex — roblex.pe

SPA Angular. Endpoint público descubierto en el bundle JS (entorno de producción):
  GET https://operations.roblex.pe/valuation/active-valuation
  Respuesta: {"amountBuy":"3.4650","amountSale":"3.4800","active":true,
              "createdAt":"2026-12-03T09:18:54.000Z",...}

No requiere autenticación. Los datos también se embeben en el HTML SSR del sitio.
"""
import time
import requests
from app.utils.formatters import now_peru
from .base import BaseScraper, RateResult

_API_URL  = "https://operations.roblex.pe/valuation/active-valuation"
_RATE_MIN = 2.5
_RATE_MAX = 6.0


class RoblexScraper(BaseScraper):
    slug = "roblex"
    url  = "https://roblex.pe"

    def fetch(self) -> RateResult:
        t0 = time.monotonic()

        headers = self.get_json_headers()
        headers["Referer"] = "https://roblex.pe/"
        headers["Origin"]  = "https://roblex.pe"

        sess = self.get_session()
        resp = sess.get(_API_URL, headers=headers, timeout=12, verify=False)
        resp.raise_for_status()

        data = resp.json()
        buy  = float(data["amountBuy"])
        sell = float(data["amountSale"])

        if not data.get("active", True):
            raise ValueError("Roblex: valuación no está activa")

        if not (_RATE_MIN < buy < _RATE_MAX and _RATE_MIN < sell < _RATE_MAX):
            raise ValueError(
                f"Roblex: tasas fuera de rango buy={buy} sell={sell} "
                f"(esperado {_RATE_MIN}–{_RATE_MAX})"
            )
        if buy >= sell:
            raise ValueError(
                f"Roblex: buy ({buy}) >= sell ({sell}) — dato inválido"
            )

        ms = int((time.monotonic() - t0) * 1000)
        return RateResult(
            slug=self.slug,
            buy_rate=buy,
            sell_rate=sell,
            scraped_at=now_peru(),
            response_ms=ms,
            source="direct",
        )
