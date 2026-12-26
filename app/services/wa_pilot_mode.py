"""
wa_pilot_mode.py — Modo piloto para WhatsApp Fase 3C.

WA_PILOT_NUMBERS: lista separada por comas de números (9 dígitos o E.164 +51) autorizados
                  a recibir mensajes de las nuevas funcionalidades.

Reglas de seguridad:
  - WA_PILOT_MODE ausente/vacío/no-'true' → sin restricción (producción abierta)
  - WA_PILOT_MODE=true + lista vacía/inválida → BLOQUEADO fail-closed
  - Número no listado → BLOQUEADO
  - Formato aceptado: 9 dígitos exactos, o +51XXXXXXXXX / 51XXXXXXXXX (11 dígitos con país)
  - Formatos no reconocidos → BLOQUEADO (nunca coincidencia por sufijo)

La apertura comercial general requiere WA_PILOT_MODE=false explícito.
No usar clientes reales como destinatarios de prueba piloto.
"""
import logging
import os
from typing import Optional

log = logging.getLogger(__name__)

_PILOT_MODE_VAR   = 'WA_PILOT_MODE'
_PILOT_NUMBERS_VAR = 'WA_PILOT_NUMBERS'


def _pilot_activo() -> bool:
    return os.environ.get(_PILOT_MODE_VAR, 'false').lower() == 'true'


def _normalizar_9d(numero: str) -> Optional[str]:
    """
    Convierte número a exactamente 9 dígitos. Retorna None si no es reconocible.
    Formatos aceptados:
      '9XXXXXXXX'       (9 dígitos exactos, inicio con 9 = celular PE)
      '+519XXXXXXXX'    (E.164 con +51, 12 chars total)
      '519XXXXXXXX'     (sin +, 11 dígitos)
    Todo lo demás → None (rechazado, fail-safe).
    """
    n = str(numero).strip().lstrip('+')
    # Quitar prefijo 51 si resulta en exactamente 9 dígitos
    if n.startswith('51') and len(n) == 11 and n[2:].isdigit():
        return n[2:]
    # Exactamente 9 dígitos
    if len(n) == 9 and n.isdigit():
        return n
    return None


def _numeros_autorizados() -> frozenset:
    raw = os.environ.get(_PILOT_NUMBERS_VAR, '').strip()
    if not raw:
        return frozenset()
    nums = set()
    for token in raw.split(','):
        n9 = _normalizar_9d(token.strip())
        if n9:
            nums.add(n9)
        elif token.strip():
            log.warning('[piloto] Número inválido en WA_PILOT_NUMBERS, ignorado: %r', token.strip())
    return frozenset(nums)


def numero_autorizado_piloto(numero: str) -> bool:
    """
    Retorna True si el número puede recibir mensajes en modo piloto.
    Si WA_PILOT_MODE != 'true', siempre retorna True (sin restricción).
    Si WA_PILOT_MODE=true y la lista está vacía o el número no es reconocible → BLOQUEADO.
    Nunca hace coincidencia por sufijo — siempre normalización estricta.
    """
    if not _pilot_activo():
        return True

    autorizados = _numeros_autorizados()
    if not autorizados:
        log.warning('[piloto] WA_PILOT_MODE=true pero WA_PILOT_NUMBERS vacío/inválido — BLOQUEANDO')
        return False

    n9 = _normalizar_9d(numero)
    if n9 is None:
        log.warning('[piloto] Formato de número no reconocido: %r — BLOQUEANDO', numero[-4:])
        return False

    autorizado = n9 in autorizados
    if not autorizado:
        log.info('[piloto] Número ...%s NO en lista piloto — bloqueado', n9[-4:])
    return autorizado


def validar_config_piloto() -> dict:
    """
    Valida la configuración del modo piloto.
    Útil para el dashboard y logs de arranque.
    """
    activo    = _pilot_activo()
    autorizados = _numeros_autorizados() if activo else frozenset()
    return {
        'pilot_mode':         activo,
        'numeros_autorizados': len(autorizados),
        'config_valida':       (not activo) or (len(autorizados) > 0),
    }
