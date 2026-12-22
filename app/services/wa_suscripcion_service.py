"""
wa_suscripcion_service.py — Mecanismos de suscripción WA Fase 2.

ESTADO: Componentes implementados, desactivados en producción.
Para activar: WA_SUSCRIPCIONES_ACTIVAS=true (entorno de desarrollo únicamente).

Cuatro mecanismos:
  A. Chatbot WA     — gestión de preferencias vía conversación entrante
  B. Formulario web — componente reutilizable con verificación de titularidad
  C. Registro       — consentimiento opcional al crear cuenta de cliente
  D. Email          — confirmación doble opt-in vía enlace en correo

Ninguno incorpora consentimientos históricos automáticamente.
Ninguno condiciona el servicio a la aceptación de marketing WA.
"""
from __future__ import annotations
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta
from typing import Optional

log = logging.getLogger(__name__)

VERSION_TEXTO_ACTUAL = 'v2026-12-22'
POLITICA_URL = 'https://app.qoricash.pe/politica-privacidad'

# Tiempo de validez de un token de confirmación (email double opt-in)
TOKEN_TTL_HOURS = 48

# Cache en memoria de tokens pendientes (en producción usar Redis/DB)
_tokens_pendientes: dict[str, dict] = {}


def suscripciones_activas() -> bool:
    """Retorna True solo si los mecanismos están explícitamente habilitados."""
    return os.environ.get('WA_SUSCRIPCIONES_ACTIVAS', 'false').lower() == 'true'


# ── A. Chatbot WA ─────────────────────────────────────────────────────────────

def chatbot_procesar_mensaje(numero: str, texto: str) -> Optional[str]:
    """
    Detecta y procesa intenciones de gestión de consentimiento WA en mensajes entrantes.
    Retorna texto de respuesta o None si no es una solicitud de consentimiento.

    No activo en producción hasta que suscripciones_activas() == True.

    Intenciones reconocidas:
      SUSCRIBIR / AUTORIZAR / SÍ RECIBIR → inicia proceso de opt-in
      CANCELAR / DETENER / NO MÁS / BAJA → revoca consentimiento
      ESTADO → informa estado actual
    """
    if not suscripciones_activas():
        return None

    texto_norm = texto.upper().strip()

    if any(w in texto_norm for w in ['SUSCRIBIR', 'AUTORIZAR', 'SÍ RECIBIR', 'SI RECIBIR', 'RECIBIR TC']):
        return chatbot_iniciar_optin(numero)

    if any(w in texto_norm for w in ['CANCELAR', 'DETENER', 'NO MÁS', 'NO MAS', 'BAJA', 'STOP', 'UNSUB']):
        return chatbot_revocar(numero)

    if any(w in texto_norm for w in ['ESTADO', 'MI SUSCRIPCION', 'MI SUSCRIPCIÓN']):
        return chatbot_consultar_estado(numero)

    return None


def chatbot_iniciar_optin(numero: str) -> str:
    """
    Genera mensaje de solicitud de consentimiento para el chatbot.
    El usuario debe responder 'CONFIRMO' para completar el opt-in.
    """
    from app.services.wa_consent_service import get_estado
    estado = get_estado(numero)
    if estado == 'autorizado':
        return (
            '✅ Ya estás suscrito para recibir el tipo de cambio por WhatsApp.\n'
            'Responde CANCELAR si deseas darte de baja.'
        )
    return (
        '📲 *Qoricash — Tipo de Cambio por WhatsApp*\n\n'
        f'Al responder *CONFIRMO* aceptas recibir el tipo de cambio diario de Qoricash '
        f'por este número.\n\n'
        f'• Frecuencia: máx. 1 mensaje por semana hábil\n'
        f'• Puedes cancelar en cualquier momento con *CANCELAR*\n'
        f'• Política de privacidad: {POLITICA_URL}\n'
        f'• Versión del texto: {VERSION_TEXTO_ACTUAL}\n\n'
        '¿Deseas suscribirte? Responde *CONFIRMO*'
    )


def chatbot_confirmar_optin(numero: str, empresa: str = None, ruc: str = None) -> str:
    """Procesa la confirmación 'CONFIRMO' del usuario."""
    if not suscripciones_activas():
        return 'Servicio no disponible en este momento.'

    from app.services.wa_consent_service import grant
    from app.extensions import db
    try:
        grant(
            numero=numero,
            fuente='chatbot_wa',
            version_texto=VERSION_TEXTO_ACTUAL,
            evidencia={
                'canal': 'chatbot_wa',
                'accion': 'CONFIRMO',
                'timestamp': datetime.utcnow().isoformat(),
            },
            actor='chatbot_wa',
            empresa=empresa,
            ruc=ruc,
        )
        db.session.commit()
        return (
            '✅ ¡Listo! Estás suscrito para recibir el tipo de cambio por WhatsApp.\n'
            'Responde *CANCELAR* cuando quieras darte de baja.'
        )
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.chatbot] Error grant %s: %s', numero[-4:], e)
        return 'No se pudo completar la suscripción. Intenta más tarde.'


def chatbot_revocar(numero: str) -> str:
    """Procesa solicitud de baja desde el chatbot."""
    if not suscripciones_activas():
        return 'Servicio no disponible.'
    from app.services.wa_consent_service import revoke, get_estado
    from app.extensions import db
    estado_actual = get_estado(numero)
    if estado_actual not in ('autorizado', 'pendiente'):
        return '✅ No tienes una suscripción activa. No recibirás mensajes de Qoricash.'
    try:
        revoke(numero=numero, motivo='solicitud_via_chatbot', actor='chatbot_wa')
        db.session.commit()
        return '✅ Te has dado de baja correctamente. No recibirás más mensajes de Qoricash.'
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.chatbot] Error revoke %s: %s', numero[-4:], e)
        return 'No se pudo procesar la baja. Escríbenos a contacto@qoricash.pe.'


def chatbot_consultar_estado(numero: str) -> str:
    """Informa el estado de suscripción del número."""
    from app.services.wa_consent_service import get_estado
    estado = get_estado(numero)
    estados_msg = {
        'autorizado':       '✅ Estás suscrito. Recibes el TC semanalmente.',
        'revocado':         '❌ Tu suscripción está cancelada.',
        'bloqueado':        '🚫 Este número está bloqueado.',
        'pendiente':        '⏳ Tu solicitud está pendiente de confirmación.',
        'sin_autorizacion': '📭 No tienes suscripción activa.',
        'expirado':         '⏰ Tu suscripción expiró.',
    }
    return estados_msg.get(estado, f'Estado: {estado}')


# ── B. Formulario web ─────────────────────────────────────────────────────────

def web_generar_token_verificacion(numero: str, ip: str, user_agent: str) -> str:
    """
    Genera token HMAC para verificar que el número es del solicitante.
    En producción, enviar SMS/WA de verificación al número ingresado.
    En desarrollo, el token se devuelve directamente para testing.
    """
    secret = os.environ.get('SECRET_KEY', 'dev-secret-only')
    payload = f'{numero}:{ip}:{datetime.utcnow().strftime("%Y%m%d%H")}'
    token = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()[:16]
    return token


def web_procesar_formulario(numero: str, acepta_marketing: bool,
                            finalidad: str, version: str,
                            ip: str, referrer: str, empresa: str = None,
                            ruc: str = None) -> dict:
    """
    Procesa el formulario web de suscripción.

    - acepta_marketing=False → registra sin_autorizacion (válido, no condiciona acceso)
    - acepta_marketing=True → registra autorizado con evidencia completa
    - Casilla NO viene premarcada — es el JS del cliente quien lo garantiza

    Retorna dict con ok, estado, mensaje.
    """
    if not suscripciones_activas():
        return {'ok': False, 'error': 'Componente no disponible'}

    from app.services.wa_consent_service import grant, get_or_create
    from app.extensions import db

    if not acepta_marketing:
        # Registrar sin autorización (el usuario vio el formulario y no aceptó)
        try:
            c = get_or_create(numero, canal='web_form', empresa=empresa, ruc=ruc)
            db.session.commit()
            return {'ok': True, 'estado': 'sin_autorizacion',
                    'mensaje': 'Preferencia registrada. No recibirás mensajes de Qoricash WA.'}
        except Exception:
            db.session.rollback()
            return {'ok': False, 'error': 'Error interno'}

    evidencia = {
        'canal': 'web_form',
        'ip': ip,
        'referrer': referrer,
        'timestamp': datetime.utcnow().isoformat(),
        'acepta_politica': True,
    }
    try:
        grant(
            numero=numero, fuente='web_form', version_texto=version,
            evidencia=evidencia, actor='web_form',
            empresa=empresa, ruc=ruc,
        )
        db.session.commit()
        return {'ok': True, 'estado': 'autorizado',
                'mensaje': '¡Suscripción completada! Recibirás el TC de Qoricash por WhatsApp.'}
    except ValueError as e:
        db.session.rollback()
        return {'ok': False, 'error': str(e)}
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.web] Error: %s', e)
        return {'ok': False, 'error': 'Error interno al registrar suscripción'}


# ── C. Registro de clientes ───────────────────────────────────────────────────

def registro_procesar_consentimiento(numero: str, acepta_marketing_wa: bool,
                                     empresa: str = None, ruc: str = None,
                                     ip: str = None) -> dict:
    """
    Procesa el consentimiento WA al momento del registro de cliente.

    Principios:
    - El registro del cliente NO está condicionado a aceptar marketing WA
    - acepta_marketing_wa=False es válido y no impide el registro
    - La evidencia incluye el contexto del registro

    Retorna {'ok': True, 'consent_registrado': bool}
    """
    if not suscripciones_activas():
        return {'ok': True, 'consent_registrado': False, 'nota': 'mecanismo_inactivo'}

    from app.services.wa_consent_service import grant, get_or_create
    from app.extensions import db

    if not acepta_marketing_wa:
        try:
            get_or_create(numero, canal='registro_cliente', empresa=empresa, ruc=ruc)
            db.session.commit()
        except Exception:
            db.session.rollback()
        return {'ok': True, 'consent_registrado': False}

    evidencia = {
        'canal': 'registro_cliente',
        'ip': ip,
        'timestamp': datetime.utcnow().isoformat(),
        'contexto': 'registro_nuevo_cliente',
    }
    try:
        grant(
            numero=numero, fuente='registro_cliente',
            version_texto=VERSION_TEXTO_ACTUAL,
            evidencia=evidencia, actor='registro_cliente',
            empresa=empresa, ruc=ruc,
        )
        db.session.commit()
        return {'ok': True, 'consent_registrado': True}
    except ValueError as e:
        db.session.rollback()
        return {'ok': True, 'consent_registrado': False, 'nota': str(e)}
    except Exception:
        db.session.rollback()
        return {'ok': True, 'consent_registrado': False}


# ── D. Email double opt-in ────────────────────────────────────────────────────

def email_generar_token(numero: str, email_destino: str) -> str:
    """
    Genera token de confirmación para double opt-in por email.
    El usuario hace clic en el enlace y luego debe confirmar explícitamente.
    Hacer clic NO otorga consentimiento — requiere confirmación posterior.

    Token almacenado en caché con TTL de 48h.
    """
    token = secrets.token_urlsafe(32)
    _tokens_pendientes[token] = {
        'numero': numero,
        'email': email_destino,
        'creado': datetime.utcnow(),
        'confirmado': False,
    }
    log.info('[suscripcion.email] Token generado para confirmación')
    return token


def email_verificar_token(token: str) -> Optional[dict]:
    """
    Verifica que el token es válido y no ha expirado.
    Retorna los datos del token o None si inválido/expirado.
    Hacer clic en el enlace llama esta función — aún NO otorga consentimiento.
    """
    datos = _tokens_pendientes.get(token)
    if not datos:
        return None
    edad = datetime.utcnow() - datos['creado']
    if edad > timedelta(hours=TOKEN_TTL_HOURS):
        del _tokens_pendientes[token]
        return None
    return datos


def email_confirmar_suscripcion(token: str, ip: str, user_agent: str) -> dict:
    """
    Confirmación explícita del usuario (segundo paso del double opt-in).
    El usuario debe hacer clic Y confirmar activamente en la página.
    Otorga consentimiento solo tras esta confirmación explícita.
    """
    if not suscripciones_activas():
        return {'ok': False, 'error': 'Componente no disponible'}

    datos = email_verificar_token(token)
    if not datos:
        return {'ok': False, 'error': 'Token inválido o expirado'}

    if datos.get('confirmado'):
        return {'ok': False, 'error': 'Token ya utilizado'}

    numero = datos['numero']
    email_origen = datos['email']

    from app.services.wa_consent_service import grant
    from app.extensions import db

    evidencia = {
        'canal': 'email_confirmacion',
        'email_origen': email_origen,
        'ip_confirmacion': ip,
        'user_agent': user_agent[:100] if user_agent else None,
        'timestamp': datetime.utcnow().isoformat(),
        'pasos': 'clic_enlace + confirmacion_explicita',
    }

    try:
        grant(
            numero=numero, fuente='email_confirmacion',
            version_texto=VERSION_TEXTO_ACTUAL,
            evidencia=evidencia, actor='email_confirmacion',
        )
        db.session.commit()
        datos['confirmado'] = True
        return {'ok': True, 'estado': 'autorizado',
                'mensaje': '¡Suscripción confirmada! Recibirás el TC de Qoricash por WhatsApp.'}
    except ValueError as e:
        db.session.rollback()
        return {'ok': False, 'error': str(e)}
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.email] Error confirmar: %s', e)
        return {'ok': False, 'error': 'Error interno'}
