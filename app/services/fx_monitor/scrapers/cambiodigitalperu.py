"""
Scraper para Cambio Digital Perú — cambiodigitalperu.com

Backend compartido (plataforma novodivisas). Endpoint público descubierto en
window.CD_API y el JS nd-monedas.js:
  GET https://novodivisaspro.pseperu.pro/api/digital/public/tc
  Header: X-Digital-Tenant: cambio-digital
  Respuesta: {"disponible":true,"compra":3.47,"venta":3.477,"moneda":"USD",
              "pizarra":[{"codigo":"USD","compra":3.47,"venta":3.477}],...}
"""
import time
import requests
from app.utils.formatters import now_peru
from .base import BaseScraper, RateResult

_API_URL  = "https://novodivisaspro.pseperu.pro/api/digital/public/tc"
_TENANT   = "cambio-digital"
_RATE_MIN = 2.5
_RATE_MAX = 6.0


class CambioDigitalPeruScraper(BaseScraper):
    slug = "cambiodigitalperu"
    url  = "https://cambiodigitalperu.com"

    def fetch(self) -> RateResult:
        t0 = time.monotonic()

        headers = self.get_json_headers()
        headers["X-Digital-Tenant"] = _TENANT
        headers["Referer"] = "https://cambiodigitalperu.com/"
        headers["Origin"]  = "https://cambiodigitalperu.com"

        sess = self.get_session()
        resp = sess.get(_API_URL, headers=headers, timeout=12, verify=False)
        resp.raise_for_status()

        data = resp.json()

        # Preferir pizarra[0] para USD explícito; fallback a nivel raíz
        pizarra = data.get("pizarra", [])
        usd = next((p for p in pizarra if str(p.get("codigo", "")).upper() == "USD"), None)
        if usd:
            buy  = float(usd["compra"])
            sell = float(usd["venta"])
        else:
            buy  = float(data["compra"])
            sell = float(data["venta"])

        if not (_RATE_MIN < buy < _RATE_MAX and _RATE_MIN < sell < _RATE_MAX):
            raise ValueError(
                f"CambioDigitalPeru: tasas fuera de rango buy={buy} sell={sell} "
                f"(esperado {_RATE_MIN}–{_RATE_MAX})"
            )
        if buy >= sell:
            raise ValueError(
                f"CambioDigitalPeru: buy ({buy}) >= sell ({sell}) — dato inválido"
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
