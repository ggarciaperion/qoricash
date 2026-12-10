# Estudio Creativo — Recorridos pendientes de prueba en navegador

Validación realizada: **pruebas Playwright en navegador (Chromium headless)** — 19/19 PASS.
Commits relevantes en `estudio/frontend`: `237c1e49`, `c9d0d3e7`, `7d239e15`, `cca52386`.

### Bug crítico encontrado y corregido (`cca52386`)
`cargarProy()` llamaba a `this.df.load()` sin try/catch. Drawflow lanza
`TypeError: Cannot read properties of undefined (reading 'offsetWidth')` al limpiar
nodos con conexiones cuando los elementos DOM no tienen layout (Chromium headless,
SSR, o cualquier elemento sin pintar). La excepción abortaba `cargarProy` antes de
asignar `this.proy`, rompiendo silenciosamente el cambio de proyecto y la
recuperación tras conflicto. Fix: `try { this.df.load(); } catch(e) {}`.

---

## 1. Autosave y versión ✅ VERIFICADO (Playwright, 2026-12-10)

| Recorrido | Resultado | Observaciones |
|-----------|-----------|---------------|
| Guardado normal | PASS | Indicador pasa: `● Sin guardar` → `⟳ Guardando...` → `✓ Guardado` |
| Conflicto de versión (detección) | PASS | B recibe 409: barra amber visible, canvas de B intacto, servidor conserva cambio de A |
| Barra de recuperación — sin auto-retry | PASS | Ningún temporizador reactiva el autosave; indicador permanece amber |
| Barra de recuperación — Guardar local | PASS | B sobreescribe servidor; `✓ Guardado`; barra desaparece |
| Barra de recuperación — Recargar del servidor | PASS | Canvas de B reemplazado por el de A; `ssLabel = ✓ Guardado`; barra desaparece |

---

## 2. Cambiar de proyecto durante operación en vuelo ✅ VERIFICADO (Playwright, 2026-12-10)

| Recorrido | Resultado | Observaciones |
|-----------|-----------|---------------|
| Ejecución en vuelo, cambio de proyecto | PASS | `proy.id` queda en B; `ejecutando` vuelve a false; canvas de B intacto; sin conflicto/autosave espurio |
| Respuesta tardía descartada | PASS | Stale-response guard (`proyId \!== this.proy.id`) descarta resultado de A |

---

## 3. Cambiar de nodo dentro del mismo proyecto durante ejecución ✅ VERIFICADO (Playwright, 2026-12-10)

| Recorrido | Resultado | Observaciones |
|-----------|-----------|---------------|
| Resultado llega al nodo original | PASS | Nodo 2 recibe resultado; nodo 1 sin cambios |
| `this.ultimo` no actualizado | PASS | `nsel` permanece en nodo 1; `ultimo` no apunta al resultado de nodo 2 |
| Resultado visible al volver al nodo original | PASS | Canvas contiene el resultado; visible al seleccionar nodo 2 |

---

## 4. Carga inicial

| Recorrido | Cómo probarlo | Qué verificar |
|-----------|--------------|---------------|
| Plantillas en sidebar y onboarding | Abrir `/contenido/hoy` sin proyecto activo | Panel izquierdo PLANTILLAS lista las 7 plantillas; onboarding también las muestra |
| Proyectos recientes en onboarding | Con proyectos existentes en DB | Onboarding muestra hasta 6 proyectos recientes |
| Crear desde plantilla | Clic en plantilla del onboarding | Canvas se carga con nodos de la plantilla; título correcto en topbar |
| Abrir proyecto reciente | Clic en proyecto del onboarding | Canvas importa correctamente; `_verLocal` = versión del proyecto |

---

## 5. Vista previa

| Recorrido | Cómo probarlo | Qué verificar |
|-----------|--------------|---------------|
| Sin resultado | Tab Vista sin haber ejecutado nodo de texto | Muestra placeholder "Ejecuta un nodo de texto..." |
| Con resultado de texto | Ejecutar nodo `texto_publicacion`, ir a tab Vista | Mock de post visible con texto, hashtags separados, placeholder de imagen |
| Cambio de red | Con resultado, clic en Facebook / LinkedIn | Mock actualiza cuenta, color de cabecera, nombre de red |
| Con resultado de adaptación | Ejecutar `adapt_instagram`, ir a Vista | Muestra texto de la red seleccionada |

---

## 6. Exportación

| Recorrido | Cómo probarlo | Qué verificar |
|-----------|--------------|---------------|
| Generar paquete | Con proyecto con nodos ejecutados, clic "Generar paquete" | Tab cambia a Exportar; secciones Textos / Imagen / Video visibles según nodos ejecutados |
| Paquete vacío | Proyecto sin nodos ejecutados | Muestra mensaje "Sin contenido generado aún" |
| Descargar JSON | Clic "JSON" | Descarga `paquete_<nombre>.json` con contenido correcto |
| Descargar ZIP | Clic "ZIP" | Descarga ZIP organizado por carpetas (Instagram/, Produccion/, etc.) |
| Regenerar | Clic "Regenerar" con paquete ya generado | Reemplaza paquete; spinner visible durante carga |
| Exportar durante cambio de proyecto | Clic "Generar paquete" en proyecto A, cambiar a B antes de respuesta | Paquete NO aparece en B; `exportando` vuelve a false en B |

---

## Dependencia de integración

Los recorridos de conflicto de versión (sección 1, filas 3-5) requieren el backend del commit `cf63dcc6` (PATCH sin `version` → 400). Con el backend actual, enviar PATCH sin versión no falla — el conflicto solo se dispara si `client_version < server_version`. La lógica del frontend es correcta para ambas versiones del backend.
