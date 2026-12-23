"""
wa_consent_service.py — Gestión de consentimientos de marketing WhatsApp.

Reglas de negocio:
  - Estado inicial: 'sin_autorizacion' para cualquier número sin evidencia.
  - Solo se autoriza con acción explícita del usuario (no inferido).
  - grant() requiere version_texto y evidencia no vacía — no hay altas ficticias.
  - La revocación es irreversible salvo NUEVA autorización explícita con evidencia fresca.
  - Una baja global (no_contactar=True) prevalece sobre cualquier estado de consent.
  - is_authorized_for_marketing() re-verifica baja global y opt_out en cada consulta.
  - Fail-closed: errores de DB retornan False (no autorizado).
"""
from __future__ import annotations
import json
import logging
from datetime import datetime
from typing import Optional

from app.extensions import db
from app.models.wa_consent import WaConsent, WaConsentHistorial
from app.utils.formatters import now_peru

log = logging.getLogger(__name__)

FINALIDAD_MARKETING = 'marketing_wa'
FUENTES_VALIDAS = frozenset({
    'chatbot_wa', 'web_form', 'email_confirmacion', 'registro_cliente',
})
# Nota: 'manual_admin' no es fuente válida — no admite altas ficticias administrativas.


def get_consent(numero: str, finalidad: str = FINALIDAD_MARKETING) -> Optional[WaConsent]:
    """Busca el consent más reciente para el número y finalidad."""
    return (WaConsent.query
            .filter_by(numero=numero, finalidad=finalidad)
            .order_by(WaConsent.id.desc())
            .first())


def get_or_create(numero: str, finalidad: str = FINALIDAD_MARKETING,
                  canal: str = 'whatsapp', empresa: str = None,
                  ruc: str = None) -> WaConsent:
    """
    Obtiene o crea registro de consent. Estado inicial: 'sin_autorizacion'.
    No otorga autorización — solo crea el registro.
    """
    c = get_consent(numero, finalidad)
    if c:
        return c
    c = WaConsent(
        numero=numero, finalidad=finalidad, canal=canal,
        empresa=empresa, ruc=ruc, estado='sin_autorizacion',
    )
    db.session.add(c)
    db.session.flush()
    _registrar_historial(c, None, 'sin_autorizacion', actor='sistema', motivo='creado')
    log.info('[consent] Creado %s/%s estado=sin_autorizacion', numero, finalidad)
    return c


def grant(numero: str, fuente: str, version_texto: str,
          evidencia: dict, actor: str = 'usuario',
          finalidad: str = FINALIDAD_MARKETING, canal: str = 'whatsapp',
          empresa: str = None, ruc: str = None) -> WaConsent:
    """
    Otorga autorización explícita.

    Requiere:
      - fuente: origen verificable del consentimiento (ver FUENTES_VALIDAS)
      - version_texto: versión del texto de política aceptado (no puede ser None)
      - evidencia: dict no vacío con datos de respaldo (IP, session, referrer, etc.)

    No acepta:
      - fuentes no listadas en FUENTES_VALIDAS
      - evidencia vacía o None
      - version_texto vacío o None

    Si el estado previo era 'revocado', se requiere que la acción sea explícita y
    fresca (el caller debe garantizar que provino de nueva acción del usuario).
    """
    # Validaciones previas
    if not fuente or fuente not in FUENTES_VALIDAS:
        raise ValueError(
            f'fuente inválida: {fuente!r}. '
            f'Válidas: {sorted(FUENTES_VALIDAS)}'
        )
    if not version_texto or not str(version_texto).strip():
        raise ValueError('version_texto es requerido para otorgar consentimiento')
    if not evidencia or not isinstance(evidencia, dict):
        raise ValueError('evidencia debe ser un dict no vacío con datos verificables')

    # Verificar baja global — prevalece sobre todo
    try:
        from app.models.wa_prospecto_base import WaProspectoBase
        base = WaProspectoBase.query.filter_by(numero=numero).first()
        if base and base.no_contactar:
            raise ValueError(
                f'No se puede autorizar número con no_contactar=True'
            )
    except ValueError:
        raise
    except Exception as e:
        log.error('[consent] Error verificando baja global para grant: %s', e)
        raise RuntimeError('No se pudo verificar baja global — operación bloqueada') from e

    c = get_or_create(numero, finalidad=finalidad, canal=canal, empresa=empresa, ruc=ruc)
    if c.estado == 'bloqueado':
        log.warning('[consent] No se puede autorizar — BLOQUEADO')
        raise ValueError('Número bloqueado permanentemente — no se puede autorizar')

    estado_ant = c.estado
    c.estado           = 'autorizado'
    c.fecha_aceptacion = now_peru()
    c.fuente           = fuente
    c.version_texto    = str(version_texto).strip()
    c.evidencia        = json.dumps(evidencia, ensure_ascii=False)
    c.canal            = canal
    c.actualizado_en   = now_peru()
    _registrar_historial(c, estado_ant, 'autorizado', actor=actor,
                         motivo=f'fuente={fuente} version={version_texto}')
    log.info('[consent] Autorizado %s/%s via %s', numero, finalidad, fuente)
    return c


def revoke(numero: str, motivo: str = None, actor: str = 'usuario',
           finalidad: str = FINALIDAD_MARKETING) -> Optional[WaConsent]:
    """
    Revoca autorización. La revocación prevalece sobre sincronizaciones posteriores.
    Retorna None si no existe registro.
    """
    c = get_consent(numero, finalidad)
    if not c:
        log.info('[consent] Revocación para %s/%s — sin registro previo, creando', numero, finalidad)
        c = WaConsent(numero=numero, finalidad=finalidad, canal='whatsapp',
                      estado='revocado', fecha_revocacion=now_peru(),
                      motivo_revocacion=motivo)
        db.session.add(c)
        db.session.flush()
        _registrar_historial(c, None, 'revocado', actor=actor, motivo=motivo)
        return c
    if c.estado == 'revocado':
        return c
    estado_ant = c.estado
    c.estado             = 'revocado'
    c.fecha_revocacion   = now_peru()
    c.motivo_revocacion  = motivo
    c.actualizado_en     = now_peru()
    _registrar_historial(c, estado_ant, 'revocado', actor=actor, motivo=motivo)
    log.info('[consent] Revocado %s/%s', numero, finalidad)
    return c


def block(numero: str, motivo: str = None, actor: str = 'admin',
          finalidad: str = FINALIDAD_MARKETING) -> WaConsent:
    """Bloquea permanentemente. No puede revertirse desde la interfaz normal."""
    c = get_or_create(numero, finalidad=finalidad)
    if c.estado == 'bloqueado':
        return c
    estado_ant = c.estado
    c.estado           = 'bloqueado'
    c.fecha_revocacion = now_peru()
    c.motivo_revocacion= motivo
    c.actualizado_en   = now_peru()
    _registrar_historial(c, estado_ant, 'bloqueado', actor=actor, motivo=motivo)
    log.info('[consent] BLOQUEADO por %s', actor)
    return c


def is_authorized_for_marketing(numero: str) -> bool:
    """
    True ÚNICAMENTE si:
      1. No tiene baja global (no_contactar=False)
      2. No tiene opt-out WA (opt_out_wa=False)
      3. WaConsent.estado == 'autorizado' para marketing_wa

    No infiere autorización por email, sesión de chatbot, ni condición de cliente.
    Fail-closed: errores de DB retornan False.
    """
    try:
        from app.models.wa_prospecto_base import WaProspectoBase
        base = WaProspectoBase.query.filter_by(numero=numero).first()
        if base and base.no_contactar:
            return False
        if base and base.opt_out_wa:
            return False
    except Exception as e:
        log.error('[consent] Error verificando WaProspectoBase %s — fail-closed: %s', numero, e)
        return False

    try:
        c = get_consent(numero, FINALIDAD_MARKETING)
        if not c:
            return False
        return c.estado == 'autorizado'
    except Exception as e:
        log.error('[consent] Error verificando consent %s — fail-closed: %s', numero, e)
        return False


def get_estado(numero: str, finalidad: str = FINALIDAD_MARKETING) -> str:
    """Retorna estado del consent o 'sin_autorizacion' si no existe."""
    c = get_consent(numero, finalidad)
    return c.estado if c else 'sin_autorizacion'


def _registrar_historial(consent: WaConsent, estado_ant: Optional[str],
                         estado_nuevo: str, actor: str, motivo: str = None):
    h = WaConsentHistorial(
        consent_id=consent.id,
        estado_anterior=estado_ant,
        estado_nuevo=estado_nuevo,
        actor=actor,
        motivo=motivo,
    )
    db.session.add(h)
