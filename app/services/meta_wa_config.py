"""
meta_wa_config.py — Configuración centralizada de Meta WhatsApp Business API.

Único punto de verdad para la versión de Graph API, URLs base, normalización
de teléfonos y clasificación de errores.

Importar desde aquí en lugar de hardcodear valores en cada módulo.

Fuente oficial de códigos de error:
  https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes
  Versión consultada: diciembre 2026.

Categorías de error:
  PERMANENT    → no reintentar; el fallo es definitivo para este destinatario/mensaje
  TRANSIENT    → reintento permitido; fallo temporal de red, sistema o límite
  RATE_LIMIT   → subconjunto de TRANSIENT que requiere esperar antes de reintentar
  AUTH_ERROR   → credenciales inválidas; NO reintentar hasta resolver la configuración
  TEMPLATE_ERR → plantilla o parámetros inválidos; corregir antes de reintentar
  UNKNOWN      → causa desconocida; conservar estado incierto

Política sobre opt-out de marketing:
  Solo el código 131050 indica baja voluntaria explícita de mensajes de marketing
  solicitada por el destinatario. Otros errores (131048, 131026, etc.) NO implican
  consentimiento revocado y NO deben usarse para marcar opt_out_wa.

Política sobre números sin WhatsApp (wa_validado='sin_wa'):
  Ningún código de error proporciona evidencia concluyente de que un número
  no tenga WhatsApp activo. Los errores de entrega (131026, 131030) pueden
  tener causas temporales o de configuración. CODES_SIN_WA permanece vacío
  hasta que Meta documente un código específico y definitivo para este caso.
  La clasificación 'sin_wa' debe basarse en validación directa, no en errores.
"""
import os
import re
import logging

log = logging.getLogger(__name__)

# ── Versión de Meta Graph API ─────────────────────────────────────────────────
# Configurable via META_GRAPH_API_VERSION en Render env vars.
# v21.0: confirmada funcional en producción dic-2026 (scheduler envía mensajes).
# Verificar periódicamente en:
#   https://developers.facebook.com/docs/graph-api/changelog
# Meta retira versiones ~2 años después de su lanzamiento.
# Al actualizar: probar con mensaje de prueba manual antes de deploy.
META_VERSION = os.environ.get('META_GRAPH_API_VERSION', 'v21.0').strip().lstrip('v')
if not META_VERSION.startswith('v'):
    META_VERSION = 'v' + META_VERSION

META_BASE_URL              = f'https://graph.facebook.com/{META_VERSION}'
META_MESSAGES_URL_TEMPLATE = META_BASE_URL + '/{phone_id}/messages'


def get_messages_url(phone_id: str) -> str:
    """Retorna la URL completa para enviar mensajes al phone_id dado."""
    return f'{META_BASE_URL}/{phone_id}/messages'


def get_phone_id() -> str:
    """
    Retorna WA_PHONE_NUMBER_ID desde env vars.
    Falla ruidosamente si no está configurado — mejor que enviar al número equivocado.
    """
    pid = os.environ.get('WA_PHONE_NUMBER_ID', '').strip()
    if not pid:
        log.error(
            '[meta_wa_config] WA_PHONE_NUMBER_ID no configurado. '
            'Configura esta variable en Render Dashboard antes de enviar mensajes.'
        )
    return pid


def normalize_phone_9d(raw: str) -> str:
    """
    Normaliza un número de teléfono al formato de 9 dígitos usado en WaProspectoBase.

    Acepta:  +51XXXXXXXXX  /  51XXXXXXXXX  /  XXXXXXXXX  /  con espacios o guiones
    Retorna: 9 dígitos sin prefijos, o '' si no es un número válido.

    Uso correcto del prefijo: verifica si el string COMIENZA con '51' (11 dígitos).
    No usa str.lstrip('51') que quitaría caracteres individuales '5' y '1'.
    """
    if not raw:
        return ''
    d = re.sub(r'\D', '', str(raw))
    # Prefijo peruano +51 (12 dígitos incluyendo el '+' ya eliminado → 11)
    if len(d) == 11 and d.startswith('51'):
        d = d[2:]
    # Formato con cero inicial (inusual pero defensivo)
    if len(d) == 10 and d.startswith('0'):
        d = d[1:]
    return d if len(d) == 9 else ''


# ── Clasificación de errores Meta ─────────────────────────────────────────────
# Fuente: https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes
# Revisión: diciembre 2026
#
# Notas sobre códigos específicos:
#
#  131026  Message Undeliverable — no siempre implica ausencia de WhatsApp;
#           puede deberse a congestión, restricciones temporales u otros factores.
#           PERMANENT (no reintentar el mismo mensaje) pero NO clasifica sin_wa.
#
#  131030  Re-engagement window exceeded — conversación fuera de ventana de 24h.
#           Aplica a mensajes libres; para plantillas el comportamiento varía.
#           PERMANENT (usar plantilla de re-engagement).
#
#  131031  Recipient blocked / Business account restriction — puede indicar que
#           el destinatario bloqueó al negocio o restricción sobre la cuenta.
#           PERMANENT.
#
#  131042  Business Account locked temporarily — bloqueo temporal de cuenta.
#           TRANSIENT (se resuelve solo; ya está en _TRANSIENT_CODES).
#
#  131045  Phone number has changed — número portado o dado de baja.
#           PERMANENT.
#
#  131047  Message expired — ventana de entrega superada.
#           PERMANENT.
#
#  131048  Spam rate limit reached — demasiados mensajes en poco tiempo.
#           NO es opt-out voluntario. TRANSIENT: esperar y reintentar.
#
#  131049  Template paused due to quality issues — calidad bajo umbral.
#           TEMPLATE_ERR + PERMANENT para ese template.
#
#  131050  User opted out of marketing messages — baja VOLUNTARIA explícita
#           solicitada por el destinatario. ÚNICO código que autoriza marcar
#           opt_out_wa=True. PERMANENT.
#
#  131053  Media upload error / file too large — error multimedia.
#           NO es opt-out. PERMANENT (corregir el archivo/parámetros).
#
#  131056  Business Account not enabled for phone number — PERMANENT.
#
#  131057  Generic delivery error — fallo temporal sin causa específica.
#           TRANSIENT.
#
#  133004  Server temporarily unavailable — TRANSIENT (movido desde PERMANENT).

_PERMANENT_CODES = frozenset({
    131026,  # Message Undeliverable (no siempre == sin WhatsApp; ver política arriba)
    131030,  # Re-engagement window exceeded
    131031,  # Recipient blocked / business account restriction
    131045,  # Phone number has changed
    131047,  # Message expired (delivery window exceeded)
    131049,  # Template paused (quality issue)
    131050,  # User opted out of marketing messages (baja voluntaria explícita)
    131053,  # Media upload error / file too large (error multimedia, NO opt-out)
    131056,  # WhatsApp Business Account not enabled for phone number
    132000,  # Template not found or not approved
    132001,  # Template language or locale mismatch
    132005,  # Template header format mismatch
    132007,  # Template format character policy violated
    132012,  # Template parameter format mismatch
    132015,  # Template parameter count mismatch
    133000,  # Incomplete deregistration
    133005,  # Two-step verification PIN mismatch
    133006,  # Phone number re-verification required
    133008,  # Account locked
    133010,  # Phone number is not registered on WhatsApp
})

_TRANSIENT_CODES = frozenset({
    # Errores de sistema/red — reintentables
    1,       # API Unknown — error temporal desconocido de Meta
    2,       # API Service — error de servicio temporal
    4,       # API Too Many Calls — rate limit global
    17,      # API User Too Many Calls — rate limit por usuario
    80007,   # Rate limit hit
    130429,  # Rate limit on sending messages — reintentar en ventana indicada
    130472,  # User's number is part of an experiment — transitorio
    131042,  # Business Account locked temporarily — transitorio
    131043,  # Business Account rate limit exceeded
    131044,  # Phone number temporarily blocked — transitorio
    131048,  # Spam rate limit reached — NO es opt-out; esperar y reintentar
    131057,  # Generic delivery error — transitorio
    133004,  # Server temporarily unavailable — transitorio
    500,     # Internal server error Meta
    503,     # Service unavailable
})

_AUTH_CODES = frozenset({
    100,     # Invalid parameter (incluye token inválido)
    190,     # Invalid OAuth 2.0 Access Token
    200,     # Permission error (scope)
    10,      # Application does not have permission
})

_TEMPLATE_CODES = frozenset({
    132000, 132001, 132005, 132007, 132012, 132015,
    131049,  # Template paused (quality) — template issue
})


def classify_error(code: int):
    """
    Clasifica un código de error Meta.

    Retorna:
        (category: str, retry_eligible: bool|None)
        retry_eligible:
            True  → reintentable (fallo transitorio)
            False → no reintentar (fallo permanente o de configuración)
            None  → desconocido / incierto
    """
    if code in _PERMANENT_CODES:
        return ('PERMANENT', False)
    if code in _TRANSIENT_CODES:
        return ('TRANSIENT', True)
    if code in _AUTH_CODES:
        return ('AUTH_ERROR', False)
    if code in _TEMPLATE_CODES:
        return ('TEMPLATE_ERR', False)
    return ('UNKNOWN', None)


# ── Conjuntos de acción especial ───────────────────────────────────────────────

# CODES_SIN_WA — códigos que confirman DEFINITIVAMENTE que el número no tiene
# WhatsApp activo. VACÍO por política: ningún código de error actual de Meta
# proporciona evidencia concluyente de ausencia de WhatsApp. Los errores de
# entrega (131026, 131030) pueden tener causas temporales.
# La clasificación 'sin_wa' debe basarse en validación directa, no en errores.
# Si Meta documenta un código específico en el futuro, agregarlo aquí.
CODES_SIN_WA = frozenset()

# CODES_OPT_OUT_META — códigos que indican baja VOLUNTARIA EXPLÍCITA de mensajes
# de marketing solicitada por el destinatario.
# Solo 131050: "User opted out of marketing messages."
# Para estos: marcar opt_out_wa=True en WaProspectoBase, NO reintentar marketing.
# 131048 (spam rate limit) y 131053 (media error) se removieron — NO son opt-out.
CODES_OPT_OUT_META = frozenset({131050})

# Códigos de rate-limit que requieren espera antes de reintentar.
CODES_RATE_LIMIT = frozenset({4, 17, 80007, 130429, 131043, 131044, 131048})


def build_error_msg(code: int, title: str, message: str = '') -> str:
    """
    Construye un string de error sanitizado para almacenar en error_msg.
    No incluye información personal. Trunca a 300 caracteres.
    """
    category, _ = classify_error(code)
    parts = [f'cod:{code}', f'cat:{category}']
    if title:
        parts.append(title[:100])
    if message and message != title:
        parts.append(message[:100])
    return ' | '.join(parts)[:300]
