"""
meta_wa_config.py — Configuración centralizada de Meta WhatsApp Business API.

Único punto de verdad para la versión de Graph API, URLs base y clasificación
de errores. Importar desde aquí en lugar de hardcodear valores en cada módulo.

Uso:
    from app.services.meta_wa_config import META_VERSION, META_MESSAGES_URL, classify_error
"""
import os
import logging

log = logging.getLogger(__name__)

# ── Versión de Meta Graph API ─────────────────────────────────────────────────
# Configurable via META_GRAPH_API_VERSION en Render env vars.
# v21.0: confirmada funcional en producción dic-2026 (scheduler envía mensajes).
# Verificar periódicamente en: https://developers.facebook.com/docs/graph-api/changelog
# Meta retira versiones ~2 años después de su lanzamiento.
# Al actualizar: probar con mensaje de prueba manual antes de deploy.
META_VERSION = os.environ.get('META_GRAPH_API_VERSION', 'v21.0').strip().lstrip('v')
if not META_VERSION.startswith('v'):
    META_VERSION = 'v' + META_VERSION

META_BASE_URL    = f'https://graph.facebook.com/{META_VERSION}'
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


# ── Clasificación de errores Meta ─────────────────────────────────────────────
# Fuente: https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes
# Categorías:
#   PERMANENT     → no reintentar, marcar número/mensaje como definitivo
#   TRANSIENT     → reintento permitido (error temporal de red/sistema)
#   RATE_LIMIT    → respetar ventana de espera antes de reintentar
#   AUTH_ERROR    → problema de credenciales, NO reintentar hasta resolver config
#   TEMPLATE_ERR  → problema de plantilla/parámetros, no reintentar igual
#   UNKNOWN       → causa desconocida, conservar incierto

_PERMANENT_CODES = frozenset({
    131026,  # Recipient phone number not part of WA (número sin WhatsApp)
    131030,  # Re-engagement window: número sin WA activo
    131031,  # Recipient opted out
    131045,  # Phone number changed
    131047,  # Message expired (recipient unavailable too long)
    131048,  # Re-engagement message (user reported/blocked business)
    131049,  # Template paused (quality issue — bloqueo del template)
    131053,  # Daily marketing template message limit reached (por número)
    131056,  # WhatsApp Business Account is not enabled for the business phone number
    132000,  # Template not found or not approved
    132001,  # Template language or locale mismatch
    132005,  # Template header format mismatch
    132007,  # Template format character policy violated
    132012,  # Template parameter format mismatch
    132015,  # Template parameter count mismatch
    133000,  # Incomplete deregistration
    133004,  # Server temporarily unavailable — bloqueo temporal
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
    131057,  # Generic delivery error — transitorio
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
})


def classify_error(code: int):
    """
    Clasifica un código de error Meta.

    Retorna:
        (category: str, retry_eligible: bool|None)
        retry_eligible:
            True  → reintentable (fallo transitorio)
            False → no reintentar (fallo permanente)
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


# Códigos que indican definitivamente que el número NO tiene WhatsApp activo.
# Para estos: wa_validado → 'sin_wa', NO reintentar.
CODES_SIN_WA = frozenset({131026, 131030, 131031, 131045})

# Códigos que indican bloqueo de marketing (opt-out a nivel Meta).
# Para estos: marcar opt_out_wa=True en WaProspectoBase, NO reintentar.
CODES_OPT_OUT_META = frozenset({131048, 131053})

# Códigos de rate-limit que requieren espera antes de reintentar.
CODES_RATE_LIMIT = frozenset({4, 17, 80007, 130429, 131043, 131044})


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
