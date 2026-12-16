# CONTRATO API — Centro de Campañas Email
## Fase 14C · QoriCash

Documento para **Terminal 2** (backend `app/campanas_email/`).
El frontend consume exactamente estos endpoints con esta forma de respuesta.

---

## Reglas generales

Todos los endpoints devuelven JSON con dos campos de sobre:

```json
{
  "updated_at": "<ISO 8601 con timezone>",
  "partial":    false,
  ...campos específicos del endpoint...
}
```

| Campo | Tipo | Descripción |
|---|---|---|
| `updated_at` | `string` ISO 8601 | Timestamp de última actualización de los datos. Si > 10 min de antigüedad, el JS muestra banner "datos desactualizados". |
| `partial` | `bool` | `true` si algunos subcampos no están disponibles aún (ej: response_log pendiente). |

**Autenticación:** `flask_login.login_required` + `csrf_protect`.
**Headers esperados por el cliente JS:** `X-Requested-With: XMLHttpRequest`, `X-CSRFToken: <token>`.

---

## Endpoints

### GET /api/campanas/status

Estado en tiempo real de la jornada activa. Polling cada 60 s en integration/production.

```json
{
  "updated_at": "...",
  "partial": false,
  "campaign_paused": false,
  "config": {
    "lote_activo": "A",
    "mes": "Diciembre 2026",
    "jornadas_completadas": 8,
    "jornadas_totales": 21
  },
  "hoy": {
    "fecha": "14 Dic 2026",
    "bloques_completados": 2,
    "bloques_totales": 4,
    "pct_jornada": 50,
    "proximo_bloque": "Bloque 3 · 11:30–12:30",
    "bloques_horarios": ["09:30", "10:30", "11:30", "12:30"],
    "programados_hoy": 300,
    "aceptados_hoy": 139,
    "pendientes_hoy": 150,
    "rebotados_hoy": 3,
    "tc_compra": 3.73,
    "tc_venta": 3.77,
    "tc_ultima": "hace 14 min",
    "tc_vigente": true
  },
  "tipo_cambio": {
    "compra": 3.73,
    "venta": 3.77,
    "fecha": "14 Dic 2026, 11:00",
    "ultima": "hace 14 min",
    "vigente": true,
    "fuente": "QoriCash"
  },
  "bandejas": [
    {
      "email": "ggarcia@qoricash.pe",
      "cuota_enviada": 25,
      "cuota_max": 500,
      "cuota_pct": 25,
      "estado": "saludable",
      "alerta": null
    }
  ],
  "log": [
    {
      "hora": "11:38",
      "evento": "Bloque 2 completado",
      "detalle": "75 comunicaciones · 69 aceptadas (Gmail) · 1 rebote · Lote A",
      "nivel": "ok"
    }
  ]
}
```

**Notas:**
- `tc_compra` / `tc_venta`: 4 decimales (`3.7300`, `3.7700`).
- `estado` de bandeja: `"saludable"` | `"observacion"` | `"riesgo_elevado"`.
- `nivel` de log: `"ok"` | `"info"` | `"warn"` | `"error"`.

---

### GET /api/campanas/metricas

Rendimiento comercial del mes. Actualización: fin de jornada o bajo demanda.

```json
{
  "updated_at": "...",
  "partial": true,
  "emails_enviados": 2550,
  "emails_programados": 6300,
  "emails_aceptados": 2346,
  "emails_rebotados": 153,
  "empresas_unicas": 550,
  "empresas_objetivo": 600,
  "dominios_unicos": 412,
  "frecuencia_promedio": 4.6,
  "concentracion_top3_pct": 5.3,
  "emails_respondidos": 188,
  "respondidos_disponible": false,
  "interesados": 62,
  "interesados_disponible": false,
  "conversiones": 8,
  "conversiones_disponible": false
}
```

**Notas:**
- Campos con `_disponible: false` están pendientes de `response_log`. El JS los muestra con badge "pendiente backend".
- Cuando estén disponibles: pasar el valor real + `_disponible: true` (o omitir el flag).

---

### GET /api/campanas/lotes

Estado de Lotes A y B.

```json
{
  "updated_at": "...",
  "partial": false,
  "lote_a": {
    "prospectos_activos": 300,
    "emails_enviados": 1350,
    "interesados": 38,
    "conversiones": 5,
    "bajas": 12,
    "rebotes_permanentes": 44,
    "dias_ejecutados": 8,
    "dias_totales": 21,
    "proximo_envio": "15 Dic 2026",
    "estado": "saludable"
  },
  "lote_b": { "...mismo esquema que lote_a..." }
}
```

---

### GET /api/campanas/calendario

Calendario de jornadas del mes.

```json
{
  "updated_at": "...",
  "partial": false,
  "mes": "Diciembre",
  "anio": 2026,
  "start_offset": 1,
  "jornadas_completadas": 8,
  "jornadas_totales": 21,
  "dias": [
    {
      "d": 14,
      "mes": "Dic",
      "anio": 2026,
      "hoy": true,
      "weekend": false,
      "tc": 3.73,
      "bloques": [
        {
          "horario": "09:30–10:30",
          "label": "Bloque 1",
          "estado": "completo",
          "enviados": 75
        }
      ]
    }
  ]
}
```

**Notas:**
- `start_offset`: día de la semana del día 1 del mes (0=Lun, 1=Mar, ..., 6=Dom).
- `estado` de bloque: `"completo"` | `"en_curso"` | `"programado"` | `"cancelado"`.

---

### GET /api/campanas/bandejas

Estado detallado de cada bandeja de envío.

```json
{
  "updated_at": "...",
  "partial": false,
  "bandejas": [
    {
      "email": "ggarcia@qoricash.pe",
      "rol": "Principal · Lote A",
      "cuota_enviada": 460,
      "cuota_max": 500,
      "cuota_pct": 92,
      "enviados_mes": 850,
      "enviados_hoy": 50,
      "rebotes_perm": 51,
      "tasa_aceptacion_pct": 91.9,
      "estado": "observacion",
      "alerta": "Cuota al 92%",
      "ultima_actualizacion": "hace 2 min"
    }
  ]
}
```

---

### GET /api/campanas/prospectos

Lista paginada de prospectos. Parámetros: `page`, `per_page`, `estado`, `lote`, `q`.

```json
{
  "updated_at": "...",
  "partial": false,
  "items": [
    {
      "id": 1,
      "empresa": "Importaciones Norte SAC",
      "ruc": "20601928365",
      "contacto": "María García López",
      "cargo": "Gerente",
      "rubro": "Importación",
      "email": "mgarcia@impnorte.pe",
      "bandeja": "ggarcia",
      "lote": "A",
      "n_envios": 5,
      "ultimo_contacto": "14 Dic",
      "estado": "respondido",
      "respuesta": "Solicita cotización USD 25k"
    }
  ],
  "total": 8,
  "page": 1,
  "per_page": 20,
  "total_pages": 1
}
```

**Notas:**
- `estado`: `"activo"` | `"respondido"` | `"interesado"` | `"cliente"` | `"rebotado"` | `"baja"`.

---

### GET /api/campanas/prospectos/`<id>`

Detalle + historial de un prospecto.

```json
{
  "updated_at": "...",
  "...todos los campos de items...",
  "historial": [
    {
      "fecha": "14 Dic 10:12",
      "evento": "Respuesta recibida",
      "detalle": "Solicita cotización USD 25k"
    }
  ]
}
```

---

### GET /api/campanas/config

Configuración operativa de la campaña.

```json
{
  "updated_at": "...",
  "partial": false,
  "total_bloques": 4,
  "emails_por_jornada": 300,
  "jornadas_mes": 21,
  "tc_fuente": "QoriCash",
  "tc_vigencia_min": 60,
  "bloques": [
    {
      "inicio": "09:30",
      "fin": "10:30",
      "emails_por_bloque": 75,
      "bandejas": ["ggarcia@qoricash.pe", "gerencia@qoricash.pe", "info@qoricash.pe"],
      "estado": "completo"
    }
  ]
}
```

---

### GET /api/campanas/salud

Estado de servicios del sistema.

```json
{
  "updated_at": "...",
  "partial": false,
  "servicios": [
    {
      "nombre": "Google Sheets",
      "icono": "bi-table",
      "estado": "activo",
      "metrica": "612 registros",
      "ultima": "hace 8 min",
      "alerta": false,
      "pct": null
    }
  ],
  "log": [ "...mismo esquema que status.log..." ]
}
```

**Notas:**
- `estado` de servicio: `"activo"` | `"alerta"` | `"error"`.
- `pct`: porcentaje de cuota usado (sólo para bandejas). `null` para otros servicios.

---

### GET /api/campanas/alertas

Alertas activas con estructura motivo/impacto/acción.

```json
{
  "updated_at": "...",
  "partial": false,
  "alertas": [
    {
      "nivel": "warn",
      "icono": "bi-envelope-exclamation",
      "titulo": "info@qoricash.pe al 92% de cuota diaria",
      "motivo":  "La bandeja ha procesado 460 de los 500 mensajes del límite diario de Gmail.",
      "impacto": "El Bloque 4 (12:30–13:30) podría no ejecutarse completamente.",
      "accion":  "Monitorear el Bloque 3. El sistema redistribuirá si se agota la cuota.",
      "hora": "11:42"
    }
  ]
}
```

**Notas:**
- `nivel`: `"error"` | `"warn"` | `"info"`.
- Siempre incluir los 3 campos `motivo`, `impacto`, `accion` (nunca `detalle`).

---

### GET /api/campanas/entregabilidad

Métricas de entregabilidad del sistema.

```json
{
  "updated_at": "...",
  "partial": false,
  "estado_global": "observacion",
  "estado_label": "En observación",
  "estado_detalle": "Rebotes permanentes en 3.5%. info@ al 92% de cuota diaria.",
  "base_enviados": 2550,
  "rebotes_permanentes": {
    "total": 89,
    "tasa_pct": 3.5,
    "categoria": "Rebotes permanentes",
    "descripcion": "NDR con código 5xx — destinatario inválido o cuenta eliminada.",
    "nivel": "observacion",
    "umbral_riesgo_pct": 5.0
  },
  "rebotes_temporales": { "...mismo esquema..." },
  "bloqueos_politica":  { "...mismo esquema..." },
  "sin_clasificar":     { "...mismo esquema..." },
  "supresiones": {
    "total": 23,
    "descripcion": "Destinatarios excluidos: bajas y lista de supresión activa.",
    "nivel": "saludable"
  },
  "respuestas_humanas": {
    "total": 188,
    "disponible_pendiente": true,
    "descripcion": "Dato pendiente de response_log en backend."
  },
  "dominios_incidencia": [
    { "dominio": "hotmail.com", "tipo": "Rebotes permanentes", "n": 12, "nivel": "warn" }
  ],
  "bandejas": [
    { "email": "ggarcia@qoricash.pe", "tasa_aceptacion_pct": 91.9, "estado": "saludable", "alerta": null }
  ]
}
```

**Notas:**
- `estado_global`: `"saludable"` | `"observacion"` | `"riesgo_elevado"` | `"suspendida"`.
- El frontend muestra alerta ejecutiva en la vista Resumen solo si `estado_global` es `"riesgo_elevado"` o `"suspendida"`.
- Semántica correcta: `tasa_aceptacion_pct` = "Gmail aceptó el mensaje". No implica entrega en bandeja.

---

### GET /api/campanas/concentracion

Diversificación de envíos por dominio.

```json
{
  "updated_at": "...",
  "partial": false,
  "mes": {
    "estado": "saludable",
    "empresas_alcanzadas": 550,
    "dominios_unicos": 412,
    "top3_pct": 5.3,
    "top_dominios": [
      { "dominio": "gmail.com",   "tipo": "Proveedor público", "n": 67, "pct": 2.6 },
      { "dominio": "hotmail.com", "tipo": "Proveedor público", "n": 41, "pct": 1.6 },
      { "dominio": "yahoo.pe",    "tipo": "Proveedor público", "n": 28, "pct": 1.1 }
    ]
  },
  "hoy": { "...mismo esquema que mes..." },
  "historico": {
    "estado": "saludable",
    "empresas_alcanzadas": 550,
    "dominios_unicos": 412,
    "top3_pct": 5.5
  }
}
```

---

### POST /api/campanas/pausa

Pausa la campaña activa.

**Request:** body vacío o `{}`.
**Response (200):**
```json
{ "ok": true, "paused": true, "updated_at": "..." }
```
**Response (error):**
```json
{ "ok": false, "error": "Descripción del error", "updated_at": "..." }
```

---

### POST /api/campanas/reanudar

Reanuda la campaña pausada.

**Request / Response:** misma forma que `/pausa` pero `"paused": false`.

---

## Notas de integración

1. **Modo demo vs integration:** El JS lee `#cc-app[data-mode]`. En `integration`, el TC se hace polling de `/api/campanas/status` cada 60s. El backend debe inyectar `cc_mode="integration"` en la vista Flask.

2. **Texto ejecutivo correcto:** Nunca usar "entregado en bandeja" para datos de aceptación Gmail. La frase correcta es: *"Gmail aceptó el mensaje. La entrega en la bandeja del destinatario no está confirmada."*

3. **Campos `_disponible`:** Cuando el backend implemente `response_log`, pasar `respondidos_disponible: true` y el valor real. El frontend detecta automáticamente y oculta el badge "pendiente backend".

4. **Alertas:** Siempre `motivo` + `impacto` + `accion`. Nunca `detalle`. El JS no renderiza `detalle`.
