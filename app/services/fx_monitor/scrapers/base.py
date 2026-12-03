"""
Clase base para todos los scrapers de competidores
"""
import os
import time
import random
import logging
import requests
from dataclasses import dataclass
from datetime import datetime
from app.utils.formatters import now_peru

logger = logging.getLogger(__name__)

# ── Proxy HTTP opcional ───────────────────────────────────────────────────────
# SCRAPER_PROXY_URL   — proxy global para TODOS los scrapers.
# SCRAPER_CF_PROXY_URL — proxy solo para scrapers con cloudflare_protected=True.
#   Permite usar un proxy residencial caro solo donde es necesario (CF WAF)
#   y dejar el resto de los scrapers con conexión directa (o proxy barato).
#   Si SCRAPER_CF_PROXY_URL no está definido, se usa SCRAPER_PROXY_URL como fallback.
# Formato: http://user:pass@host:port  o  http://host:port  (sin auth)
# Servicios compatibles: WebShare.io, BrightData, Oxylabs, ScraperAPI, etc.
# Ejemplo ScraperAPI: http://scraperapi:TU_API_KEY@proxy-server.scraperapi.com:8001
_PROXY_URL:    str = os.environ.get('SCRAPER_PROXY_URL', '')
_CF_PROXY_URL: str = os.environ.get('SCRAPER_CF_PROXY_URL', '')

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]


@dataclass
class RateResult:
    slug:        str
    buy_rate:    float
    sell_rate:   float
    scraped_at:  datetime
    response_ms: int
    success:           bool     = True
    error:             str      = None
    source:            str      = 'direct'   # 'direct' | 'ced_direct' | 'ced_batch'
    source_updated_at: datetime = None       # timestamp del proveedor (solo CED); None si ausente/inválido/futuro


class BaseScraper:
    slug:                str
    url:                 str
    # True → scraper usa SCRAPER_CF_PROXY_URL cuando está definido.
    # Marcar en scrapers cuyo sitio está detrás de Cloudflare WAF que bloquea IPs cloud.
    cloudflare_protected: bool = False

    def get_headers(self):
        # NOTE: Accept-Encoding is intentionally omitted — setting it manually
        # prevents requests from auto-decompressing the response.
        # sec-* headers imitan un navegador real — ayudan a pasar filtros bot básicos.
        return {
            "User-Agent":                random.choice(USER_AGENTS),
            "Accept":                    "text/html,application/xhtml+xml,*/*;q=0.9",
            "Accept-Language":           "es-PE,es;q=0.9,en;q=0.8",
            "DNT":                       "1",
            "Connection":                "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "sec-ch-ua":                 '"Google Chrome";v="124", "Chromium";v="124", "Not-A.Brand";v="99"',
            "sec-ch-ua-mobile":          "?0",
            "sec-ch-ua-platform":        '"Windows"',
            "sec-fetch-dest":            "document",
            "sec-fetch-mode":            "navigate",
            "sec-fetch-site":            "none",
            "sec-fetch-user":            "?1",
            "Cache-Control":             "max-age=0",
        }

    def get_json_headers(self):
        h = self.get_headers()
        h["Accept"]        = "application/json, text/plain, */*"
        h["Referer"]       = self.url
        h["sec-fetch-dest"] = "empty"
        h["sec-fetch-mode"] = "cors"
        h["sec-fetch-site"] = "same-origin"
        del h["sec-fetch-user"]
        del h["Upgrade-Insecure-Requests"]
        return h

    def get_session(self) -> requests.Session:
        """
        Session con proxy configurado.
        - Si cloudflare_protected=True y SCRAPER_CF_PROXY_URL está definido → usa CF proxy.
        - Si SCRAPER_PROXY_URL está definido → proxy global para todos.
        - Si ninguno → conexión directa.
        """
        sess = requests.Session()
        proxy = (_CF_PROXY_URL if (self.cloudflare_protected and _CF_PROXY_URL) else _PROXY_URL)
        if proxy:
            sess.proxies.update({"http": proxy, "https": proxy})
        return sess

    def fetch(self) -> RateResult:
        raise NotImplementedError

    def safe_fetch(self) -> RateResult:
        """Wrapper con manejo de errores — nunca lanza excepción."""
        t0 = time.monotonic()
        try:
            result = self.fetch()
            return result
        except Exception as e:
            ms = int((time.monotonic() - t0) * 1000)
            logger.error(f"[{self.slug}] Error en scrape: {e}")
            return RateResult(
                slug=self.slug,
                buy_rate=0.0,
                sell_rate=0.0,
                scraped_at=now_peru(),
                response_ms=ms,
                success=False,
                error=str(e)[:255],
            )

    def _parse_rate(self, value) -> float:
        """Convierte string de precio a float de forma robusta."""
        if isinstance(value, (int, float)):
            return float(value)
        cleaned = str(value).strip().replace("\xa0", "").replace(",", ".").replace(" ", "")
        # Si tiene más de un punto, quitar los separadores de miles
        parts = cleaned.split(".")
        if len(parts) > 2:
            cleaned = "".join(parts[:-1]) + "." + parts[-1]
        return float(cleaned)
