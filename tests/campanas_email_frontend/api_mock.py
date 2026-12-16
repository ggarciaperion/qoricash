"""
QORICASH — CENTRO DE CAMPAÑAS EMAIL
Mock de API contractual — Fase 14C

Proporciona respuestas simuladas para los endpoints /api/campanas/*.
Todos los datos son ficticios y marcados como DEMO.

Contrato de forma: cada función retorna un dict con:
  - Los datos definitivos según el contrato con Terminal 2
  - updated_at: timestamp ISO
  - partial: bool (False en DEMO)

Los campos marcados con _disponible=False se corresponden con
endpoints que Terminal 2 aún no ha implementado.

IMPORTANTE: datos ficticios. No conectar a base de datos real.
"""

from datetime import datetime, timezone
import copy

# ── Timestamp de "ahora" (live — evita que el JS marque datos como stale) ───
def _now():
    return datetime.now(timezone.utc).isoformat()


def _resp(data, partial=False):
    """Envuelve datos en la forma estándar de respuesta."""
    return {**data, "updated_at": _now(), "partial": partial}


# ══════════════════════════════════════════════════════════════════
# STATUS — estado actual de la jornada + config base
# GET /api/campanas/status
# ══════════════════════════════════════════════════════════════════
STATUS = _resp({
    "campaign_paused": False,
    "config": {
        "lote_activo": "A",
        "mes": "Diciembre 2026",
        "jornadas_completadas": 8,
        "jornadas_totales": 21,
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
        "tc_compra": 3.7300,
        "tc_venta":  3.7700,
        "tc_ultima": "hace 14 min",
        "tc_vigente": True,
    },
    "tipo_cambio": {
        "compra": 3.7300,
        "venta":  3.7700,
        "fecha":  "14 Dic 2026, 11:00",
        "ultima": "hace 14 min",
        "vigente": True,
        "fuente":  "QoriCash",
    },
    "bandejas": [
        {"email": "ggarcia@qoricash.pe",  "cuota_enviada": 25,  "cuota_max": 500, "cuota_pct": 25, "estado": "saludable", "alerta": None},
        {"email": "gerencia@qoricash.pe", "cuota_enviada": 25,  "cuota_max": 500, "cuota_pct": 25, "estado": "saludable", "alerta": None},
        {"email": "info@qoricash.pe",     "cuota_enviada": 460, "cuota_max": 500, "cuota_pct": 92, "estado": "observacion","alerta": "Cuota diaria al 92%"},
    ],
    "log": [
        {"hora": "11:38", "evento": "Bloque 2 completado", "detalle": "75 comunicaciones · 69 aceptadas (Gmail) · 1 rebote · Lote A", "nivel": "ok"},
        {"hora": "10:35", "evento": "Bloque 1 completado", "detalle": "75 comunicaciones · 70 aceptadas (Gmail) · 2 rebotes · Lote A", "nivel": "ok"},
        {"hora": "10:28", "evento": "TC verificado",        "detalle": "S/ 3.7300 compra / S/ 3.7700 venta · Fuente: QoriCash",       "nivel": "info"},
        {"hora": "09:30", "evento": "Inicio de jornada",    "detalle": "Lote A · 14 Diciembre 2026 · 3 bandejas activas",              "nivel": "info"},
        {"hora": "00:05", "evento": "Sincronización nocturna","detalle": "612 registros verificados en Google Sheets",                  "nivel": "info"},
    ],
})

# ══════════════════════════════════════════════════════════════════
# MÉTRICAS — rendimiento comercial del mes
# GET /api/campanas/metricas
# ══════════════════════════════════════════════════════════════════
METRICAS = _resp({
    "emails_enviados":    2550,
    "emails_programados": 6300,
    "emails_aceptados":   2346,
    "emails_rebotados":    153,
    "empresas_unicas":     550,
    "empresas_objetivo":   600,
    "dominios_unicos":     412,
    "frecuencia_promedio": 4.6,
    "concentracion_top3_pct": 5.3,
    # Resultado comercial: pendiente response_log en backend
    "emails_respondidos":  188,
    "respondidos_disponible": False,  # T2 pendiente
    "interesados":          62,
    "interesados_disponible": False,
    "conversiones":          8,
    "conversiones_disponible": False,
})

# ══════════════════════════════════════════════════════════════════
# LOTES A y B
# GET /api/campanas/lotes
# ══════════════════════════════════════════════════════════════════
LOTES = _resp({
    "lote_a": {
        "prospectos_activos": 300,
        "emails_enviados":    1350,
        "interesados":          38,
        "conversiones":          5,
        "bajas":                12,
        "rebotes_permanentes":  44,
        "dias_ejecutados":       8,
        "dias_totales":         21,
        "proximo_envio":        "15 Dic 2026",
        "estado":               "saludable",
    },
    "lote_b": {
        "prospectos_activos": 250,
        "emails_enviados":    1200,
        "interesados":          24,
        "conversiones":          3,
        "bajas":                 8,
        "rebotes_permanentes":  45,
        "dias_ejecutados":       8,
        "dias_totales":         21,
        "proximo_envio":        "15 Dic 2026",
        "estado":               "saludable",
    },
})

# ══════════════════════════════════════════════════════════════════
# CALENDARIO
# GET /api/campanas/calendario
# ══════════════════════════════════════════════════════════════════
def _build_calendario():
    # Diciembre 2026: 1 es martes → start_offset=1 (L=0, M=1)
    days = []
    for d in range(1, 32):
        dow = (d + 0) % 7  # 1→martes, 6→domingo, 0→lunes
        is_weekend = dow in (5, 6)
        is_today = (d == 14)
        day = {"d": d, "mes": "Dic", "anio": 2026, "hoy": is_today, "weekend": is_weekend, "bloques": []}
        if is_weekend:
            day["weekend"] = True
        elif d < 14:
            # Jornadas completadas (simplificado: lunes-viernes)
            if not is_weekend:
                day["bloques"] = [
                    {"horario": "09:30–10:30", "label": "Bloque 1", "estado": "completo", "enviados": 75},
                    {"horario": "10:30–11:30", "label": "Bloque 2", "estado": "completo", "enviados": 75},
                    {"horario": "11:30–12:30", "label": "Bloque 3", "estado": "completo", "enviados": 75},
                    {"horario": "12:30–13:30", "label": "Bloque 4", "estado": "completo", "enviados": 75},
                ]
                day["tc"] = 3.7300
        elif d == 14:
            day["bloques"] = [
                {"horario": "09:30–10:30", "label": "Bloque 1", "estado": "completo",  "enviados": 75},
                {"horario": "10:30–11:30", "label": "Bloque 2", "estado": "completo",  "enviados": 75},
                {"horario": "11:30–12:30", "label": "Bloque 3", "estado": "en_curso",  "enviados": 0},
                {"horario": "12:30–13:30", "label": "Bloque 4", "estado": "programado","enviados": 0},
            ]
            day["tc"] = 3.7300
        elif not is_weekend:
            day["bloques"] = [
                {"horario": "09:30–10:30", "label": "Bloque 1", "estado": "programado", "enviados": 0},
                {"horario": "10:30–11:30", "label": "Bloque 2", "estado": "programado", "enviados": 0},
                {"horario": "11:30–12:30", "label": "Bloque 3", "estado": "programado", "enviados": 0},
                {"horario": "12:30–13:30", "label": "Bloque 4", "estado": "programado", "enviados": 0},
            ]
        days.append(day)

    return _resp({
        "mes": "Diciembre",
        "anio": 2026,
        "start_offset": 1,  # 1 Dic 2026 = martes
        "jornadas_completadas": 8,
        "jornadas_totales": 21,
        "dias": days,
    })

CALENDARIO = _build_calendario()

# ══════════════════════════════════════════════════════════════════
# BANDEJAS
# GET /api/campanas/bandejas
# ══════════════════════════════════════════════════════════════════
BANDEJAS = _resp({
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
            "ultima_actualizacion": "hace 2 min",
        },
        {
            "email": "gerencia@qoricash.pe",
            "rol": "Secundaria · Lotes A y B",
            "cuota_enviada": 25,
            "cuota_max": 500,
            "cuota_pct": 25,
            "enviados_mes": 850,
            "enviados_hoy": 50,
            "rebotes_perm": 48,
            "tasa_aceptacion_pct": 92.4,
            "estado": "saludable",
            "alerta": None,
            "ultima_actualizacion": "hace 2 min",
        },
        {
            "email": "info@qoricash.pe",
            "rol": "Terciaria · Lote B",
            "cuota_enviada": 25,
            "cuota_max": 500,
            "cuota_pct": 25,
            "enviados_mes": 850,
            "enviados_hoy": 50,
            "rebotes_perm": 54,
            "tasa_aceptacion_pct": 91.6,
            "estado": "saludable",
            "alerta": None,
            "ultima_actualizacion": "hace 2 min",
        },
    ]
})

# ══════════════════════════════════════════════════════════════════
# PROSPECTOS (paginados)
# GET /api/campanas/prospectos?page=1&per_page=20
# ══════════════════════════════════════════════════════════════════
_PROSPECTOS_SAMPLE = [
    {"id":1, "empresa":"Importaciones Norte SAC","ruc":"20601928365","contacto":"María García López","cargo":"Gerente","rubro":"Importación","email":"mgarcia@impnorte.pe","bandeja":"ggarcia","lote":"A","n_envios":5,"ultimo_contacto":"14 Dic","estado":"respondido","respuesta":"Solicita cotización USD 25k"},
    {"id":2, "empresa":"Textil Andino SAC","ruc":"20509283741","contacto":"Carlos Mendoza Ruiz","cargo":"CFO","rubro":"Manufactura","email":"cmendoza@texandino.pe","bandeja":"gerencia","lote":"B","n_envios":5,"ultimo_contacto":"12 Dic","estado":"interesado","respuesta":"Agenda reunión 17 Dic"},
    {"id":3, "empresa":"Distribuidora Lima SRL","ruc":"20100193842","contacto":"Ana Torres Silva","cargo":"Tesorera","rubro":"Retail","email":"atorres@distlima.pe","bandeja":"info","lote":"A","n_envios":4,"ultimo_contacto":"12 Dic","estado":"activo","respuesta":None},
    {"id":4, "empresa":"Exportaciones Sur SAC","ruc":"20601937264","contacto":"Jorge Pérez Castro","cargo":"Dir. Finanzas","rubro":"Exportación","email":"jperez@expsur.pe","bandeja":"ggarcia","lote":"B","n_envios":4,"ultimo_contacto":"10 Dic","estado":"activo","respuesta":None},
    {"id":5, "empresa":"Minera Horizonte SRL","ruc":"20509182734","contacto":"Roberto Llanos Torres","cargo":"Dir. Finanzas","rubro":"Minería","email":"rllanos@minhoriz.pe","bandeja":"gerencia","lote":"A","n_envios":4,"ultimo_contacto":"12 Dic","estado":"activo","respuesta":None},
    {"id":6, "empresa":"Farmacéutica Andes SAC","ruc":"20100293847","contacto":"Elena Carpio Medina","cargo":"Gerente Admin.","rubro":"Salud","email":"ecarpio@farmandes.pe","bandeja":"info","lote":"B","n_envios":5,"ultimo_contacto":"14 Dic","estado":"respondido","respuesta":"Reenviar propuesta"},
    {"id":7, "empresa":"Logística Perú SAC","ruc":"20601837283","contacto":"Raúl Mendívil S.","cargo":"Gerente","rubro":"Logística","email":"rmendivil@logperu.pe","bandeja":"ggarcia","lote":"A","n_envios":4,"ultimo_contacto":"12 Dic","estado":"rebotado","respuesta":None},
    {"id":8, "empresa":"Inversiones Pacífico SAC","ruc":"20601928347","contacto":"Carla Rodríguez","cargo":"Socia Fundadora","rubro":"Inmobiliaria","email":"crodriguez@invpac.pe","bandeja":"gerencia","lote":"B","n_envios":4,"ultimo_contacto":"12 Dic","estado":"cliente","respuesta":"Cliente activo"},
]

def get_prospectos(page=1, per_page=20, estado="", lote="", q=""):
    items = list(_PROSPECTOS_SAMPLE)
    if estado: items = [p for p in items if p["estado"] == estado]
    if lote:   items = [p for p in items if p["lote"] == lote]
    if q:
        q = q.lower()
        items = [p for p in items if q in p["empresa"].lower() or q in p["contacto"].lower()]
    total = len(items)
    start = (page - 1) * per_page
    items = items[start:start+per_page]
    return _resp({
        "items": items,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": max(1, -(-total // per_page)),
    })

def get_prospecto(pid):
    p = next((x for x in _PROSPECTOS_SAMPLE if x["id"] == pid), None)
    if not p:
        return None
    detail = dict(p)
    detail["historial"] = [
        {"fecha": "14 Dic 10:12", "evento": "Respuesta recibida", "detalle": p.get("respuesta","")},
        {"fecha": "14 Dic 09:35", "evento": "Comunicación enviada", "detalle": f"Bloque 1 · TC compra: 3.7300"},
        {"fecha": "10 Dic 09:38", "evento": "Comunicación enviada", "detalle": f"Bloque 1 · TC compra: 3.7300"},
        {"fecha": "07 Dic 09:42", "evento": "Comunicación enviada", "detalle": f"Bloque 1 · TC compra: 3.7400"},
        {"fecha": "03 Dic 09:35", "evento": "Comunicación enviada", "detalle": f"Bloque 1 · TC compra: 3.7100"},
    ]
    return _resp(detail)

# ══════════════════════════════════════════════════════════════════
# CONFIGURACIÓN
# GET /api/campanas/config
# ══════════════════════════════════════════════════════════════════
CONFIG = _resp({
    "total_bloques": 4,
    "emails_por_jornada": 300,
    "jornadas_mes": 21,
    "tc_fuente": "QoriCash",
    "tc_vigencia_min": 60,
    "bloques": [
        {"inicio":"09:30","fin":"10:30","emails_por_bloque":75,"bandejas":["ggarcia@qoricash.pe","gerencia@qoricash.pe","info@qoricash.pe"],"estado":"completo"},
        {"inicio":"10:30","fin":"11:30","emails_por_bloque":75,"bandejas":["ggarcia@qoricash.pe","gerencia@qoricash.pe","info@qoricash.pe"],"estado":"completo"},
        {"inicio":"11:30","fin":"12:30","emails_por_bloque":75,"bandejas":["ggarcia@qoricash.pe","gerencia@qoricash.pe","info@qoricash.pe"],"estado":"en_curso"},
        {"inicio":"12:30","fin":"13:30","emails_por_bloque":75,"bandejas":["ggarcia@qoricash.pe","gerencia@qoricash.pe","info@qoricash.pe"],"estado":"programado"},
    ],
})

# ══════════════════════════════════════════════════════════════════
# SALUD DE SERVICIOS
# GET /api/campanas/salud
# ══════════════════════════════════════════════════════════════════
SALUD = _resp({
    "servicios": [
        {"nombre":"Google Sheets",    "icono":"bi-table",          "estado":"activo","metrica":"612 registros","ultima":"hace 8 min","alerta":False,"pct":None},
        {"nombre":"ggarcia@qoricash", "icono":"bi-envelope",       "estado":"activo","metrica":"50 enviados hoy","ultima":"hace 2 min","alerta":False,"pct":25},
        {"nombre":"gerencia@qoricash","icono":"bi-envelope",       "estado":"activo","metrica":"50 enviados hoy","ultima":"hace 2 min","alerta":False,"pct":25},
        {"nombre":"info@qoricash",    "icono":"bi-envelope-exclamation","estado":"alerta","metrica":"460 enviados hoy","ultima":"hace 2 min","alerta":True,"pct":92},
        {"nombre":"Tipo de Cambio",   "icono":"bi-currency-dollar","estado":"activo","metrica":"S/ 3.7300 / 3.7700","ultima":"hace 14 min","alerta":False,"pct":None},
        {"nombre":"Render Worker",    "icono":"bi-cpu",            "estado":"activo","metrica":"182 MB RAM","ultima":"hace 1 min","alerta":False,"pct":None},
        {"nombre":"Sincronización",   "icono":"bi-arrow-repeat",   "estado":"activo","metrica":"2 en cola","ultima":"hace 3 min","alerta":False,"pct":None},
        {"nombre":"Cola de Rebotes",  "icono":"bi-arrow-left-right","estado":"alerta","metrica":"7 pendientes","ultima":"hace 22 min","alerta":True,"pct":None},
    ],
    "log": STATUS["log"],
})

# ══════════════════════════════════════════════════════════════════
# ALERTAS ACTIVAS
# GET /api/campanas/alertas
# ══════════════════════════════════════════════════════════════════
ALERTAS = _resp({
    "alertas": [
        {
            "nivel": "warn",
            "icono": "bi-envelope-exclamation",
            "titulo": "info@qoricash.pe al 92% de cuota diaria",
            "motivo":  "La bandeja ha procesado 460 de los 500 mensajes del límite diario de Gmail.",
            "impacto": "El Bloque 4 (12:30–13:30) podría no ejecutarse completamente desde esta bandeja. Capacidad efectiva reducida un 33%.",
            "accion":  "Monitorear el Bloque 3. Si se agota la cuota, el sistema redistribuirá hacia las dos bandejas restantes.",
            "hora": "11:42",
        },
        {
            "nivel": "warn",
            "icono": "bi-arrow-left-right",
            "titulo": "7 rebotes sin clasificar",
            "motivo":  "Se recibieron 7 notificaciones de rebote en las últimas 2 horas sin categoría confirmada.",
            "impacto": "Los destinatarios sin clasificar podrían incluirse en envíos futuros, generando rebotes adicionales.",
            "accion":  "Revisar log de rebotes. Marcar como permanentes para excluirlos del próximo envío.",
            "hora": "10:55",
        },
        {
            "nivel": "info",
            "icono": "bi-clock",
            "titulo": "Próximo bloque en 48 minutos",
            "motivo":  "Bloque 3 programado para las 11:30 — 75 comunicaciones del Lote A.",
            "impacto": "Ninguno. Jornada en curso con normalidad.",
            "accion":  "Verificar que el tipo de cambio QoriCash esté actualizado antes del envío (vigencia: 60 min).",
            "hora": "10:42",
        },
    ]
})

# ══════════════════════════════════════════════════════════════════
# ENTREGABILIDAD
# GET /api/campanas/entregabilidad
# ══════════════════════════════════════════════════════════════════
ENTREGABILIDAD = _resp({
    "estado_global": "observacion",
    "estado_label":  "En observación",
    "estado_detalle": "Rebotes permanentes en 3.5%. info@ al 92% de cuota diaria.",
    "base_enviados": 2550,
    "rebotes_permanentes": {"total":89,  "tasa_pct":3.5,"categoria":"Rebotes permanentes","descripcion":"NDR con código 5xx — destinatario inválido o cuenta eliminada.","nivel":"observacion","umbral_riesgo_pct":5.0},
    "rebotes_temporales":  {"total":41,  "tasa_pct":1.6,"categoria":"Rechazos temporales", "descripcion":"Falla 4xx — buzón lleno o servidor no disponible. Reintentos automáticos.","nivel":"saludable","umbral_riesgo_pct":8.0},
    "bloqueos_politica":   {"total":23,  "tasa_pct":0.9,"categoria":"Bloqueos por política","descripcion":"Rechazado por filtro de spam o límite de tasa. Revisar contenido.","nivel":"saludable","umbral_riesgo_pct":3.0},
    "sin_clasificar":      {"total":51,  "tasa_pct":2.0,"categoria":"Sin clasificar",        "descripcion":"Sin respuesta del servidor receptor — resultado desconocido.","nivel":"observacion","umbral_riesgo_pct":10.0},
    "supresiones":         {"total":23,  "descripcion":"Destinatarios excluidos antes del envío: bajas y lista de supresión activa.","nivel":"saludable"},
    "respuestas_humanas":  {"total":188, "disponible_pendiente":True,"descripcion":"Dato pendiente de response_log en backend."},
    "dominios_incidencia": [
        {"dominio":"hotmail.com","tipo":"Rebotes permanentes","n":12,"nivel":"warn"},
        {"dominio":"outlook.com","tipo":"Bloqueo por política","n":8, "nivel":"warn"},
        {"dominio":"yahoo.com",  "tipo":"Rechazo temporal",   "n":6, "nivel":"info"},
    ],
    "bandejas": [
        {"email":"ggarcia@qoricash.pe", "tasa_aceptacion_pct":91.9,"estado":"saludable","alerta":None},
        {"email":"gerencia@qoricash.pe","tasa_aceptacion_pct":92.4,"estado":"saludable","alerta":None},
        {"email":"info@qoricash.pe",    "tasa_aceptacion_pct":91.6,"estado":"observacion","alerta":"Cuota al 92%"},
    ],
    "ultima_actualizacion": "14 Dic 2026, 11:38",
})

# ══════════════════════════════════════════════════════════════════
# CONCENTRACIÓN / DIVERSIFICACIÓN
# GET /api/campanas/concentracion
# ══════════════════════════════════════════════════════════════════
CONCENTRACION = _resp({
    "periodo_ref": "Diciembre 2026",
    "umbral_alerta_pct": 15.0,
    "umbral_riesgo_pct": 30.0,
    "mes": {
        "empresas_contactadas": 550,
        "dominios_unicos": 412,
        "comunicaciones": 2550,
        "frecuencia_promedio": 4.6,
        "max_contactos_empresa": 8,
        "concentracion_top3_pct": 5.3,
        "estado": "saludable",
        "top_dominios": [
            {"dominio":"gmail.com",   "n":67,"pct":2.6,"tipo":"Proveedor público"},
            {"dominio":"hotmail.com", "n":41,"pct":1.6,"tipo":"Proveedor público"},
            {"dominio":"yahoo.pe",    "n":28,"pct":1.1,"tipo":"Proveedor público"},
            {"dominio":"outlook.com", "n":19,"pct":0.7,"tipo":"Proveedor público"},
        ],
    },
    "hoy": {
        "empresas_contactadas": 180,
        "dominios_unicos": 142,
        "comunicaciones": 150,
        "frecuencia_max": 2,
        "concentracion_top3_pct": 16.7,
        "estado": "observacion",
        "top_dominios": [
            {"dominio":"gmail.com",   "n":12,"pct":8.0,"tipo":"Proveedor público"},
            {"dominio":"hotmail.com", "n": 8,"pct":5.3,"tipo":"Proveedor público"},
            {"dominio":"yahoo.pe",    "n": 5,"pct":3.3,"tipo":"Proveedor público"},
        ],
    },
    "historico": {
        "empresas_contactadas": 550,
        "dominios_unicos": 412,
        "comunicaciones": 2550,
        "concentracion_top3_pct": 5.3,
        "estado": "saludable",
        "nota": "Histórico disponible con datos de meses anteriores en producción.",
        "top_dominios": [],
    },
})

# ══════════════════════════════════════════════════════════════════
# Estado de campaña (mutable por pausa/reanudar en DEMO)
# ══════════════════════════════════════════════════════════════════
_campaign_state = {"paused": False}

def pause_campaign():
    _campaign_state["paused"] = True
    return _resp({"ok": True, "paused": True, "timestamp": _NOW, "user": "demo"})

def resume_campaign():
    _campaign_state["paused"] = False
    return _resp({"ok": True, "paused": False, "timestamp": _NOW, "user": "demo"})

def is_paused():
    return _campaign_state["paused"]
