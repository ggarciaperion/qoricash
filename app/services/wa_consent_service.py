"""
wa_consent_service.py — Gestión de consentimientos de marketing WhatsApp.

Reglas de negocio:
  - Estado inicial: 'sin_autorizacion' para cualquier número sin evidencia.
  - Solo se autoriza con acción explícita del usuario (no inferido).
  - La revocación es irreversible salvo nueva autorización explícita.
  - Por finalidad: 'marketing_wa' es la finalidad para prospección comercial.
  - is_authorized_for_marketing() retorna False para cualquier estado != 'autorizado'.
  - Restricción de baja global: si WaProspectoBase.no_contactar=True, bloquea
    independientemente del estado del consent.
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


def grant(numero: str, fuente: str, version_texto: str = None,
          evidencia: dict = None, actor: str = 'usuario',
          finalidad: str = FINALIDAD_MARKETING, canal: str = 'whatsapp',
          empresa: str = None, ruc: str = None) -> WaConsent:
    """
    Otorga autorización explícita. Solo válido cuando usuario realizó acción positiva.
    Registra fuente, versión del texto aceptado y evidencia verificable.
    """
    c = get_or_create(numero, finalidad=finalidad, canal=canal, empresa=empresa, ruc=ruc)
    if c.estado == 'bloqueado':
        log.warning('[consent] No se puede autorizar %s/%s — está BLOQUEADO', numero, finalidad)
        return c
    estado_ant = c.estado
    c.estado           = 'autorizado'
    c.fecha_aceptacion = now_peru()
    c.fuente           = fuente
    c.version_texto    = version_texto
    c.evidencia        = json.dumps(evidencia, ensure_ascii=False) if evidencia else None
    c.canal            = canal
    c.actualizado_en   = now_peru()
    _registrar_historial(c, estado_ant, 'autorizado', actor=actor,
                         motivo=f'fuente={fuente}')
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
        log.info('[consent] Revocación solicitada para %s/%s — sin registro previo', numero, finalidad)
        # Crear registro en estado revocado (trazabilidad)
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
    log.info('[consent] Revocado %s/%s motivo=%s', numero, finalidad, motivo)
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
    log.info('[consent] BLOQUEADO %s/%s por %s', numero, finalidad, actor)
    return c


def is_authorized_for_marketing(numero: str) -> bool:
    """
    True ÚNICAMENTE si existe registro 'autorizado' para marketing_wa.
    No infiere autorización por email, sesión de chatbot, ni condición de cliente.
    Verifica adicionalmente WaProspectoBase.no_contactar (baja global).
    """
    # Verificar baja global primero
    try:
        from app.models.wa_prospecto_base import WaProspectoBase
        base = WaProspectoBase.query.filter_by(numero=numero).first()
        if base and base.no_contactar:
            return False
        if base and base.opt_out_wa:
            return False
    except Exception as e:
        log.warning('[consent] No se pudo verificar WaProspectoBase para %s: %s', numero, e)
        return False  # fail-closed

    c = get_consent(numero, FINALIDAD_MARKETING)
    if not c:
        return False
    return c.estado == 'autorizado'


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
