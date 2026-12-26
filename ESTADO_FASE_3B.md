# ESTADO FASE 3B — QoriCash WhatsApp Suscripciones

**Última actualización:** 2026-12-26  
**Branch:** `feature/wa-fase3b-suscripciones`  
**Tests Flask:** 54 passed + 9 migration tests (63 total)  
**Tests Worker:** 26 passed  

---

## Objetivos completados ✅

| # | Objetivo | Estado | Tests |
|---|----------|--------|-------|
| OBJ 1 | Modelo comercial: OTP→activo (30d inicial / 60d cliente) | ✅ Implementado | TC03, TC06 |
| OBJ 2 | Config keys Fase 3B editables desde dashboard | ✅ Implementado | TC22 |
| OBJ 3 | Formulario público responsive + QR descargable | ✅ Implementado | — |
| OBJ 4 | Reactivación controlada (1 contacto/ciclo) | ✅ Implementado | TC43-TC45 |
| OBJ 5 | Baja efectiva + revalidar_consentimiento pre-send | ✅ Implementado | TC46-TC51 |
| OBJ 6 | Presupuesto con calendario real + feriados peruanos | ✅ Implementado | TC52-TC54 |
| OBJ 7 | Worker tests (scheduler + motor_wa_fase2) | ✅ 26 tests pasan | T01-T23 |
| OBJ 8 | Migraciones Flask + tests estructura | ✅ Implementado | TM01-TM09 |
| OBJ 9 | Meta template qoricash_verificacion_otp | ✅ Documentado | — |

---

## Detalles por objetivo

### OBJ 1 — Modelo comercial
- R2: OTP verificado sin operación → `activo` ciclo inicial 30 días
- R2b: OTP verificado con operación → `activo` ciclo cliente 60 días  
- R3: Upgrade automático (activo sin op → activo con op) al detectar operación
- Archivo: `app/services/wa_suscriptor_service.py`

### OBJ 3 — Formulario público + QR
- URL: `GET /wa-prospectos/suscripcion`
- QR PNG descargable: `GET /wa-prospectos/suscripcion/qr.png`
- QR info: `GET /wa-prospectos/suscripcion/qr`
- Guard: solo activo si `WA_SUSCRIPCIONES_ACTIVAS=true`
- Archivo: `app/routes/wa_suscripcion.py`

### OBJ 6 — Presupuesto calendario real
- `dias_laborables_mes(anio, mes)` → (count, lista no_laborables)
- `feriados_peru(anio)` → frozenset con feriados fijos + Semana Santa calculada
- API: `/dashboard/presupuesto` incluye `calendario`, `simulacion_mes`, `breakdown_tipos`
- Archivo: `app/services/wa_budget_service.py`, `app/routes/wa_comercial.py`

### OBJ 7 — Worker tests (en qoricash-worker)
- Archivo: `/Users/gianpierre/Desktop/Prospeccion/test_wa_fase3b_worker.py`
- 26 tests: feriados, pausa_activa, presupuesto, schedule lock, suscriptores Fase 3B

### OBJ 8 — Migraciones
- Migration: `migrations/versions/w1a2s3u4s5c6_wa_suscriptores.py`
- Tests estructurales: `tests/test_wa_migrations.py` (TM01-TM09 sin DB)
- TM10 requiere PG real: `WA_MIGRATION_TEST_DB=postgresql://localhost/qoricash_mc_test`

### OBJ 9 — Meta template
- Documentación completa: `docs/META_TEMPLATE_OTP_SETUP.md`
- Template: `qoricash_verificacion_otp` AUTHENTICATION, idioma `es`
- Variables Render: `WA_OTP_ENABLED`, `WA_OTP_PHONE_ID`, `WA_OTP_ACCESS_TOKEN`, `WA_OTP_TEMPLATE`, `WA_APP_SECRET`

---

## Bloqueos externos (requieren acción manual)

| Bloqueo | Razón | Acción requerida |
|---------|-------|-----------------|
| Meta template approval | Requiere cuenta Business activa | Crear template en Meta Business Suite → esperar aprobación 24-48h |
| `WA_OTP_ENABLED=true` | No activar sin template aprobado | Activar solo tras aprobación Meta |
| TM10 PostgreSQL aislado | Requiere DB `qoricash_mc_test` creada | `createdb qoricash_mc_test` + `WA_MIGRATION_TEST_DB=...` |
| PR merge | Política del proyecto | Dictamen formal antes de merge a main |

---

## Procedimiento de despliegue (cuando autorizado)

```bash
# 1. Merge PR #22 a main (Flask)
gh pr merge 22 --merge --repo ggarciaperion/qoricash

# 2. Render deploy automático (si CI/CD configurado)
# O manual: Render Dashboard → Deploy

# 3. Ejecutar migration en producción
flask db upgrade w1a2s3u4s5c6

# 4. Verificar en logs:
# [budget] Periodo YYYY-MM creado
# [wa_config] periodo_inicial_dias = 30

# 5. Activar suscripciones (solo si Meta template aprobado):
# Render → Environment → WA_SUSCRIPCIONES_ACTIVAS=true
```

## Procedimiento de rollback

```bash
# Revertir migration (preserva datos previos)
flask db downgrade d4w5f6a7s8e2

# Desactivar feature:
# Render → Environment → WA_SUSCRIPCIONES_ACTIVAS=false (o eliminar)

# Revertir deploy:
# Render Dashboard → Deploy → Rollback to previous
```

---

## Archivos modificados en este PR

### Flask (feature/wa-fase3b-suscripciones)
- `app/models/wa_commercial_config.py` — periodo_inicial_dias en DEFAULTS
- `app/models/wa_suscriptor.py` — campo reactivacion_notificada
- `app/services/wa_suscriptor_service.py` — R2/R2b/R3, elegibles_reactivacion, revalidar_consentimiento
- `app/services/wa_budget_service.py` — dias_laborables_mes, feriados_peru
- `app/routes/wa_comercial.py` — 14 KPIs, dashboard_presupuesto calendario real, 2 nuevos endpoints
- `app/routes/wa_suscripcion.py` — QR endpoint descargable
- `app/routes/crm.py` — logging mejorado en baja
- `app/static/wa_centro/wa-centro.js` — PROSPECTO/CLIENTE badges, config panel
- `migrations/versions/w1a2s3u4s5c6_wa_suscriptores.py` — reactivacion_notificada, downgrade fix
- `tests/test_wa_fase3b_suscripciones.py` — 54 tests (TC01-TC54)
- `tests/test_wa_migrations.py` — 9 migration tests (TM01-TM10)
- `docs/META_TEMPLATE_OTP_SETUP.md` — instrucciones template Meta

### Worker (feature/wa-fase3b en qoricash-worker)
- `test_wa_fase3b_worker.py` — 26 Worker integration tests
