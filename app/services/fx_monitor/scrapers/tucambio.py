"""
Scraper para TuCambio — tucambio.pe / cambiafx.pe
El backend real está en https://cambiafx.pe/api/tc
Respuesta: {"status":200,"data":[{"tc_compra":3.446,"tc_venta":3.47,...}]}
(verificado con inspección real del HTML + API, 2026-03)
"""
import time
import requests
from app.utils.formatters import now_peru
from .base import BaseScraper, RateResult, shared_json_get


class TuCambioScraper(BaseScraper):
    slug    = "tucambio"
    url     = "https://www.tucambio.pe"
    api_url = "https://cambiafx.pe/api/tc"

    def fetch(self) -> RateResult:
        t0 = time.monotonic()

        # TuCambio y CambiaFX comparten exactamente el mismo backend.
        # Verificación de equivalencia confirmada:
        #   endpoint   : https://cambiafx.pe/api/tc (mismo en ambos scrapers) ✓
        #   parámetros : ninguno (GET sin params) ✓
        #   semántica  : tc_compra = buy (cliente vende USD), tc_venta = sell ✓
        # shared_json_get cachea la respuesta 60s: si CambiaFX ya consultó este
        # endpoint en este ciclo, TuCambio reutiliza el dato sin un segundo request.
        data = shared_json_get(
            self.get_session(),
            self.api_url,
            headers={**self.get_json_headers(), "Referer": "https://www.tucambio.pe/"},
            timeout=10,
            verify=False,
        )
        ms = int((time.monotonic() - t0) * 1000)

        # Estructura: {"status":200,"data":[{"tc_compra":3.446,"tc_venta":3.47,...}]}
        items = data.get("data") or []
        if not items:
            raise ValueError("cambiafx.pe/api/tc devolvió data vacía")

        row  = items[0]
        buy  = self._parse_rate(row.get("tc_compra") or row.get("compra") or row.get("buy"))
        sell = self._parse_rate(row.get("tc_venta")  or row.get("venta")  or row.get("sell"))

        return RateResult(slug=self.slug, buy_rate=buy, sell_rate=sell,
                          scraped_at=now_peru(), response_ms=ms)
