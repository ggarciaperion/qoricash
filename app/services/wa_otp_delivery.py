"""
wa_otp_delivery.py — Adaptador de entrega OTP para verificación de número WA.

Arquitectura:
  OtpDeliveryAdapter (interfaz)
    NullAdapter     — deshabilitado; retorna estado=proveedor_no_configurado
    MetaWaAdapter   — entrega via Meta Cloud API (authentication template)
                      DESHABILITADO en producción hasta configurar plantilla

Selector:
  get_adapter() retorna el adaptador activo según env vars.
  Por defecto: NullAdapter.

Para habilitar Meta:
  WA_OTP_ENABLED=true
  WA_OTP_PHONE_ID=<phone_number_id_de_meta>
  WA_OTP_ACCESS_TOKEN=<token_de_meta>
  WA_OTP_TEMPLATE=<nombre_plantilla_autenticacion> (default: qoricash_verificacion_otp)

Requisitos de plantilla Meta (autenticación):
  - Categoría: AUTHENTICATION (NO MARKETING ni UTILITY)
  - Idioma: es (español)
  - Variable: {{1}} = código OTP de 6 dígitos
  - Texto ejemplo: "Tu código de verificación Qoricash es {{1}}. Válido por 5 minutos."
  - Pie: "No compartas este código con nadie."
  - Este tipo de plantilla NO requiere opt-in previo (es account verification)
  - Registrar en Meta Business Suite → Cuenta de WhatsApp → Administrador de plantillas
  - La plantilla necesita aprobación de Meta (1-2 días hábiles)
  - Parámetro del payload:
      {"type":"body","parameters":[{"type":"text","text":"<OTP>"}]}

IMPORTANTE: NO usar plantillas comerciales para autenticación.
            NO enviar OTP reales hasta habilitar WA_OTP_ENABLED=true.
            NO loguear el código OTP en ningún handler.
"""
from __future__ import annotations
import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class OtpDeliveryResult:
    ok: bool
    estado: str          # 'enviado' | 'proveedor_no_configurado' | 'error'
    mensaje: str = ''    # descripción pública (no técnica)
    detalle: str = ''    # solo para logs internos, nunca exponer al usuario


class OtpDeliveryAdapter(ABC):
    """Interfaz de entrega OTP."""

    @abstractmethod
    def enviar(self, numero_e164: str, codigo: str) -> OtpDeliveryResult:
        """
        Envía el OTP al número.
        numero_e164: formato +51XXXXXXXXX
        codigo: 6 dígitos — NUNCA loguear este valor
        """


class NullAdapter(OtpDeliveryAdapter):
    """
    Adaptador nulo — proveedor no configurado.
    Nunca simula verificación exitosa.
    """

    def enviar(self, numero_e164: str, codigo: str) -> OtpDeliveryResult:
        log.info('[otp] NullAdapter: proveedor no configurado — numero=%s',
                 numero_e164[-4:] if numero_e164 else '???')
        return OtpDeliveryResult(
            ok=False,
            estado='proveedor_no_configurado',
            mensaje=(
                'El servicio de verificación por WhatsApp no está disponible en este momento. '
                'Contáctanos en hola@qoricash.pe para registrarte manualmente.'
            ),
        )


class MetaWaAdapter(OtpDeliveryAdapter):
    """
    Entrega OTP via Meta Cloud API — authentication template.
    Deshabilitado en producción hasta configurar WA_OTP_ENABLED=true.
    """

    def __init__(self, phone_id: str, access_token: str, template_name: str,
                 graph_version: str = 'v21.0'):
        self._phone_id     = phone_id
        self._token        = access_token
        self._template     = template_name
        self._graph_ver    = graph_version
        self._url          = (f'https://graph.facebook.com/{graph_version}'
                              f'/{phone_id}/messages')

    def enviar(self, numero_e164: str, codigo: str) -> OtpDeliveryResult:
        # NOTA: codigo se pasa a Meta directamente, nunca se escribe en logs
        try:
            import requests as _req
        except ImportError:
            return OtpDeliveryResult(ok=False, estado='error',
                                     mensaje='Dependencia requests no disponible')
        payload = {
            'messaging_product': 'whatsapp',
            'to': numero_e164.lstrip('+'),
            'type': 'template',
            'template': {
                'name': self._template,
                'language': {'code': 'es'},
                'components': [
                    {
                        'type': 'body',
                        'parameters': [{'type': 'text', 'text': codigo}],
                    },
                    # Botón COPY_CODE de autenticación — índice 0, url con {{1}} = código
                    {
                        'type': 'button',
                        'sub_type': 'url',
                        'index': '0',
                        'parameters': [{'type': 'text', 'text': codigo}],
                    },
                ],
            },
        }
        headers = {
            'Authorization': f'Bearer {self._token}',
            'Content-Type': 'application/json',
        }
        try:
            resp = _req.post(self._url, json=payload, headers=headers, timeout=10)
            if resp.status_code == 200 and resp.json().get('messages'):
                log.info('[otp] MetaWaAdapter: OTP enviado a ...%s',
                         numero_e164[-4:] if numero_e164 else '???')
                return OtpDeliveryResult(ok=True, estado='enviado',
                                         mensaje='Código enviado a tu WhatsApp.')
            meta_err = resp.json().get('error', {})
            log.warning('[otp] MetaWaAdapter: fallo http=%d code=%s',
                        resp.status_code, meta_err.get('code'))
            return OtpDeliveryResult(ok=False, estado='error',
                                     mensaje='No se pudo enviar el código. Intenta de nuevo.')
        except Exception as exc:
            log.error('[otp] MetaWaAdapter: excepción tipo=%s', type(exc).__name__)
            return OtpDeliveryResult(ok=False, estado='error',
                                     mensaje='Error de conexión. Intenta de nuevo.')


class TestAdapter(OtpDeliveryAdapter):
    """
    Adaptador de prueba — SOLO para tests aislados (WA_OTP_TEST_MODE=true).
    Simula entrega exitosa sin enviar nada real.
    NUNCA activar en producción.
    """

    def enviar(self, numero_e164: str, codigo: str) -> OtpDeliveryResult:
        # Simulación para tests — el código fue generado pero no se entrega realmente
        log.debug('[otp] TestAdapter: simulando entrega a ...%s',
                  numero_e164[-4:] if numero_e164 else '???')
        return OtpDeliveryResult(ok=True, estado='enviado',
                                 mensaje='[TEST] Código simulado — verificar en DB.')


def get_adapter() -> OtpDeliveryAdapter:
    """
    Retorna el adaptador activo.
    Por defecto NullAdapter (proveedor no configurado).
    Para habilitar: WA_OTP_ENABLED=true + WA_OTP_PHONE_ID + WA_OTP_ACCESS_TOKEN
    Para tests:     WA_OTP_TEST_MODE=true (nunca en producción)
    """
    # Modo test aislado — NUNCA activar en producción
    if os.environ.get('WA_OTP_TEST_MODE', 'false').lower() == 'true':
        if os.environ.get('FLASK_ENV', 'production') == 'production' and \
           not os.environ.get('TESTING'):
            log.error('[otp] WA_OTP_TEST_MODE=true en producción — IGNORADO')
        else:
            return TestAdapter()

    if os.environ.get('WA_OTP_ENABLED', 'false').lower() != 'true':
        return NullAdapter()

    # WA_OTP_PHONE_ID/ACCESS_TOKEN específicos; si no, usar las vars globales del servicio
    phone_id = (os.environ.get('WA_OTP_PHONE_ID', '').strip()
                or os.environ.get('WA_PHONE_NUMBER_ID', '').strip())
    token    = (os.environ.get('WA_OTP_ACCESS_TOKEN', '').strip()
                or os.environ.get('WA_ACCESS_TOKEN', '').strip())
    template = os.environ.get('WA_OTP_TEMPLATE', 'qoricash_verificacion_otp').strip()
    gv       = os.environ.get('META_GRAPH_API_VERSION', 'v21.0').strip()

    if not phone_id or not token:
        log.warning('[otp] WA_OTP_ENABLED=true pero phone_id/token faltantes — usando NullAdapter')
        return NullAdapter()

    return MetaWaAdapter(phone_id=phone_id, access_token=token,
                         template_name=template, graph_version=gv)
