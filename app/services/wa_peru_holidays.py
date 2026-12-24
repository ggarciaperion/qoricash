"""
wa_peru_holidays.py — Feriados nacionales de Perú para el motor comercial WA.

Fuente: Decreto Supremo y tradición legal peruana.
Feriados fijos (año cualquiera):
  01-01  Año Nuevo
  05-01  Día del Trabajo
  06-29  San Pedro y San Pablo
  07-28  Fiestas Patrias — Día de la Independencia
  07-29  Fiestas Patrias — Gran Parada Militar
  08-30  Santa Rosa de Lima
  10-08  Combate de Angamos
  11-01  Todos los Santos
  12-08  Inmaculada Concepción
  12-09  Batalla de Ayacucho (Ley 31381)
  12-25  Navidad

Feriados variables (Semana Santa, calculados por año):
  Jueves Santo
  Viernes Santo

Nota: algunos años el gobierno peruano añade puentes o feriados extraordinarios
por decreto. Estos NO están codificados aquí. Para máxima precisión consultar
el DS vigente del año correspondiente. Esta implementación es conservadora:
solo excluye los feriados legalmente establecidos.
"""
from __future__ import annotations
from datetime import date, timedelta
from functools import lru_cache

# Feriados fijos (mes, día)
_FIJOS = [
    (1,  1),   # Año Nuevo
    (5,  1),   # Día del Trabajo
    (6,  29),  # San Pedro y San Pablo
    (7,  28),  # Fiestas Patrias I
    (7,  29),  # Fiestas Patrias II
    (8,  30),  # Santa Rosa de Lima
    (10, 8),   # Combate de Angamos
    (11, 1),   # Todos los Santos
    (12, 8),   # Inmaculada Concepción
    (12, 9),   # Batalla de Ayacucho (Ley 31381)
    (12, 25),  # Navidad
]


def _pascua(anio: int) -> date:
    """Algoritmo de Butcher para calcular el Domingo de Pascua."""
    a = anio % 19
    b = anio // 100
    c = anio % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(anio, mes, dia)


@lru_cache(maxsize=10)
def get_feriados(anio: int) -> frozenset[date]:
    """Retorna frozenset de feriados para el año dado. Resultado cacheado."""
    feriados = {date(anio, mes, dia) for mes, dia in _FIJOS}
    # Semana Santa (Jueves y Viernes Santos = Pascua - 3 y -2 días)
    pascua = _pascua(anio)
    feriados.add(pascua - timedelta(days=3))  # Jueves Santo
    feriados.add(pascua - timedelta(days=2))  # Viernes Santo
    return frozenset(feriados)


def is_feriado(fecha: date) -> bool:
    """True si la fecha es feriado nacional peruano."""
    return fecha in get_feriados(fecha.year)


def es_dia_laborable(fecha: date) -> bool:
    """True si la fecha es lunes-viernes y NO es feriado."""
    return fecha.weekday() < 5 and not is_feriado(fecha)


def dias_laborables_del_mes(anio: int, mes: int) -> list[date]:
    """Lista de días laborables (lun-vie, no feriados) del mes."""
    from calendar import monthrange
    _, ultimo = monthrange(anio, mes)
    return [
        date(anio, mes, d)
        for d in range(1, ultimo + 1)
        if es_dia_laborable(date(anio, mes, d))
    ]
