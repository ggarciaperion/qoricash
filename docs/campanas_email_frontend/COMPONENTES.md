# INVENTARIO DE COMPONENTES — Centro de Campañas Email
## Fase 14C · QoriCash

---

## Archivos del módulo

| Archivo | Propietario | Propósito |
|---|---|---|
| `app/templates/campanas_email/index.html` | T4 | Template Jinja2 principal — `{% extends "base.html" %}` |
| `app/static/campanas_email/campanas.css` | T4 | Estilos scoped bajo `#cc-app` |
| `app/static/campanas_email/campanas-api.js` | T4 | Cliente HTTP `window.CCAPI` |
| `app/static/campanas_email/campanas.js` | T4 | Lógica de UI `window.CC` |
| `tests/campanas_email_frontend/server.py` | T4 | Servidor local de pruebas (puerto 3018) |
| `tests/campanas_email_frontend/api_mock.py` | T4 | Mock de datos para tests |
| `tests/campanas_email_frontend/templates/base.html` | T4 | Shell mínimo para server local |
| `tests/campanas_email_frontend/take_screenshots.js` | T4 | Generador de capturas (Playwright) |
| `docs/campanas_email_frontend/CONTRATO_API.md` | T4 | Contrato de datos para Terminal 2 |
| `docs/campanas_email_frontend/COMPONENTES.md` | T4 | Este archivo |

**No modificar:** `app/__init__.py`, `app/templates/base.html`, `app/campanas_email/` (T2).

---

## Namespace JS

```
window.CC
├── CC.Utils       — helpers (num, pct, esc, el, set, html, pbar, dot, levelBadge)
├── CC.State       — estados UI (loading, error, empty, noperm, stale, partial, applyBanners)
├── CC.Router      — tab switching con lazy load (init, go, reload)
├── CC.Toast       — notificaciones flotantes (show)
├── CC.Confirm     — modal de confirmación (show)
├── CC.Controls    — controles pausa/reanudación (init, _sendAction, _renderBtn)
└── CC.Views       — vistas (resumen, lotes, calendario, bandejas, prospectos, config, salud)

window.CCAPI
├── CCAPI.get(path)              — GET /api/campanas/{path}
├── CCAPI.post(path, body)       — POST /api/campanas/{path}
└── CCAPI.poll(path, cb, ms)    — polling + cleanup
```

---

## Vistas (tabs)

| ID vista | Tab label | Endpoints consumidos | Lazy |
|---|---|---|---|
| `ccv-resumen` | Resumen | `status`, `metricas`, `entregabilidad` | No (carga inicial) |
| `ccv-lotes` | Lotes | `lotes` | Sí |
| `ccv-calendario` | Calendario | `calendario` | Sí |
| `ccv-bandejas` | Bandejas | `bandejas` | Sí |
| `ccv-prospectos` | Prospectos | `prospectos`, `prospectos/<id>` | Sí |
| `ccv-config` | Configuración | `config` | Sí |
| `ccv-salud` | Salud | `salud`, `entregabilidad`, `alertas`, `concentracion` | Sí |

---

## Componentes de UI

### Cabecera (`cc-header`)
- Logo + título "Centro de Campañas"
- Badge DEMO (solo en modo demo)
- Chip de estado (`cc-status-chip`): "Activa" / "Pausada"
- Botón Pausar/Reanudar (`cc-btn-pause`) — solo en demo/production o `cc_write_enabled=True`
- Alerta ejecutiva de entregabilidad (`cc-exec-alert-wrap`) — aparece solo si `estado_global` es `riesgo_elevado` o `suspendida`

### Tabs de navegación (`cc-nav`)
7 botones `[data-cc-nav]`. Routing por `CCRouter.go(view)`.

### Vista Resumen
- **Barra de jornada** (`cc-today-panel`): bloque actual, progreso, KPIs del día
- **Nota Gmail** (`cc-gmail-note`): "Gmail aceptó el mensaje. La entrega en la bandeja del destinatario no está confirmada." — texto fijo
- **Métricas mensuales** (`cc-metrics-body`): 3 secciones — Alcance, Actividad de Envío, Resultado Comercial
- **Bandejas mini** (`cc-bandejas-mini-body`): tabla compacta con estado
- **Tipo de Cambio** (`cc-tc-panel`): compra/venta con 4 decimales, fuente, vigencia
- **Hoy rápido** (`cc-kpi-hoy-body`): 4 KPIs en grid 2×2

### Vista Lotes
- 2 tarjetas (Lote A, Lote B) con métricas y barra de progreso de jornadas

### Vista Calendario
- Grid mensual con `start_offset`
- Click en día abre modal con bloques y TC del día

### Vista Bandejas
- 3 tarjetas por bandeja con barra de cuota, tasa de aceptación, estado

### Vista Prospectos
- Filter bar: estado, lote, búsqueda libre
- Tabla paginada: empresa, contacto, rubro, bandeja, lote, envíos, último contacto, estado
- Click en fila abre panel lateral (`cc-side-panel`) con historial

### Vista Configuración
- 4 tarjetas de bloques horarios (09:30–13:30) con emails_por_bloque y bandejas
- Panel de impacto operativo

### Vista Salud
- **Estado de Servicios** (`cc-health-cards`): 8 tarjetas (Google Sheets, 3 bandejas, TC, Render, Sincronización, Cola Rebotes)
- **Diversificación de Campaña** (`cc-conc-body`): KPIs + tabla top dominios. Toggle Mes/Hoy/Histórico
- **Entregabilidad** (`cc-entrega-body`): 5 categorías con tasa y nivel
- **Log de Eventos** (`cc-log-body`): tabla cronológica
- **Alertas Activas** (`cc-alertas-body`): formato motivo / impacto / acción

---

## Estados de datos (CCAPI)

| Estado | Condición | UI |
|---|---|---|
| `ok` | 200 + datos frescos | Render normal |
| `stale` | `updated_at` > 10 min | Render + banner naranja |
| `partial` | `partial: true` | Render + banner azul |
| `empty` | 204 o colección vacía | Icono inbox + texto |
| `error` | Falla de red o 4xx/5xx | Icono advertencia + botón Reintentar |
| `noperm` | 403 | Icono candado |

---

## Semántica corregida (Obj 3)

Términos **prohibidos** en texto ejecutivo visible:
- relay, SMTP, payload, heartbeat, tracking pixel, servidor de retransmisión

Términos correctos:
- "Aceptados por Gmail" = el servidor de Google procesó el mensaje
- "La entrega en la bandeja del destinatario no está confirmada." = disclaimer obligatorio
- `tasa_aceptacion_pct` = tasa de aceptación Gmail, NO tasa de entrega

---

## Controles de pausa/reanudación (Obj 5)

Implementación **pesimista** — UI solo actualiza tras confirmación del backend:

1. Click Pausar → modal de confirmación
2. Confirmar → `POST /api/campanas/pausa`
3. Solo si respuesta `{ok: true}` → actualizar chip de estado + botón
4. Si falla → mantener estado anterior + toast de error

Habilitados en: `cc_mode in ('demo', 'production')` o `cc_write_enabled=True`.
Deshabilitados en: `cc_mode='integration'` sin `cc_write_enabled`.

---

## CSS scoping

Todas las reglas bajo `#cc-app {}` para no interferir con:
- Bootstrap 5 (`main.css`)
- QoriCash design system (`design-v5.css`)
- Sidebar / main-wrapper del `base.html`

Tokens heredados de `design-v5.css`:
- `--q: #196BFE` (azul primario)
- `--cc-ok`, `--cc-err`, `--cc-amber` (semánticos)

---

## Modos de operación

| Modo | Configurado en Flask | Comportamiento JS |
|---|---|---|
| `demo` | `cc_mode="demo"` | Llama a mock API local. Badge DEMO visible. TC desde `/api/campanas/status`. |
| `integration` | `cc_mode="integration"` | Llama a backend real T2. Controles de escritura deshabilitados salvo `cc_write_enabled=True`. TC polling cada 60 s. |
| `production` | `cc_mode="production"` | Igual a integration con controles habilitados. |

---

## Servidor de pruebas local

```bash
cd /ruta/a/qoricash-campanas-frontend
python3 tests/campanas_email_frontend/server.py
# → http://localhost:3018/campanas/email
```

Capturas (requiere servidor corriendo):
```bash
node tests/campanas_email_frontend/take_screenshots.js
# → tests/campanas_email_frontend/screenshots/
# → 28 archivos: {1440,1280,768,390}_{resumen,lotes,calendario,bandejas,prospectos,config,salud}.png
```
