# Meta WhatsApp Template — `qoricash_verificacion_otp` (OBJ 9)

## Configuración exacta del template de autenticación

### Categoría y tipo
| Campo | Valor |
|-------|-------|
| Categoría | **AUTHENTICATION** |
| Tipo | One-time password (OTP) |
| Idioma | `es` (Español) |
| Nombre | `qoricash_verificacion_otp` |
| Formato | Texto (sin imagen, sin video) |

---

### Componente Body

```
{{1}} es tu código de verificación de QoriCash. No lo compartas con nadie.
```

- Variable `{{1}}`: el código OTP de 6 dígitos generado por Flask.
- El texto NO incluye la empresa en el cuerpo — Meta añade el nombre del Business Profile automáticamente.

**Configuración de expiración (opcional pero recomendado):**
- Habilitar: "Add security disclaimer" = ON
- Texto que aparece: *"Para tu seguridad, no compartas este código."*
- Tiempo de expiración: **5 minutos** (300 segundos) — alineado con `OTP_TTL_MIN=5` en Flask.

---

### Componente Button

| Campo | Valor |
|-------|-------|
| Tipo | `OTP` / `COPY_CODE` |
| Texto del botón | `Copiar código` |

Esto genera un botón nativo de WhatsApp que permite al usuario copiar el OTP con un toque.

---

### Payload completo para API de Meta (crear template)

```json
{
  "name": "qoricash_verificacion_otp",
  "language": "es",
  "category": "AUTHENTICATION",
  "components": [
    {
      "type": "BODY",
      "add_security_recommendation": true
    },
    {
      "type": "FOOTER",
      "code_expiration_minutes": 5
    },
    {
      "type": "BUTTONS",
      "buttons": [
        {
          "type": "OTP",
          "otp_type": "COPY_CODE",
          "text": "Copiar código"
        }
      ]
    }
  ]
}
```

---

### Ejemplo de llamada de envío (via API Graph)

```json
POST https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages

{
  "messaging_product": "whatsapp",
  "to": "51910000001",
  "type": "template",
  "template": {
    "name": "qoricash_verificacion_otp",
    "language": {
      "code": "es"
    },
    "components": [
      {
        "type": "body",
        "parameters": [
          {
            "type": "text",
            "text": "482917"
          }
        ]
      },
      {
        "type": "button",
        "sub_type": "url",
        "index": "0",
        "parameters": [
          {
            "type": "text",
            "text": "482917"
          }
        ]
      }
    ]
  }
}
```

---

## Variables de entorno requeridas en Render

| Variable | Descripción | Ejemplo |
|----------|-------------|---------|
| `WA_OTP_ENABLED` | Activa el envío real de OTP | `true` |
| `WA_OTP_PHONE_ID` | Phone Number ID del Business (Meta Developer) | `123456789012345` |
| `WA_OTP_ACCESS_TOKEN` | Token de acceso permanente del sistema | `EAAxxxxxxxx...` |
| `WA_OTP_TEMPLATE` | Nombre exacto del template aprobado | `qoricash_verificacion_otp` |
| `WA_APP_SECRET` | App Secret para validación del webhook | `abc123...` |
| `WA_WEBHOOK_VERIFY_TOKEN` | Token de verificación del webhook (libre) | `qori_webhook_2026` |

**Nota:** `WA_OTP_ACCESS_TOKEN` debe ser un System User Token permanente, NO el token de usuario de 60 días.

---

## Configuración del Webhook (recepción de mensajes de respuesta)

### URL del webhook en Meta Developer Console:
```
https://app.qoricash.pe/wa-prospectos/webhook
```

### Eventos a suscribir:
- `messages` — recibe mensajes entrantes
- `message_deliveries` — confirmaciones de entrega

### Verificación inicial:
Meta enviará un GET con `hub.mode=subscribe`, `hub.challenge` y `hub.verify_token`.
Flask responde con `hub.challenge` si `hub.verify_token` coincide con `WA_WEBHOOK_VERIFY_TOKEN`.

---

## Proceso de aprobación Meta

1. Crear el template en Meta Business Suite → WhatsApp Manager → Message Templates.
2. Categoría: **Authentication** (selecciona "One-time password").
3. Idioma: Español (es).
4. Enviar para revisión.
5. Tiempo de aprobación: 24–48 horas (templates de autenticación se aprueban más rápido).
6. Estado esperado: **APPROVED** antes de activar `WA_OTP_ENABLED=true` en Render.

---

## Verificación post-aprobación

```bash
# Verificar estado del template via API
curl -X GET \
  "https://graph.facebook.com/v21.0/{WABA_ID}/message_templates?name=qoricash_verificacion_otp" \
  -H "Authorization: Bearer {ACCESS_TOKEN}"
```

Respuesta esperada:
```json
{
  "data": [{
    "name": "qoricash_verificacion_otp",
    "status": "APPROVED",
    "category": "AUTHENTICATION",
    "language": "es"
  }]
}
```

---

## Integración en Flask (ya implementada)

**Archivo:** `app/services/wa_otp_service.py`

El servicio detecta automáticamente si `WA_OTP_ENABLED=true` y el template está configurado.
Si no está configurado, retorna `estado_otp='proveedor_no_configurado'` y el formulario muestra un mensaje
claro en lugar de simular una verificación falsa (OBJ 3 — hardening).

---

*Generado: 2026-12-26 — QoriCash Fase 3B OBJ 9*
