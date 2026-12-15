# Contrato API — Centro de Campañas Email (FASE 14B)

**Versión:** 1.0.0
**Fecha:** 2026-12-15
**Base URL producción:** `https://qoricash.onrender.com`

---

## Autenticación

### Endpoints de ingesta (worker → Flask)
Header: `Authorization: Bearer <SYNC_SECRET>`
La variable `SYNC_SECRET` debe ser idéntica en T1 (worker) y T3 (Flask).
Sin SYNC_SECRET configurado → 401 en todos los endpoints de ingesta.

### Endpoints de dashboard (sesión Flask-Login)
Requieren usuario autenticado con rol: `Master`, `Trader`, `Operador` o `Middle Office`.
Sin sesión activa → 401 / redirect 302 a `/login`.

---

## Endpoints de Ingesta

### POST /api/sync/campana/eventos
Recibe un batch de eventos del worker. Ruta primaria usada por `campana_sync.py`.

**Body:**
```json
{
  "eventos": [
    {
      "event_type":    "comunicacion",
      "event_id":      "comm_42_2026-12-15",
      "lote_id":       "cm_202612_a",
      "item_id":       42,
      "bandeja":       "ggarcia",
      "fecha_jornada": "2026-12-15",
      "email":         "ceo@empresa.com",
      "sector":        "mineria",
      "enviado_en":    "2026-12-15T10:00:00Z",
      "gmail_message_id": "19315abc123"
    }
  ],
  "batch_size": 1
}
```

**Respuestas:**

| Código | Descripción |
|--------|-------------|
| 200 | Todos procesados exitosamente |
| 207 | Partial — algunos inválidos o errores (ver `detalle`) |
| 400 | Payload JSON inválido o campo `eventos` faltante |
| 401 | Sin credenciales o SYNC_SECRET incorrecto |

**Body 200:**
```json
{
  "ok": true,
  "procesados": 3,
  "duplicados": 0,
  "invalidos":  0,
  "errores":    0,
  "detalle":    []
}
```

**Body 207 (parcial):**
```json
{
  "ok": true,
  "procesados": 2,
  "duplicados": 0,
  "invalidos":  1,
  "errores":    0,
  "detalle": [
    {
      "index":    1,
      "event_id": "evt_bad_01",
      "status":   "invalid",
      "msg":      "bandeja desconocida: 'postmaster'"
    }
  ]
}
```

---

### POST /api/campanas/eventos
Alias de `/api/sync/campana/eventos` para compatibilidad con `EVENTOS_WORKER_V1.json`.
Mismo comportamiento y contrato.

---

### POST /api/campanas/rebotes
Recibe un rebote individual.

**Body (evento tipo `rebote`):**
```json
{
  "event_type":          "rebote",
  "event_id":            "rebote_42_1734261600",
  "lote_id":             "cm_202612_a",
  "item_id":             42,
  "bandeja":             "ggarcia",
  "rebote_tipo":         "hard",
  "email":               "bad@cfgperu.com",
  "rebote_motivo":       "550 5.1.1 The email account does not exist",
  "rebote_detectado_en": "2026-12-15T11:00:00Z"
}
```

**Respuestas:**

| Código | Descripción |
|--------|-------------|
| 200 | Procesado |
| 409 | Duplicado (event_id ya existe) |
| 422 | Payload inválido |
| 401 | Sin credenciales |

**Body 200:**
```json
{"ok": true, "event_id": "rebote_42_1734261600"}
```

**Body 409:**
```json
{"ok": true, "duplicate": true, "event_id": "rebote_42_1734261600"}
```

---

### POST /api/campanas/respuestas
Recibe una respuesta clasificada.

**Body (evento tipo `respuesta`):**
```json
{
  "event_type":         "respuesta",
  "event_id":           "resp_inbox_20261215_001",
  "lote_id":            "cm_202612_a",
  "clasificacion":      "respuesta_positiva",
  "bandeja_receptora":  "ggarcia",
  "item_id":            42,
  "jornada_id":         15,
  "correlacion_metodo": "gmail_message_id",
  "email":              "ceo@empresa.com",
  "recibido_at":        "2026-12-15T12:00:00Z"
}
```

Clasificaciones válidas: `respuesta_positiva` | `consulta_tc` | `auto_reply` | `no_contactar` | `bounce`

**Respuestas:** igual que `/api/campanas/rebotes` (200/409/422/401).

---

### GET /api/campanas/lotes/{lote_id}
Estado actual del lote. Usado por el worker para pull y por el dashboard.

**Respuesta 200:**
```json
{
  "ok": true,
  "lote": {
    "lote_id":             "cm_202612_a",
    "es_mensual":          true,
    "letra":               "A",
    "anio_mes":            "2026-12",
    "estado":              "en_progreso",
    "es_recurrente":       false,
    "worker_total_elegibles": 300,
    "comunicaciones":      150,
    "jornadas":            2,
    "rebotes_hard":        30,
    "rebotes_soft":        5,
    "respuestas_positivas": 3,
    "no_contactar":        1,
    "retiros":             0,
    "tasa_rebote_pct":     23.33,
    "tasa_respuesta_pct":  2.0,
    "primera_comunicacion_at": "2026-12-01T10:00:00+00:00",
    "ultima_comunicacion_at":  "2026-12-15T10:00:00+00:00",
    "ultimo_evento_at":        "2026-12-15T14:00:00+00:00"
  },
  "sync": {
    "eventos_recibidos":  210,
    "eventos_procesados": 208,
    "eventos_duplicados": 2,
    "ultimo_evento_at":   "2026-12-15T14:00:00+00:00"
  }
}
```

**Respuesta 404:**
```json
{"ok": false, "error": "lote 'cm_202699_z' no encontrado"}
```

---

### GET /api/sync/campana/confirmados
Metadatos globales de sync. Usado por `campana_sync.py` para confirmar recepción.

**Respuesta 200:**
```json
{
  "ok":                 true,
  "eventos_procesados": 208,
  "eventos_duplicados": 2,
  "ultimo_evento_at":   "2026-12-15T14:00:00+00:00",
  "antiguedad_minutos": 5
}
```

---

## Tipos de Evento

### comunicacion
| Campo | Tipo | Requerido | Descripción |
|-------|------|-----------|-------------|
| event_id | string | Sí | Opaque ID único del evento |
| lote_id | string | Sí | ID del lote (máx 50 chars) |
| item_id | integer | Sí | ID del ec_lote_items en SQLite |
| bandeja | string | Sí | `ggarcia` \| `gerencia` \| `info` |
| fecha_jornada | string | Sí | Fecha Lima `YYYY-MM-DD` |
| email | string | No | Email del destinatario (solo se guarda el dominio) |
| sector | string | No | Sector económico del prospecto |
| enviado_en | ISO-8601 | No | Timestamp UTC del envío |
| gmail_message_id | string | No | ID del mensaje en Gmail API |

### rebote
| Campo | Tipo | Requerido | Descripción |
|-------|------|-----------|-------------|
| event_id | string | Sí | |
| lote_id | string | Sí | |
| item_id | integer | Sí | |
| rebote_tipo | string | Sí | `hard` \| `soft` \| `reputacion` |
| bandeja | string | No | Bandeja que envió |
| email | string | No | Email del destinatario (solo dominio guardado) |
| rebote_motivo | string | No | Texto SMTP (máx 500 chars) |
| rebote_detectado_en | ISO-8601 | No | |

### respuesta
| Campo | Tipo | Requerido | Descripción |
|-------|------|-----------|-------------|
| event_id | string | Sí | |
| lote_id | string | Sí | |
| clasificacion | string | Sí | `respuesta_positiva` \| `consulta_tc` \| `auto_reply` \| `no_contactar` \| `bounce` |
| bandeja_receptora | string | No | Bandeja que recibió |
| item_id | integer | No | |
| jornada_id | integer | No | ID de ec_jornada correlacionada |
| correlacion_metodo | string | No | Método de correlación usado |
| email | string | No | (solo dominio guardado) |
| recibido_at | ISO-8601 | No | |

### retiro
| Campo | Tipo | Requerido | Descripción |
|-------|------|-----------|-------------|
| event_id | string | Sí | |
| lote_id | string | Sí | |
| item_id | integer | Sí | |
| motivo | string | No | `baja_voluntaria` \| `conversion` \| `no_contactar` \| `rebote_hard_permanente` |
| email | string | No | (solo dominio guardado) |
| registrado_en | ISO-8601 | No | |

### estado_lote
| Campo | Tipo | Requerido | Descripción |
|-------|------|-----------|-------------|
| event_id | string | Sí | |
| lote_id | string | Sí | |
| estado | string | Sí | `pendiente` \| `en_progreso` \| `completado` \| `pausado` \| `cancelado` \| `error` |
| total_items | integer | No | Total de items en el roster |
| total_jornadas | integer | No | Jornadas enviadas |
| evaluado_en | ISO-8601 | No | |
| fecha_inicio | string | No | `YYYY-MM-DD` |
| fecha_fin | string | No | `YYYY-MM-DD` |
| resumen | object | No | `{enviados, rebotes_hard, rebotes_soft, respuestas_positivas, no_contactar, tasa_entrega_pct, tasa_respuesta_pct}` |

---

## Endpoints de Dashboard

Todos requieren sesión Flask-Login. Auth header no requerido.

### GET /api/campanas/resumen
Métricas ejecutivas del lote más reciente.

### GET /api/campanas/lotes?limit=20
Lista de lotes ordenados por recencia.

### GET /api/campanas/jornada-actual
Comunicaciones del día actual (fecha Lima).

### GET /api/campanas/bandejas
Estado operativo de todas las bandejas.

### GET /api/campanas/rebotes/resumen?lote_id=cm_202612_a
Distribución de rebotes por dominio y tipo. `lote_id` es opcional.

### GET /api/campanas/respuestas/lista?clasificacion=respuesta_positiva&limit=50
Respuestas recientes. Parámetros opcionales: `clasificacion`, `limit`.

### GET /api/campanas/entregabilidad?dias=30
Tasas de entrega y rebotes de los últimos N días.

**Respuesta 200:**
```json
{
  "ok": true,
  "periodo_dias":        30,
  "total_enviados":      663,
  "total_rebotes_hard":  126,
  "total_rebotes_soft":  34,
  "total_respuestas_pos": 0,
  "tasa_rebote_pct":     24.13,
  "tasa_respuesta_pct":  0.0,
  "alerta_critica":      true,
  "alerta_alta":         false
}
```

### GET /api/campanas/sync/estado
Frescura del canal T1→T3.

### POST /api/campanas/control
Registra una orden operativa (sin efecto en el worker en FASE 14B).

**Body:**
```json
{
  "tipo":   "pausa",
  "notas":  "Pausa preventiva por tasa de rebotes > 40%",
  "parametros": {"duracion_horas": 24}
}
```

Tipos válidos: `pausa` | `reanudacion` | `ajuste_config`

**Respuesta 200:**
```json
{
  "ok":    true,
  "id":    42,
  "tipo":  "pausa",
  "estado": "pendiente",
  "advertencia": "Escritura al worker desactivada. La orden queda registrada pero no se ejecutará hasta la integración final."
}
```

---

## Idempotencia y límites

| Parámetro | Valor |
|-----------|-------|
| `MAX_EVENTOS_BATCH` | 500 eventos por request |
| `MAX_LOTE_ID_LEN` | 50 caracteres |
| `MAX_MOTIVO_LEN` | 500 caracteres |
| Duplicado (event_id) → batch | Contado en `duplicados`, sin error |
| Duplicado (event_id) → individual | Respuesta 409 con `"duplicate": true` |
| Email completo | Nunca almacenado; solo `email_dominio` |

---

## Formato de lote_id

| Formato | Ejemplo | Descripción |
|---------|---------|-------------|
| Mensual | `cm_202612_a` | Lote A de diciembre 2026 |
| Mensual | `cm_202701_b` | Lote B de enero 2027 |
| Diario | `2026-12-15-X` | Lote diario (formato libre) |
