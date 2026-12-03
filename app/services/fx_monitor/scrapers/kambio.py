"""
Scraper para Kambio — kambio.com.pe

SPA React/Vite (kambio.com.pe). Endpoint público REST descubierto en el bundle JS:
  GET https://kambio.com.pe/api/rates/current
  Respuesta: {"id":26371,"buy":3.469,"sell":3.478,"createdAt":"2026-12-03T14:14:40.211Z",...}

No requiere autenticación. Base URL del cliente Axios: https://kambio.com.pe/api
"""
import time
import requests
from app.utils.formatters import now_peru
from .base import BaseScraper, RateResult

_API_URL  = "https://kambio.com.pe/api/rates/current"
_RATE_MIN = 2.5
_RATE_MAX = 6.0


class KambioScraper(BaseScraper):
    slug = "kambio"
    url  = "https://www.kambio.com.pe"

    def fetch(self) -> RateResult:
        t0 = time.monotonic()

        headers = self.get_json_headers()
        headers["Referer"] = "https://www.kambio.com.pe/"
        headers["Origin"]  = "https://www.kambio.com.pe"

        sess = self.get_session()
        resp = sess.get(_API_URL, headers=headers, timeout=12, verify=False)
        resp.raise_for_status()

        data = resp.json()
        buy  = float(data["buy"])
        sell = float(data["sell"])

        if not (_RATE_MIN < buy < _RATE_MAX and _RATE_MIN < sell < _RATE_MAX):
            raise ValueError(
                f"Kambio: tasas fuera de rango buy={buy} sell={sell} "
                f"(esperado {_RATE_MIN}–{_RATE_MAX})"
            )
        if buy >= sell:
            raise ValueError(
                f"Kambio: buy ({buy}) >= sell ({sell}) — dato inválido"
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
