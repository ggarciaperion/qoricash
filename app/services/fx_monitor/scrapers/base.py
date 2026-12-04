"""
Clase base para todos los scrapers de competidores
"""
import os
import time
import random
import logging
import threading
import requests
from dataclasses import dataclass
from datetime import datetime
from app.utils.formatters import now_peru

logger = logging.getLogger(__name__)

# ── Proxy HTTP opcional ───────────────────────────────────────────────────────
# Si se define SCRAPER_PROXY_URL en las variables de entorno, TODOS los scrapers
# enrutarán sus requests a través de ese proxy (residencial o datacenter alternativo).
# Formato: http://user:pass@host:port  o  http://host:port  (sin auth)
# Servicios compatibles: WebShare.io, BrightData, Oxylabs, ScraperAPI, etc.
# Ejemplo ScraperAPI: http://scraperapi:TU_API_KEY@proxy-server.scraperapi.com:8001
_PROXY_URL: str = os.environ.get('SCRAPER_PROXY_URL', '')

# ── Shared per-URL JSON response cache ───────────────────────────────────────
# Evita requests HTTP duplicadas cuando dos scrapers apuntan al mismo endpoint.
# Caso conocido: TuCambio y CambiaFX usan exactamente https://cambiafx.pe/api/tc
# con la misma estructura de respuesta y la misma semántica de valores.
# TTL 60s (mismo valor que el caché CED) — suficiente para un ciclo de scraping.
# Comportamiento ante falla: solo cachea éxitos. Si el primer intento falla,
# el segundo scraper hace su propio request (comportamiento normal de fallo).
_shared_url_cache_lock = threading.Lock()
_shared_url_cache: dict = {}   # url → (json_data, monotonic_ts)
_SHARED_URL_TTL = 60.0         # segundos


def shared_json_get(session: requests.Session, url: str, **kwargs) -> dict:
    """
    GET con caché JSON compartida por URL (TTL 60s).
    Si otro scraper ya consultó este endpoint en los últimos 60s,
    devuelve el resultado cacheado sin hacer un nuevo request HTTP.
    Solo cachea respuestas exitosas (raise_for_status implícito).
    """
    now = time.monotonic()
    with _shared_url_cache_lock:
        entry = _shared_url_cache.get(url)
        if entry:
            data, ts = entry
            if now - ts < _SHARED_URL_TTL:
                return data

    resp = session.get(url, **kwargs)
    resp.raise_for_status()
    data = resp.json()

    with _shared_url_cache_lock:
        _shared_url_cache[url] = (data, time.monotonic())

    return data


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
    slug: str
    url:  str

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
        """Session con proxy configurado si SCRAPER_PROXY_URL está definido."""
        sess = requests.Session()
        if _PROXY_URL:
            sess.proxies.update({"http": _PROXY_URL, "https": _PROXY_URL})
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
