"""
Scraper para Dolarex — dolarex.pe

SPA Angular (api.dolarex.pe). La API pública solo expone la tasa de compra
(GET /transaccion/nueva, codigoDeA=USDPEN). La tasa de venta no está disponible
en ningún endpoint público. Se obtienen ambas tasas desde cuantoestaeldolar.pe
que las sincroniza en tiempo real.
"""
from .cuantoestaeldolar import CedBaseScraper


class DolarexScraper(CedBaseScraper):
    slug     = "dolarex"
    url      = "https://dolarex.pe"
    ced_path = "dolarex"
