# Estudio Creativo — Recorridos pendientes de prueba en navegador

Validación realizada: **revisión de código** (sin ejecución en navegador).
Commits entregados: `237c1e49`, `c9d0d3e7` en rama `estudio/frontend`.

---

## 1. Autosave y versión

| Recorrido | Cómo probarlo | Qué verificar |
|-----------|--------------|---------------|
| Guardado normal | Abrir proyecto, editar título, esperar 2 s | Indicador pasa: `● Sin guardar` → `⟳ Guardando...` → `✓ Guardado` |
| Error de red | Desconectar red, editar canvas, esperar 2 s | Indicador muestra `✗ Error`; tras 10 s reintenta automáticamente |
| Conflicto de versión | Dos pestañas, mismo proyecto. Pestaña A guarda un cambio. Pestaña B edita y guarda | B recibe 409: autosave se pausa, aparece barra de recuperación amber. Canvas de B intacto. Canvas del servidor = cambio de A |
| Barra de recuperación — Guardar local | Con conflicto activo en B, clic "Guardar local" | B sobreescribe servidor; `✓ Guardado`; barra desaparece |
| Barra de recuperación — Recargar del servidor | Con conflicto activo en B, clic "Recargar del servidor" | Canvas de B se reemplaza con el de A; barra desaparece |
| Sin reenvío automático | Con conflicto activo, editar el canvas | Ningún temporizador activa otro PATCH; indicador se mantiene amber |

---

## 2. Cambiar de proyecto durante operación en vuelo

| Recorrido | Cómo probarlo | Qué verificar |
|-----------|--------------|---------------|
| Ejecución en vuelo, cambio de proyecto | Ejecutar nodo en proyecto A (nodo IA lento). Mientras carga, abrir proyecto B | Cuando llega la respuesta de A, el canvas de B no se modifica; `ejecutando` vuelve a false |
| Guardado en vuelo, cambio de proyecto | Editar proyecto A, esperar debounce (< 2 s). Antes de que responda el PATCH, abrir B | Respuesta del PATCH de A no actualiza `_verLocal` ni `ssClass` de B |

---

## 3. Cambiar de nodo dentro del mismo proyecto durante ejecución

| Recorrido | Cómo probarlo | Qué verificar |
|-----------|--------------|---------------|
| Resultado llega al nodo original | Ejecutar nodo X. Mientras carga, clic en nodo Y | Nodo X queda en estado `done` (punto verde). Nodo Y no muestra resultado ajeno. `this.ultimo` y tab Resultado no se actualizan |
| Resultado visible al volver | Tras el caso anterior, clic en nodo X | Tab Resultado muestra el resultado de X (cargado desde canvas_data via `nsel`) |
| Error llega al nodo original | Mismo flujo con nodo que falla | Nodo X queda rojo; nodo Y sin cambios |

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
