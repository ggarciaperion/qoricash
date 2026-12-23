# DEPLOY PROCEDURE — WA Fase 2 Motor Comercial

> **Regla durante todo el despliegue**: `WA_MARKETING_ENABLED=false` en ambos servicios
> hasta completar verificación post-deploy. No enviar mensajes WA durante la migración.

---

## 1. Contexto de ramas

| Repo | Rama | PR |
|------|------|----|
| `qoricash` (Flask) | `feature/wa-fase2-motor-comercial` | #18 |
| `qoricash-worker` (Worker) | `feature/wa-fase2-motor-comercial` | #7 |

Merge en ese orden: **Flask primero**, luego Worker.

---

## 2. Migraciones de base de datos

### Por qué `flask db upgrade heads` y no `head`

Producción tiene **múltiples heads Alembic** (ramas de migraciones independientes,
p.ej. campañas email + WA). El comando `flask db upgrade head` falla con:

```
ERROR [flask_migrate] Error: Multiple head revisions are present for given
argument 'head'; please specify a specific target revision
```

La solución correcta es `flask db upgrade heads` (plural), que aplica todas
las heads pendientes.

### Ejecución automática vía `preDeployCommand`

`render.yaml` ya incluye:

```yaml
preDeployCommand: bash migrate.sh
```

`migrate.sh` ejecuta `flask db upgrade heads` con:
- Verificación previa de revisiones Alembic via psycopg2 (sin importar Flask completo)
- Abort automático si encuentra revisión desconocida en la DB (evita stamp ciego)
- `FLASK_CLI_ONLY=true` para suprimir eventlet.monkey_patch() durante la migración

**No ejecutar `flask db upgrade head` ni `flask db upgrade` manualmente en producción.**

### Tablas nuevas añadidas por Fase 2

La migración `wa_fase2_motor_comercial` crea (si no existen):

- `wa_schedule_lock` — propiedad de jornada (Worker ID + fecha)
- `wa_presupuesto_diario` — control de presupuesto por día
- `wa_prospectos_enviados` — registro de envíos con estado (enviado/incierto/cancelado)

Todas con `IF NOT EXISTS` — seguras en replay.

---

## 3. Variables de entorno por servicio

### Flask (`qoricash` en Render Web Service)

| Variable | Valor en deploy | Notas |
|----------|----------------|-------|
| `WA_MARKETING_ENABLED` | `false` | **Mantener false durante deploy** |
| `SYNC_API_KEY` | `<secret>` | Existente — no cambiar |
| `DATABASE_URL` | `<postgres>` | Existente — no cambiar |
| `WA_MOTOR_FASE2` | No aplica a Flask | Solo en Worker |

### Worker (`qoricash-worker` en Render Background Worker)

| Variable | Valor en deploy | Valor post-verificación | Notas |
|----------|----------------|------------------------|-------|
| `WA_MARKETING_ENABLED` | `false` | `true` (cuando autorices) | Kill switch principal |
| `WA_MOTOR_FASE2` | `true` | `true` | **Debe ser explícito** — default es `false` |
| `FLASK_BASE` | `https://app.qoricash.pe` | igual | URL del Flask en Render |
| `SYNC_API_KEY` | `<secret>` | igual | Mismo secret que Flask |
| `WA_ACCESS_TOKEN` | `<meta_token>` | igual | Token Meta API |
| `WA_PHONE_NUMBER_ID` | `<phone_id>` | igual | Phone Number ID Meta |
| `WA_VENTANA_INICIO` | `09:30` | igual | Hora Lima |
| `WA_VENTANA_FIN` | `14:30` | igual | Hora Lima |

> **CRÍTICO**: `WA_MOTOR_FASE2` NO tiene default true. Si se omite, el scheduler
> corre en modo Fase 1 silenciosamente sin error. Verificar que esté en Render.

### Variable dinámica post-deploy (sin restart)

| Mecanismo | Cómo activar | Ámbito | Reversible sin restart |
|-----------|-------------|--------|----------------------|
| `pausa_activa` (DB) | CRM → Config WA Comercial → `pausa_activa=true` | Solo envíos WA marketing | Sí |
| `WA_MARKETING_ENABLED=false` | Render env var + redeploy | Todo el scheduler WA | No (requiere restart) |

---

## 4. Secuencia de deploy

```
1. Merge PR #18 (Flask) → main
   └─ Render auto-deploy: preDeployCommand bash migrate.sh → flask db upgrade heads
   └─ Verificar: GET /health → 200, GET /wa-prospectos/api/comercial/config → incluye 'pausa_activa'

2. Merge PR #7 (Worker) → main
   └─ Render auto-deploy worker
   └─ Verificar: logs del worker arrancan sin error "motor_wa_fase2 no importable"

3. Verificación smoke test (con WA_MARKETING_ENABLED=false):
   └─ Worker arranca → "WA_MARKETING_ENABLED=false — scheduler detenido" en logs
   └─ No hay llamadas Meta API

4. Cuando autorices activación real:
   └─ Render: WA_MARKETING_ENABLED=true + WA_MOTOR_FASE2=true → Manual Redeploy
   └─ Verificar primeros envíos en logs y en tabla wa_prospectos_enviados
```

---

## 5. Rollback

### Rollback Worker (inmediato, sin downtime Flask)

```bash
# Render Dashboard → qoricash-worker → Manual Deploy → seleccionar commit anterior
# O via CLI:
git revert <sha-wa-fase2-commit> && git push origin main
```

Efecto: Worker vuelve a Fase 1. Flask no se toca. DB conserva tablas Fase 2 (no destructivo).

### Rollback Flask

```bash
git revert <sha-wa-fase2-commit> && git push origin main
# Render auto-redeploy con preDeployCommand
```

Las tablas `wa_schedule_lock`, `wa_presupuesto_diario`, `wa_prospectos_enviados` quedan
en la DB pero sin uso — no afectan el funcionamiento de Fase 1.

**No ejecutar `flask db downgrade`** sin revisar dependencias de otras ramas.

---

## 6. Verificación post-deploy

### Script diagnóstico Flask (read-only)

```bash
# Desde la máquina local o terminal Render:
python3 diagnostico_wa_flask.py
```

Verifica: tablas presentes, columna `pausa_activa` en config defaults, endpoint
`/wa-prospectos/api/comercial/config` responde con estructura correcta.

### Script diagnóstico Worker (read-only)

```bash
python3 diagnostico_wa_worker.py
```

Verifica: `motor_wa_fase2` importable, `check_pausa_activa` resuelve False con Flask activo,
`WA_MOTOR_FASE2` env var present, `scheduler_wa_diario` arranca sin error en dry-run.

---

*Generado para merge authorization — Fase 2 Motor Comercial WA*
*Scheduler suite: 32/32 | Motor+Integration: 49/49 | Fase1 seguridad: 50/50*
