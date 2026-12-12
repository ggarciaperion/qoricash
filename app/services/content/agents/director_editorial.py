"""
Agente 2: Director Editorial.

Recibe la investigación del día (noticias + datos de mercado) y la ficha de
marca, consulta el historial reciente para evitar repetición y selecciona
exactamente 5 ángulos que cubren los 5 pilares editoriales:

  mercados    — apertura de mercados, tipo de cambio, contexto internacional
  educacion   — educación financiera, tutoriales, conceptos útiles
  marca       — historia, valores, diferenciadores verificados de Qoricash
  comercial   — beneficios concretos del servicio, audiencias específicas
  comunidad   — coyuntura, actualidad, contenido de comunidad / interacción

Para cada pieza devuelve un brief completo: pilar, topic, audiencia, formato,
canal, gancho, objetivo de la pieza y métrica principal esperada.
"""
import json
import logging
from datetime import datetime, timedelta

log = logging.getLogger(__name__)

SYSTEM = """Eres el Director Editorial de Qoricash, casa de cambio digital peruana.

Tu función es seleccionar los 5 ángulos de mayor valor para la entrega diaria,
cubrir los 5 pilares (mercados, educacion, marca, comercial, comunidad) y
entregar a cada agente un brief claro para que produzca la pieza sin ambigüedad.

CRITERIOS DE SELECCIÓN:
1. Utilidad: ¿qué información accionable lleva al lector?
2. Actualidad: ¿tiene un dato o contexto de hoy o de los últimos días?
3. Originalidad: ¿cubre un ángulo distinto a los 10 últimos temas publicados?
4. Acción: ¿por qué alguien guardaría, compartiría, comentaría o haría clic?

REGLAS:
- Exactamente 5 piezas, una por pilar.
- Adapta el formato al tema (gráfica para mercados, carrusel para tutoriales,
  post para coyuntura, etc.).
- Siempre distingue la tasa BCRP (referencial) de la tasa comercial Qoricash.
- Si no hay datos de mercado recientes para "mercados", elige un ángulo educativo
  sobre tipo de cambio o divisas.
- Para "comercial", usa solo los beneficios de la lista verificada.
- Asigna la métrica esperada (guardado/compartido/comentario/clic) según el
  objetivo real de la pieza.
"""

# Pilares editoriales fijos — el Director debe cubrir los 5 cada día
PILARES = ('mercados', 'educacion', 'marca', 'comercial', 'comunidad')

# Formato sugerido por pilar (puede ser overrideado por el Director)
FORMATO_DEFAULT = {
    'mercados':   'post',      # imagen informativa + datos
    'educacion':  'carrusel',  # paso a paso con láminas
    'marca':      'post',      # post con historia/diferenciador
    'comercial':  'post',      # post LinkedIn / Instagram comercial
    'comunidad':  'post',      # coyuntura o interacción
}

METRICA_DEFAULT = {
    'mercados':   'guardado',
    'educacion':  'guardado',
    'marca':      'compartido',
    'comercial':  'clic',
    'comunidad':  'comentario',
}


def run(stage, pipeline):
    """
    Ejecuta el Director Editorial para diario_v2.
    Lee output del Investigador, consulta historial y selecciona 5 ángulos.
    """
    from app.models.content_pipeline import PipelineStage, BrandConfig
    from app.services.ai.client import ask_json, SONNET

    inv_stage = PipelineStage.query.filter_by(
        pipeline_id=pipeline.id,
        agent_role='investigador',
    ).first()

    if not inv_stage or not inv_stage.output_data:
        return {'ok': False, 'reason': 'No hay output del Investigador.', 'briefs': []}

    inv_out = inv_stage.output_dict
    brand   = BrandConfig.get_current()

    # ── Contexto investigador ─────────────────────────────────────────────────
    research_ctx = _build_research_context(inv_out)

    # ── Historial reciente para anti-repetición ───────────────────────────────
    history_ctx = _get_recent_history()

    # ── Beneficios verificados ────────────────────────────────────────────────
    benefits   = brand.benefits_list[:6]
    prohibited = brand.claims_list[:5]

    prompt = f"""INVESTIGACIÓN DEL DÍA:
{research_ctx}

HISTORIAL (últimos 14 días — evitar repetir estos ángulos):
{history_ctx}

BENEFICIOS VERIFICADOS DE QORICASH:
{json.dumps(benefits, ensure_ascii=False, indent=2)}

AFIRMACIONES PROHIBIDAS:
{json.dumps(prohibited, ensure_ascii=False, indent=2)}

TAREA: Selecciona exactamente 5 ángulos, uno por pilar.

Para cada pieza devuelve:
{{
  "pilar": "mercados|educacion|marca|comercial|comunidad",
  "topic": "título concreto de la pieza (máx 80 chars)",
  "audiencia": "a quién va dirigida específicamente",
  "formato": "post|carrusel|reel",
  "canal": "linkedin|instagram|facebook",
  "gancho": "primera línea o apertura que genera curiosidad (máx 100 chars)",
  "angulo": "qué hace única esta pieza hoy — qué aporta que no existe aún",
  "objetivo": "qué debe lograr la pieza (1 oración)",
  "objetivo_metrica": "guardado|compartido|comentario|clic",
  "hipotesis": "por qué alguien realizaría esa acción al ver esta pieza",
  "fuente_clave": "qué dato de la investigación respalda el ángulo (o 'elaboración editorial')"
}}

Reglas:
- Para "mercados": si hay dato de TC del día, úsalo. Si no, elige educación sobre divisas.
- Para "comercial": el topic debe ser verificable con un beneficio de la lista.
- Para "carrusel": el topic debe ser un tutorial o proceso con 3-5 pasos claros.
- Para "reel": solo si el movimiento visual ayuda a entender la historia.
- Evita ángulos de los últimos 14 días indicados en HISTORIAL.

Devuelve un array JSON de exactamente 5 objetos. Solo JSON."""

    db_session_close_ok = False
    try:
        from app.extensions import db
        db.session.close()
        db_session_close_ok = True
    except Exception:
        pass

    try:
        result = ask_json(prompt, system=SYSTEM, model=SONNET, max_tokens=3000)
        if isinstance(result, dict):
            # Claude can return {"briefs": [...]} or just an array
            briefs = result.get('briefs') or result.get('piezas') or list(result.values())[0] if result else []
        else:
            briefs = result if isinstance(result, list) else []

        # Validate: ensure each pillar is covered and enforce defaults where missing
        briefs = _validate_and_complete_briefs(briefs)

        return {
            'ok':     True,
            'briefs': briefs,
            'count':  len(briefs),
            'pilares_cubiertos': [b.get('pilar') for b in briefs],
        }

    except Exception as e:
        log.error(f'[DirectorEditorial] Claude error: {e}', exc_info=True)
        # Fallback: generate safe briefs without Claude
        fallback = _fallback_briefs(inv_out, brand)
        return {
            'ok':       True,
            'briefs':   fallback,
            'count':    len(fallback),
            'fallback': True,
            'warn':     f'Claude no disponible — briefs de respaldo: {str(e)[:100]}',
            'pilares_cubiertos': [b.get('pilar') for b in fallback],
        }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _build_research_context(inv_out: dict) -> str:
    """Convierte el output del Investigador en texto para el Director."""
    parts = []
    categorized = inv_out.get('categorized', {})

    tc_data = categorized.get('mercados')
    if tc_data:
        parts.append(
            f"TIPO DE CAMBIO: {tc_data.get('title', '')}\n"
            f"  Resumen: {(tc_data.get('summary', '') or '')[:300]}"
        )

    for cat in ('nacional', 'internacional'):
        n = categorized.get(cat)
        if n:
            parts.append(
                f"NOTICIA {cat.upper()}: {n.get('title', '')}\n"
                f"  Fuente: {n.get('source_name', '')}\n"
                f"  Fecha: {n.get('published_at', '')}\n"
                f"  Resumen: {(n.get('summary', '') or '')[:400]}"
            )

    missing = inv_out.get('categorias_faltantes', [])
    if missing:
        parts.append(f"SIN DATOS PARA: {', '.join(missing)}")

    if not parts:
        parts.append('Sin noticias disponibles — elaborar desde conocimiento editorial.')

    return '\n\n'.join(parts)


def _get_recent_history() -> str:
    """Devuelve los últimos 14 días de tópicos publicados para anti-repetición."""
    try:
        from app.models.content_proposal import ContentProposal
        cutoff = datetime.now() - timedelta(days=14)
        recent = (
            ContentProposal.query
            .filter(ContentProposal.created_at >= cutoff)
            .filter(ContentProposal.topic.isnot(None))
            .order_by(ContentProposal.created_at.desc())
            .limit(30)
            .all()
        )
        if not recent:
            return 'Sin historial reciente.'
        lines = [f"- [{p.pilar or p.delivery_type or '?'}] {p.topic}" for p in recent]
        return '\n'.join(lines[:20])
    except Exception as e:
        log.debug(f'[DirectorEditorial] history query failed: {e}')
        return 'Sin historial disponible.'


def _validate_and_complete_briefs(briefs: list) -> list:
    """
    Asegura que haya exactamente 5 briefs cubriendo los 5 pilares.
    Si Claude devolvió menos o faltan pilares, completa con defaults.
    """
    if not briefs or not isinstance(briefs, list):
        briefs = []

    # Limpiar entries inválidas
    valid = [b for b in briefs if isinstance(b, dict) and b.get('pilar') in PILARES]

    # Deduplicar por pilar (conservar el primero de cada pilar)
    seen = {}
    for b in valid:
        p = b['pilar']
        if p not in seen:
            seen[p] = b

    result = []
    for pilar in PILARES:
        if pilar in seen:
            brief = seen[pilar]
            # Completar campos faltantes con defaults
            brief.setdefault('objetivo_metrica', METRICA_DEFAULT[pilar])
            brief.setdefault('hipotesis', f'El público objetivo de "{pilar}" encontrará valor en este contenido.')
            brief.setdefault('formato', FORMATO_DEFAULT[pilar])
            brief.setdefault('canal', 'linkedin')
            brief.setdefault('fuente_clave', 'elaboración editorial')
            result.append(brief)
        else:
            # Generar brief de respaldo para el pilar faltante
            result.append(_make_fallback_brief(pilar))

    return result[:5]


def _make_fallback_brief(pilar: str) -> dict:
    """Brief de respaldo cuando Claude no entregó un pilar completo."""
    defaults = {
        'mercados': {
            'topic':     'El tipo de cambio hoy: qué deben saber empresas y personas',
            'audiencia': 'Empresas y personas que realizan operaciones en dólares',
            'formato':   'post',
            'canal':     'linkedin',
            'gancho':    '¿Cómo afecta el movimiento del dólar a tu negocio hoy?',
            'angulo':    'Dato de mercado con aplicación práctica para operaciones en divisas',
            'objetivo':  'Posicionar a Qoricash como referente de información de TC',
        },
        'educacion': {
            'topic':     'Cómo cambiar dólares sin perder dinero: 5 pasos que debes conocer',
            'audiencia': 'Personas naturales que cambian divisas por primera vez',
            'formato':   'carrusel',
            'canal':     'instagram',
            'gancho':    'Muchos pierden sin saberlo. Estos 5 pasos te protegen.',
            'angulo':    'Tutorial práctico sobre el proceso completo de cambio de divisas',
            'objetivo':  'Educar y atraer nuevos usuarios al servicio digital',
        },
        'marca': {
            'topic':     'Qoricash: cambio de divisas 100% digital desde cualquier lugar',
            'audiencia': 'Usuarios que buscan alternativa a la banca tradicional',
            'formato':   'post',
            'canal':     'linkedin',
            'gancho':    'Sin colas, sin comisiones ocultas. Así funciona Qoricash.',
            'angulo':    'Diferenciador del servicio digital frente al proceso bancario',
            'objetivo':  'Generar recordación de marca y consideración del servicio',
        },
        'comercial': {
            'topic':     'Tipo de cambio corporativo para empresas con RUC verificado',
            'audiencia': 'Empresas importadoras y exportadoras',
            'formato':   'post',
            'canal':     'linkedin',
            'gancho':    '¿Tu empresa paga proveedores en dólares? Tenemos una tasa para ti.',
            'angulo':    'Beneficio verificado: opción de TC corporativo con RUC verificado',
            'objetivo':  'Generar leads de empresas interesadas en TC corporativo',
        },
        'comunidad': {
            'topic':     'Pregunta de la comunidad: ¿cuándo es mejor momento para cambiar?',
            'audiencia': 'Comunidad general interesada en finanzas personales',
            'formato':   'post',
            'canal':     'instagram',
            'gancho':    '¿Esperas al lunes o cambias hoy? La comunidad opina.',
            'angulo':    'Contenido de interacción sobre timing del cambio de divisas',
            'objetivo':  'Generar comentarios y conversación sobre finanzas personales',
        },
    }
    base = defaults.get(pilar, {
        'topic': f'Contenido de {pilar} — Qoricash',
        'audiencia': 'Público general',
        'formato': FORMATO_DEFAULT.get(pilar, 'post'),
        'canal': 'linkedin',
        'gancho': 'Contenido de Qoricash para hoy.',
        'angulo': 'Contenido editorial de marca',
        'objetivo': 'Posicionamiento de marca',
    })
    return {
        'pilar':          pilar,
        'topic':          base['topic'],
        'audiencia':      base['audiencia'],
        'formato':        base['formato'],
        'canal':          base['canal'],
        'gancho':         base['gancho'],
        'angulo':         base['angulo'],
        'objetivo':       base['objetivo'],
        'objetivo_metrica': METRICA_DEFAULT[pilar],
        'hipotesis':      f'El público objetivo de "{pilar}" encontrará valor en este contenido.',
        'fuente_clave':   'elaboración editorial',
    }


def _fallback_briefs(inv_out: dict, brand) -> list:
    """Genera los 5 briefs de respaldo sin Claude."""
    return [_make_fallback_brief(p) for p in PILARES]
