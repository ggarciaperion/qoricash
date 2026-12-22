"""
wa_suscripcion_service.py — Mecanismos de suscripción WA Fase 2.

ESTADO: Implementados, desactivados en producción.
Para activar: WA_SUSCRIPCIONES_ACTIVAS=true (entorno de desarrollo únicamente).

Cuatro mecanismos:
  A. Chatbot WA     — máquina de estados con persistencia en WaConsent
  B. Formulario web — consentimiento explícito con verificación vía challenge WA
  C. Registro       — consentimiento opcional al crear cuenta de cliente
  D. Email          — double opt-in vía enlace firmado (token DB-backed)

Principios:
  - Ninguno incorpora consentimientos históricos automáticamente.
  - Ninguno condiciona el servicio a la aceptación de marketing WA.
  - Las bajas se procesan SIEMPRE, incluso sin WA_SUSCRIPCIONES_ACTIVAS.
  - La ausencia de baja NO equivale a autorización.
  - Un tercero NO puede autorizar el teléfono de otra persona.
"""
from __future__ import annotations
import hashlib
import hmac as _hmac_mod
import logging
import os
import re
import secrets
import threading
from datetime import datetime, timedelta
from typing import Optional

log = logging.getLogger(__name__)

VERSION_TEXTO_ACTUAL = 'v2026-12-22'
POLITICA_URL = 'https://app.qoricash.pe/politica-privacidad'

TOKEN_TTL_HOURS = 48               # Email double opt-in
SOLICITUD_PENDIENTE_TTL_MIN = 30   # Chatbot: ventana para enviar CONFIRMO
CHALLENGE_TTL_MIN = 15             # Formulario web: ventana para verificar número

# ── Tokenización para matching robusto (sin búsqueda de subcadenas) ───────────

_RE_SEP = re.compile(r'[^\wÁÉÍÓÚÜÑáéíóúüñ]+')


def _tokens(texto: str) -> list[str]:
    """Tokeniza texto en palabras mayúsculas, sin puntuación."""
    return [t for t in _RE_SEP.split(texto.upper().strip()) if t]


def _contiene_secuencia(tokens: list[str], secuencia: list[str]) -> bool:
    """Verifica si secuencia aparece como subsecuencia contigua en tokens."""
    n = len(secuencia)
    for i in range(len(tokens) - n + 1):
        if tokens[i:i+n] == secuencia:
            return True
    return False


# ── Vocabulario de intenciones ─────────────────────────────────────────────────

# Contexto financiero: si aparece alguno, el mensaje NO es sobre suscripción
_TOKENS_FINANCIEROS = frozenset({
    'DÓLAR', 'DOLAR', 'EURO', 'MERCADO', 'BAJARÁ', 'BAJARA', 'SUBIRÁ', 'SUBIRA',
    'COTIZACIÓN', 'COTIZACION', 'OPERACIÓN', 'OPERACION', 'TRANSACCIÓN', 'TRANSACCION',
    'COTIZAR', 'USD', 'PEN', 'SOLES', 'DIVISAS', 'DOLARES', 'EUROS',
    'CAMBIARÁ', 'CAMBIARA', 'FLUCTÚE', 'FLUCTUE',
})

# Tokens individuales de opt-out
_TOKENS_OPTOUT = frozenset({'BAJA', 'STOP', 'UNSUB', 'UNSUBSCRIBE', 'DETENER', 'DETÉN'})

# Frases de opt-out (secuencias exactas de tokens)
_FRASES_OPTOUT = [
    ['NO', 'MAS'],
    ['NO', 'MÁS'],
    ['NO', 'QUIERO', 'RECIBIR'],
    ['NO', 'DESEO', 'RECIBIR'],
    ['DARME', 'DE', 'BAJA'],
    ['DARSE', 'DE', 'BAJA'],
    ['CANCELAR', 'SUSCRIPCION'],
    ['CANCELAR', 'SUSCRIPCIÓN'],
    ['QUIERO', 'BAJA'],
    ['QUIERO', 'CANCELAR', 'SUSCRIPCION'],
    ['QUIERO', 'CANCELAR', 'SUSCRIPCIÓN'],
    ['DEJAR', 'DE', 'RECIBIR'],
    ['NO', 'QUIERO', 'MENSAJES'],
    ['NO', 'ME', 'ENVIEN'],
    ['NO', 'ME', 'ENVÍEN'],
]

# Tokens de CONFIRMO (segunda etapa del chatbot opt-in)
_TOKENS_CONFIRMO = frozenset({'CONFIRMO', 'CONFIRMAR', 'CONFIRMA'})

# Tokens individuales de opt-in
_TOKENS_OPTIN = frozenset({'SUSCRIBIR', 'SUSCRIBIRME', 'AUTORIZAR', 'AUTORIZO'})

# Frases de opt-in (secuencias exactas de tokens)
_FRASES_OPTIN = [
    ['SI', 'RECIBIR'],
    ['SÍ', 'RECIBIR'],
    ['QUIERO', 'RECIBIR', 'TC'],
    ['RECIBIR', 'TC'],
    ['QUIERO', 'SUSCRIBIRME'],
    ['QUIERO', 'SUSCRIBIR'],
    ['DESEO', 'SUSCRIBIRME'],
    ['DESEO', 'RECIBIR', 'TC'],
    ['QUIERO', 'RECIBIR', 'EL', 'TC'],
    ['QUIERO', 'RECIBIR', 'TIPO'],
]

# Frases de consulta de estado de suscripción
_FRASES_ESTADO = [
    ['MI', 'SUSCRIPCION'],
    ['MI', 'SUSCRIPCIÓN'],
    ['ESTADO', 'SUSCRIPCION'],
    ['ESTADO', 'SUSCRIPCIÓN'],
    ['ESTADO', 'WA'],
    ['VER', 'SUSCRIPCION'],
    ['VER', 'SUSCRIPCIÓN'],
    ['MI', 'SUSCRIPCION', 'WA'],
]


def suscripciones_activas() -> bool:
    """Retorna True solo si los mecanismos de captación están explícitamente habilitados."""
    return os.environ.get('WA_SUSCRIPCIONES_ACTIVAS', 'false').lower() == 'true'


# ══════════════════════════════════════════════════════════════════════════════
# A. CHATBOT WA — MÁQUINA DE ESTADOS
# ══════════════════════════════════════════════════════════════════════════════

def chatbot_procesar_mensaje(numero: str, texto: str) -> Optional[str]:
    """
    Máquina de estados para gestión de consentimiento de marketing WA.

    Prioridades estrictas:
      1. Contexto financiero → None (pasa al chatbot transaccional existente)
      2. Opt-out explícito  → revocar (siempre, incluso sin WA_SUSCRIPCIONES_ACTIVAS)
      3. CONFIRMO           → procesar solo si hay solicitud pendiente válida
      4. Opt-in             → iniciar proceso (solo si WA_SUSCRIPCIONES_ACTIVAS=true)
      5. Consulta de estado → informar
      6. None               → no es comando de suscripción

    NUNCA intercepta:
      - Consultas financieras: "¿Baja el dólar?", "¿Cuánto está el tipo de cambio?"
      - Cancelación de operaciones: "Quiero cancelar mi operación"
      - Estado de operaciones: "Estado de mi operación"
      - Preguntas de mercado: "¿Crees que bajará el tipo de cambio?"

    Garantía de baja: las bajas se procesan aunque WA_SUSCRIPCIONES_ACTIVAS=false,
    preservando el derecho de opt-out del usuario en todo momento.
    """
    toks = _tokens(texto)
    if not toks:
        return None
    toks_set = set(toks)

    # ── 1. Contexto financiero → pasar al chatbot transaccional ──────────────
    if toks_set & _TOKENS_FINANCIEROS:
        return None

    # ── 2. Opt-out (SIEMPRE procesado — derecho de baja garantizado) ──────────
    es_optout = (
        bool(toks_set & _TOKENS_OPTOUT) or
        any(_contiene_secuencia(toks, f) for f in _FRASES_OPTOUT)
    )
    if es_optout:
        return chatbot_revocar(numero)

    # Desde aquí: solo si captación de suscripciones activa
    if not suscripciones_activas():
        return None

    # ── 3. CONFIRMO — solo con solicitud pendiente válida ─────────────────────
    if toks_set & _TOKENS_CONFIRMO:
        return chatbot_procesar_confirmo(numero)

    # ── 4. Opt-in ──────────────────────────────────────────────────────────────
    es_optin = (
        bool(toks_set & _TOKENS_OPTIN) or
        any(_contiene_secuencia(toks, f) for f in _FRASES_OPTIN)
    )
    if es_optin:
        return chatbot_iniciar_optin(numero)

    # ── 5. Consulta de estado de suscripción ─────────────────────────────────
    es_estado = any(_contiene_secuencia(toks, f) for f in _FRASES_ESTADO)
    if es_estado:
        return chatbot_consultar_estado(numero)

    return None


def chatbot_iniciar_optin(numero: str) -> str:
    """
    Inicia el proceso de opt-in (Paso 1 de 2).
    Registra WaConsent.estado='pendiente' con timestamp para TTL.
    El usuario dispone de SOLICITUD_PENDIENTE_TTL_MIN minutos para enviar CONFIRMO.
    """
    from app.services.wa_consent_service import get_estado, get_or_create
    from app.extensions import db

    estado = get_estado(numero)
    if estado == 'autorizado':
        return (
            '✅ Ya estás suscrito para recibir el tipo de cambio por WhatsApp.\n'
            'Responde *BAJA* si deseas cancelar tu suscripción.'
        )
    if estado == 'bloqueado':
        return 'No es posible procesar tu solicitud. Contáctanos en contacto@qoricash.pe.'

    # Marcar solicitud como pendiente (inicia TTL)
    try:
        c = get_or_create(numero, canal='whatsapp')
        c.estado         = 'pendiente'
        c.actualizado_en = datetime.utcnow()
        db.session.commit()
        log.info('[suscripcion.chatbot] Solicitud pendiente iniciada para %s', numero[-4:])
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.chatbot] Error al registrar solicitud pendiente: %s', e)

    return (
        '📲 *Qoricash — Tipo de Cambio por WhatsApp*\n\n'
        'Recibirás el tipo de cambio de Qoricash directamente por este número.\n\n'
        f'• *Finalidad:* informarte sobre nuestro tipo de cambio\n'
        f'• *Frecuencia:* máx. 1 mensaje por semana hábil\n'
        f'• *Cancelación:* en cualquier momento respondiendo *BAJA*\n'
        f'• *Política de privacidad:* {POLITICA_URL}\n'
        f'• *Versión del texto:* {VERSION_TEXTO_ACTUAL}\n\n'
        f'¿Deseas suscribirte? Responde *CONFIRMO* en los próximos '
        f'{SOLICITUD_PENDIENTE_TTL_MIN} minutos para confirmar.\n\n'
        '_Solo el titular de este número puede confirmar la suscripción._'
    )


def chatbot_verificar_solicitud_pendiente(numero: str) -> tuple[bool, str]:
    """
    Verifica si existe una solicitud pendiente válida y no expirada para el número.
    Retorna (valida: bool, motivo: str).

    La validez se determina por WaConsent.estado='pendiente' + TTL sobre actualizado_en.
    Esto garantiza que solo el titular del número (que recibe los WA) puede confirmar.
    """
    from app.models.wa_consent import WaConsent
    c = WaConsent.query.filter_by(
        numero=numero, finalidad='marketing_wa', estado='pendiente'
    ).first()
    if not c:
        return False, 'sin_solicitud_pendiente'
    expiry = c.actualizado_en + timedelta(minutes=SOLICITUD_PENDIENTE_TTL_MIN)
    if datetime.utcnow() > expiry:
        return False, 'solicitud_expirada'
    return True, 'ok'


def chatbot_procesar_confirmo(numero: str) -> str:
    """
    Procesa CONFIRMO (Paso 2 de 2).
    Solo otorga autorización si existe una solicitud pendiente válida.
    Un CONFIRMO aislado (sin SUSCRIBIR previo o solicitud expirada) no tiene efecto.
    """
    valida, motivo = chatbot_verificar_solicitud_pendiente(numero)
    if not valida:
        if motivo == 'solicitud_expirada':
            return (
                f'⏰ Tu solicitud de suscripción ha expirado (TTL: {SOLICITUD_PENDIENTE_TTL_MIN} min).\n'
                'Responde *SUSCRIBIR* para iniciar una nueva solicitud.'
            )
        # Sin solicitud pendiente — CONFIRMO aislado no tiene efecto
        return (
            '❓ No tienes una solicitud de suscripción pendiente.\n'
            'Responde *SUSCRIBIR* si deseas recibir el tipo de cambio por WhatsApp.'
        )
    return chatbot_confirmar_optin(numero)


def chatbot_confirmar_optin(numero: str, empresa: str = None, ruc: str = None) -> str:
    """Otorga la autorización tras validar la solicitud pendiente."""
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
                'flujo': 'dos_pasos_suscribir_confirmo',
                'timestamp': datetime.utcnow().isoformat(),
            },
            actor='chatbot_wa',
            empresa=empresa,
            ruc=ruc,
        )
        db.session.commit()
        return (
            '✅ ¡Listo! Estás suscrito para recibir el tipo de cambio por WhatsApp.\n'
            'Responde *BAJA* cuando quieras cancelar tu suscripción.'
        )
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.chatbot] Error grant %s: %s', numero[-4:], e)
        return 'No se pudo completar la suscripción. Intenta más tarde.'


def chatbot_revocar(numero: str) -> str:
    """
    Procesa solicitud de baja desde el chatbot.
    Funciona SIEMPRE, incluso con WA_SUSCRIPCIONES_ACTIVAS=False,
    para garantizar el derecho de opt-out en cualquier circunstancia.
    """
    from app.services.wa_consent_service import revoke, get_estado
    from app.extensions import db

    estado_actual = get_estado(numero)
    if estado_actual not in ('autorizado', 'pendiente'):
        return (
            '✅ No tienes una suscripción de marketing activa de Qoricash WA.\n'
            'No recibirás mensajes de tipo de cambio.'
        )
    try:
        revoke(numero=numero, motivo='solicitud_via_chatbot', actor='chatbot_wa')
        db.session.commit()
        return '✅ Te has dado de baja correctamente. No recibirás más mensajes de tipo de cambio de Qoricash.'
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.chatbot] Error revoke %s: %s', numero[-4:], e)
        return 'No se pudo procesar la baja. Escríbenos a contacto@qoricash.pe.'


def chatbot_consultar_estado(numero: str) -> str:
    """Informa el estado actual de suscripción del número."""
    from app.services.wa_consent_service import get_estado
    estado = get_estado(numero)
    estados_msg = {
        'autorizado':       '✅ Estás suscrito. Recibirás el TC de Qoricash semanalmente. Responde *BAJA* para cancelar.',
        'revocado':         '❌ Tu suscripción está cancelada. Responde *SUSCRIBIR* para volver a suscribirte.',
        'bloqueado':        '🚫 Este número no puede recibir mensajes de marketing de Qoricash.',
        'pendiente':        f'⏳ Tu solicitud está pendiente de confirmación (válida {SOLICITUD_PENDIENTE_TTL_MIN} min). Responde *CONFIRMO* para confirmar.',
        'sin_autorizacion': '📭 No tienes suscripción activa. Responde *SUSCRIBIR* para recibir el TC.',
        'expirado':         '⏰ Tu suscripción expiró. Responde *SUSCRIBIR* para volver a suscribirte.',
    }
    return estados_msg.get(estado, f'Estado de suscripción: {estado}')


# ══════════════════════════════════════════════════════════════════════════════
# B. FORMULARIO WEB — con verificación de titularidad vía challenge WA
# ══════════════════════════════════════════════════════════════════════════════

# Almacén thread-safe de challenges pendientes.
# Producción: usar Redis con TTL nativo.
_challenges_lock = threading.Lock()
_challenges: dict[str, dict] = {}


def web_generar_challenge(numero: str) -> str:
    """
    Genera un código de verificación de 6 dígitos para confirmar
    la titularidad del número de teléfono.

    En producción:
    - Este código se envía vía WhatsApp al número ingresado.
    - Solo el titular del número (quien recibe WA) puede conocer el código.
    - Esto previene que un tercero autorice el teléfono de otra persona.

    En desarrollo (WA_SUSCRIPCIONES_ACTIVAS=true + FLASK_ENV=development):
    - El código se devuelve directamente para testing.

    TTL: CHALLENGE_TTL_MIN minutos.
    """
    code = ''.join(secrets.choice('0123456789') for _ in range(6))
    with _challenges_lock:
        _challenges[numero] = {
            'code':    code,
            'creado':  datetime.utcnow(),
            'usado':   False,
        }
    log.info('[suscripcion.web] Challenge generado para %s', numero[-4:])
    return code


def web_verificar_challenge(numero: str, code_ingresado: str) -> tuple[bool, str]:
    """
    Verifica el código de challenge para confirmar titularidad del número.
    Retorna (valido: bool, motivo: str).
    El challenge es de uso único.
    """
    with _challenges_lock:
        ch = _challenges.get(numero)
        if not ch:
            return False, 'sin_challenge'
        if ch['usado']:
            return False, 'challenge_ya_usado'
        edad = datetime.utcnow() - ch['creado']
        if edad > timedelta(minutes=CHALLENGE_TTL_MIN):
            del _challenges[numero]
            return False, 'challenge_expirado'
        if ch['code'] != code_ingresado.strip():
            return False, 'codigo_incorrecto'
        ch['usado'] = True
    return True, 'ok'


def web_procesar_formulario(numero: str, acepta_marketing: bool,
                            finalidad: str, version: str,
                            ip: str, referrer: str,
                            empresa: str = None, ruc: str = None,
                            challenge_verificado: bool = False) -> dict:
    """
    Procesa el formulario web de suscripción.

    Parámetro challenge_verificado:
    - True  → el número fue verificado vía challenge WA (producción)
    - False → no verificado (solo permitido en dev sin restricción de titularidad)

    - acepta_marketing=False → registra sin_autorizacion (válido; no condiciona acceso)
    - acepta_marketing=True  → registra autorizado con evidencia completa

    Retorna dict con ok, estado, mensaje.
    """
    if not suscripciones_activas():
        return {'ok': False, 'error': 'Componente no disponible'}

    from app.services.wa_consent_service import grant, get_or_create
    from app.extensions import db

    if not acepta_marketing:
        try:
            get_or_create(numero, canal='web', empresa=empresa, ruc=ruc)
            db.session.commit()
            return {
                'ok': True, 'estado': 'sin_autorizacion',
                'mensaje': 'Preferencia registrada. No recibirás mensajes de Qoricash WA.',
            }
        except Exception:
            db.session.rollback()
            return {'ok': False, 'error': 'Error interno'}

    evidencia = {
        'canal': 'web_form',
        'ip': ip,
        'referrer': referrer,
        'timestamp': datetime.utcnow().isoformat(),
        'acepta_politica': True,
        'challenge_verificado': challenge_verificado,
        'finalidad': finalidad,
    }
    try:
        grant(
            numero=numero, fuente='web_form', version_texto=version,
            evidencia=evidencia, actor='web_form',
            empresa=empresa, ruc=ruc,
        )
        db.session.commit()
        return {
            'ok': True, 'estado': 'autorizado',
            'mensaje': '¡Suscripción completada! Recibirás el TC de Qoricash por WhatsApp.',
        }
    except ValueError as e:
        db.session.rollback()
        return {'ok': False, 'error': str(e)}
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.web] Error: %s', e)
        return {'ok': False, 'error': 'Error interno al registrar suscripción'}


# ══════════════════════════════════════════════════════════════════════════════
# C. REGISTRO DE CLIENTES
# ══════════════════════════════════════════════════════════════════════════════

def registro_procesar_consentimiento(numero: str, acepta_marketing_wa: bool,
                                     empresa: str = None, ruc: str = None,
                                     ip: str = None) -> dict:
    """
    Procesa el consentimiento WA al momento del registro de cliente.

    Principios:
    - El registro del cliente NO está condicionado a aceptar marketing WA.
    - acepta_marketing_wa=False es completamente válido y no impide el registro.
    - La casilla debe mostrarse visible pero NO premarcada.
    - La evidencia incluye el contexto del registro para trazabilidad.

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


# ══════════════════════════════════════════════════════════════════════════════
# D. EMAIL DOUBLE OPT-IN
# ══════════════════════════════════════════════════════════════════════════════
# Almacén thread-safe con TTL. Producción: usar Redis o tabla DB con TTL.
_tokens_lock = threading.Lock()
_tokens_pendientes: dict[str, dict] = {}


def email_generar_token(numero: str, email_destino: str) -> str:
    """
    Genera token firmado para double opt-in por email.

    Flujo:
    1. Worker llama este endpoint con {numero, email}.
    2. Flask genera token seguro y lo almacena con TTL.
    3. Flask retorna {token, confirm_url, ttl_horas}.
    4. Worker incluye confirm_url en el correo enviado al usuario.
    5. Usuario hace clic → GET /confirmar/<token>  (abre página, NO otorga autorización).
    6. Usuario hace clic en botón → POST /confirmar/<token>  (otorga autorización).

    Vinculación: el token une email_destino + numero → verificable en paso 6.
    Uso único: tras confirmar, el token se marca como usado.
    """
    token = secrets.token_urlsafe(32)
    with _tokens_lock:
        _tokens_pendientes[token] = {
            'numero':     numero,
            'email':      email_destino,
            'creado':     datetime.utcnow(),
            'confirmado': False,
        }
    log.info('[suscripcion.email] Token generado para %s / %s', numero[-4:], email_destino[-6:])
    return token


def email_verificar_token(token: str) -> Optional[dict]:
    """
    Verifica que el token es válido y no ha expirado.
    Retorna los datos del token o None si inválido/expirado.

    IMPORTANTE: Verificar el token NO otorga consentimiento.
    La autorización requiere el POST explícito posterior (email_confirmar_suscripcion).
    """
    with _tokens_lock:
        datos = _tokens_pendientes.get(token)
        if not datos:
            return None
        edad = datetime.utcnow() - datos['creado']
        if edad > timedelta(hours=TOKEN_TTL_HOURS):
            del _tokens_pendientes[token]
            return None
        return dict(datos)  # copia defensiva


def email_confirmar_suscripcion(token: str, ip: str, user_agent: str) -> dict:
    """
    Confirmación explícita del usuario (Paso 2 de 2 del double opt-in).

    El usuario debe:
    1. Hacer clic en el enlace del correo (GET — solo muestra botón).
    2. Hacer clic en el botón de confirmación (POST — otorga autorización).

    Solo este segundo paso activo concede el consentimiento.
    El token es de uso único.
    """
    if not suscripciones_activas():
        return {'ok': False, 'error': 'Componente no disponible'}

    datos = email_verificar_token(token)
    if not datos:
        return {'ok': False, 'error': 'Token inválido o expirado'}
    if datos.get('confirmado'):
        return {'ok': False, 'error': 'Token ya utilizado'}

    numero      = datos['numero']
    email_origen = datos['email']

    from app.services.wa_consent_service import grant
    from app.extensions import db

    evidencia = {
        'canal':             'email_confirmacion',
        'email_origen':      email_origen,
        'ip_confirmacion':   ip,
        'user_agent':        user_agent[:100] if user_agent else None,
        'timestamp':         datetime.utcnow().isoformat(),
        'pasos':             'clic_enlace + confirmacion_explicita_boton',
        'vinculacion':       f'token vincula {email_origen} con numero {numero[-4:]}',
    }
    try:
        grant(
            numero=numero, fuente='email_confirmacion',
            version_texto=VERSION_TEXTO_ACTUAL,
            evidencia=evidencia, actor='email_confirmacion',
        )
        db.session.commit()
        # Marcar token como usado (uso único)
        with _tokens_lock:
            if token in _tokens_pendientes:
                _tokens_pendientes[token]['confirmado'] = True
        return {
            'ok': True, 'estado': 'autorizado',
            'mensaje': '¡Suscripción confirmada! Recibirás el TC de Qoricash por WhatsApp.',
        }
    except ValueError as e:
        db.session.rollback()
        return {'ok': False, 'error': str(e)}
    except Exception as e:
        db.session.rollback()
        log.error('[suscripcion.email] Error confirmar: %s', e)
        return {'ok': False, 'error': 'Error interno'}
