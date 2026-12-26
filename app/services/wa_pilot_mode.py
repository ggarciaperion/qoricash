"""
wa_pilot_mode.py — Modo piloto para WhatsApp Fase 3C.

WA_PILOT_NUMBERS: lista separada por comas de números (9 dígitos o E.164) autorizados
                  a recibir mensajes de las nuevas funcionalidades.

Reglas:
  - Lista vacía    → BLOQUEADO (fail-closed: sin lista = ningún número autorizado)
  - Lista inválida → BLOQUEADO
  - Número no listado → BLOQUEADO
  - Solo aplica cuando WA_PILOT_MODE=true; en otro caso retorna True (sin restricción)

Los tests de producción nunca deben usar clientes reales como destinatarios de prueba.
"""
import logging
import os

log = logging.getLogger(__name__)

_PILOT_MODE_VAR = 'WA_PILOT_MODE'
_PILOT_NUMBERS_VAR = 'WA_PILOT_NUMBERS'


def _pilot_activo() -> bool:
    return os.environ.get(_PILOT_MODE_VAR, 'false').lower() == 'true'


def _numeros_autorizados() -> frozenset:
    raw = os.environ.get(_PILOT_NUMBERS_VAR, '').strip()
    if not raw:
        return frozenset()
    nums = set()
    for n in raw.split(','):
        n = n.strip().lstrip('+')
        if n.startswith('51') and len(n) == 11:
            n = n[2:]
        if len(n) == 9 and n.isdigit():
            nums.add(n)
    return frozenset(nums)


def numero_autorizado_piloto(numero: str) -> bool:
    """
    Retorna True si el número puede recibir mensajes en modo piloto.
    Si WA_PILOT_MODE != true, siempre retorna True (sin restricción).
    Si WA_PILOT_MODE=true y la lista está vacía → BLOQUEADO.
    """
    if not _pilot_activo():
        return True

    autorizados = _numeros_autorizados()
    if not autorizados:
        log.warning('[piloto] WA_PILOT_MODE=true pero WA_PILOT_NUMBERS vacío — BLOQUEANDO todos')
        return False

    # Normalizar el número entrante a 9 dígitos
    n = numero.strip().lstrip('+')
    if n.startswith('51') and len(n) == 11:
        n = n[2:]
    n9 = n[-9:] if len(n) >= 9 else n

    autorizado = n9 in autorizados
    if not autorizado:
        log.info('[piloto] Número ...%s NO en lista piloto — bloqueado', n9[-4:] if n9 else '????')
    return autorizado


def validar_config_piloto() -> dict:
    """
    Valida la configuración del modo piloto.
    Útil para el dashboard y logs de arranque.
    """
    activo = _pilot_activo()
    autorizados = _numeros_autorizados() if activo else frozenset()
    return {
        'pilot_mode': activo,
        'numeros_autorizados': len(autorizados),
        'config_valida': (not activo) or (len(autorizados) > 0),
    }
