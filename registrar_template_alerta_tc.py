"""
Registra el template 'qoricash_alerta_tc' en Meta via Graph API.

Uso (una sola vez, desde la raíz del proyecto):
    WA_ACCESS_TOKEN=<token> WABA_ID=<waba_id> python3 registrar_template_alerta_tc.py

Variables de entorno necesarias:
    WA_ACCESS_TOKEN  — token de acceso permanente del WABA (System User con permisos de templates)
    WABA_ID          — WhatsApp Business Account ID (distinto del Phone Number ID)
                       Se encuentra en Meta Business Manager > Cuentas de WhatsApp > ID de cuenta

Tras ejecutar este script, el template queda en estado PENDING hasta que Meta lo apruebe
(normalmente en minutos para plantillas UTILITY en español). Puedes verificar el estado en:
    Meta Business Manager > Herramientas de WhatsApp > Plantillas de mensajes

Estructura del template:
    Header (TEXT):  "¡Tu alerta de tipo de cambio se activó! 🎯"
    Body (4 vars):  nombre, tipo, tc_objetivo, tc_actual
    Footer:         "QoriCash — Cambia con confianza"
    Botón URL:      "Cambiar ahora" → https://www.qoricash.pe

Llamada desde Python (wa_bot.py):
    wa_notify_alerta_tc(nombre="Juan", telefono="51999999999",
                        tipo="Compra", tc_objetivo="3.70", tc_actual="3.68")
"""
import os, sys, json
import requests

WA_ACCESS_TOKEN = os.environ.get('WA_ACCESS_TOKEN', '')
WABA_ID         = os.environ.get('WABA_ID', '')

if not WA_ACCESS_TOKEN or not WABA_ID:
    print('ERROR: define WA_ACCESS_TOKEN y WABA_ID como variables de entorno.')
    sys.exit(1)

TEMPLATE = {
    'name':     'qoricash_alerta_tc',
    'category': 'UTILITY',
    'language': 'es_PE',
    'components': [
        {
            'type':   'HEADER',
            'format': 'TEXT',
            'text':   '¡Tu alerta de tipo de cambio se activó! 🎯',
        },
        {
            'type': 'BODY',
            'text': (
                'Hola {{1}} 👋\n\n'
                'El tipo de cambio que configuraste acaba de alcanzarse.\n\n'
                '📊 *Tipo:* {{2}}\n'
                '🎯 *Tu objetivo:* S/ {{3}}\n'
                '💱 *TC actual:* S/ {{4}}\n\n'
                'Tienes una oportunidad ahora mismo. Entra a QoriCash y completa '
                'tu cambio antes de que el mercado se mueva.'
            ),
        },
        {
            'type': 'FOOTER',
            'text': 'QoriCash — Cambia con confianza',
        },
        {
            'type': 'BUTTONS',
            'buttons': [
                {
                    'type': 'URL',
                    'text': 'Cambiar ahora',
                    'url':  'https://www.qoricash.pe',
                },
            ],
        },
    ],
}

url = f'https://graph.facebook.com/v19.0/{WABA_ID}/message_templates'
headers = {
    'Authorization': f'Bearer {WA_ACCESS_TOKEN}',
    'Content-Type':  'application/json',
}

print(f'Registrando template en WABA {WABA_ID}...')
resp = requests.post(url, json=TEMPLATE, headers=headers, timeout=15)

print(f'HTTP {resp.status_code}')
print(json.dumps(resp.json(), indent=2, ensure_ascii=False))

if resp.status_code == 200:
    tid = resp.json().get('id', '—')
    print(f'\n✅ Template creado con ID={tid}. Estado inicial: PENDING.')
    print('Meta lo aprueba automáticamente en minutos para templates UTILITY.')
else:
    print('\n❌ Error al registrar. Revisa los permisos del token (whatsapp_business_messaging).')
