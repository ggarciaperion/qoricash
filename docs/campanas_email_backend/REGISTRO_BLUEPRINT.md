# Registro de Blueprints — campanas_email

**Para el integrador:** instrucciones paso a paso para activar el módulo en la app Flask principal.

---

## 1. Pre-requisitos

- Rama `feature/campanas-backend` aprobada y mergeada a `main`.
- Migración `ce1a2m3p4a5n6` ejecutada en Render: `flask db upgrade ce1a2m3p4a5n6`
- Variable de entorno `SYNC_SECRET` configurada en Render (igual que en el worker).

---

## 2. Registro en `app/__init__.py`

Agregar DESPUÉS del registro de `sync_api_bp` (mantener orden):

```python
# ── Campanas Email (FASE 14B) ──────────────────────────────────────────────
from app.campanas_email import campanas_ingest_bp, campanas_api_bp
app.register_blueprint(campanas_ingest_bp)
app.register_blueprint(campanas_api_bp)
```

**Ubicación exacta:** buscar el bloque donde se registran los demás blueprints de sync:

```python
# INSERTAR AQUÍ:
from app.campanas_email import campanas_ingest_bp, campanas_api_bp
app.register_blueprint(campanas_ingest_bp)
app.register_blueprint(campanas_api_bp)
```

---

## 3. Verificación post-registro

```bash
flask routes | grep campanas
```

Debe mostrar:

```
campanas_ingest.sync_campana_eventos    POST    /api/sync/campana/eventos
campanas_ingest.sync_campana_confirmados GET    /api/sync/campana/confirmados
campanas_ingest.campanas_eventos        POST    /api/campanas/eventos
campanas_ingest.campanas_rebote         POST    /api/campanas/rebotes
campanas_ingest.campanas_respuesta      POST    /api/campanas/respuestas
campanas_ingest.campanas_lote_estado    GET     /api/campanas/lotes/<lote_id>
campanas_api.resumen_ejecutivo          GET     /api/campanas/resumen
campanas_api.listar_lotes               GET     /api/campanas/lotes
campanas_api.detalle_lote               GET     /api/campanas/lotes/<lote_id>
campanas_api.jornada_actual             GET     /api/campanas/jornada-actual
campanas_api.estado_bandejas            GET     /api/campanas/bandejas
campanas_api.rebotes_resumen            GET     /api/campanas/rebotes/resumen
campanas_api.respuestas_lista           GET     /api/campanas/respuestas/lista
campanas_api.entregabilidad             GET     /api/campanas/entregabilidad
campanas_api.sync_estado                GET     /api/campanas/sync/estado
campanas_api.registrar_control          POST    /api/campanas/control
```

---

## 4. Ejecutar migración

```bash
# En Render Shell o localmente con DATABASE_URL apuntando a la DB de producción:
flask db upgrade ce1a2m3p4a5n6

# Verificar que las 9 tablas fueron creadas:
flask db current
# debe mostrar: ce1a2m3p4a5n6 (head)
```

---

## 5. Smoke test post-deploy

```bash
# Desde Render Shell — reemplazar <SYNC_SECRET> con el valor real:
curl -s -X GET https://qoricash.onrender.com/api/sync/campana/confirmados \
  -H "Authorization: Bearer <SYNC_SECRET>" | python3 -m json.tool
# Debe retornar: {"ok": true, "eventos_procesados": 0, ...}
```

---

## 6. Restricciones activas (FASE 14B)

| Restricción | Detalle |
|-------------|---------|
| Escritura al worker | DESACTIVADA. `POST /api/campanas/control` persiste la intención pero NO envía nada al worker. |
| Integración con WA | No implementada en esta fase. |
| Rutas de campaña mensual (§13.4 del contrato) | Solo las rutas básicas implementadas; resumen mensual completo en FASE 14C. |

---

## 7. Rollback

Si la migración falla o hay conflicto:

```bash
flask db downgrade ce1a2m3p4a5n6
# o para volver al estado anterior:
flask db downgrade z9merge_all_heads
```

Esto elimina las 9 tablas sin afectar el resto del schema.
