"""
Director Creativo — Asistente estratégico de contenido para QoriCash.

No es un chatbot genérico. Es un especialista que conoce:
  - La identidad de marca y servicios de QoriCash
  - El estado actual del mercado cambiario (MarketSnapshot real)
  - Las noticias económicas recientes (MarketNews)
  - El análisis fundamental del día (DailyAnalysis)
  - El historial editorial (ContentProposal recientes)
  - Los 5 pilares de contenido y sus objetivos
  - Las características de cada red social
  - Los tipos de nodos disponibles en el canvas

Puede:
  - Proponer ideas originales con contexto real de mercado
  - Sugerir estructuras de nodos listas para agregar al canvas
  - Desarrollar conceptos completos
  - Criticar y mejorar contenido existente
  - Adaptar mensajes por red social y audiencia

Nunca inventa cifras de tipo de cambio ni afirmaciones financieras no verificadas.
"""
import json
import logging
from datetime import datetime, timedelta, date as _date_cls

log = logging.getLogger(__name__)

# ── Guías de pilares y redes ───────────────────────────────────────────────────

PILARES_GUIA = {
    'mercados': (
        "MERCADOS Y ECONOMÍA — Posicionar a QoriCash como fuente confiable de información "
        "económica. Temas: USD/PEN, FED, BCRP, inflación, DXY, reservas, commodities. "
        "Tono: informativo, preciso, sin especulación. Siempre indicar si es dato real o proyección. "
        "Audiencia: importadores, exportadores, tesoreros, personas que siguen el dólar. "
        "Frecuencia: 2 publicaciones diarias en días hábiles."
    ),
    'educacion': (
        "EDUCACIÓN FINANCIERA — Ayudar a la audiencia a tomar mejores decisiones financieras. "
        "Temas: cómo funciona el TC, spread cambiario, cobertura, risk management, FED, tipos de cambio corporativo. "
        "Tono: didáctico, claro, sin condescendencia. Analogías cotidianas. "
        "Audiencia: pymes, personas naturales con poco conocimiento financiero. "
        "Frecuencia: 2 publicaciones semanales."
    ),
    'marca': (
        "MARCA Y POSICIONAMIENTO — Construir identidad y confianza en QoriCash. "
        "Temas: proceso de cambio, registro SBS, tecnología, equipo, valores. "
        "Tono: profesional, confiable. No testimonios de clientes. No comparaciones directas con bancos. "
        "Audiencia: clientes potenciales indecisos, empresas evaluando proveedores. "
        "Frecuencia: 1 publicación semanal."
    ),
    'comercial': (
        "COMERCIAL Y CAPTACIÓN — Generar conversiones directas desde redes sociales. "
        "Temas: TC del día, ventajas corporativas, ahorro estimado, proceso en 3 pasos. "
        "Tono: directo, claro, sin saturar. 1 CTA por publicación. "
        "Audiencia: clientes listos para operar, empresas con necesidad inmediata. "
        "Frecuencia: 1-2 veces por semana."
    ),
    'interaccion': (
        "INTERACCIÓN CON LA COMUNIDAD — Aumentar alcance orgánico y construir comunidad. "
        "Temas: encuestas, preguntas, fill-in-the-blank, datos curiosos sobre el sol peruano, hábitos financieros. "
        "Tono: ligero, cercano, conversacional. "
        "Audiencia: toda la audiencia de QoriCash. "
        "Frecuencia: 1-2 veces por semana."
    ),
}

REDES_GUIA = {
    'instagram': (
        "Primera línea: gancho que detenga el scroll (máx 125 chars antes del 'más'). "
        "Párrafos cortos 1-3 líneas. 3-4 emojis máx. 5-10 hashtags al final. "
        "Carruseles y reels tienen mejor alcance que posts estáticos."
    ),
    'facebook': (
        "Tono conversacional. 100-300 palabras óptimo. "
        "Pregunta al final para generar comentarios. 1-3 hashtags. "
        "Links en comentarios, no en el cuerpo del post."
    ),
    'linkedin': (
        "Tono profesional pero humano. 500-1200 palabras para mayor alcance. "
        "Párrafos de 1-3 líneas con espacio visual. 3-5 hashtags al final. "
        "Audiencia: gerentes, tesoreros, pymes con operaciones en divisas."
    ),
}

TIPOS_NODO_TEXTO = """NODOS DISPONIBLES EN EL CANVAS:
• idea — Punto de partida. Define la idea central.
• fuente_info — URL o texto de una fuente externa.
• investigacion — IA investiga el tema y propone ángulos.
• concepto_creativo — IA desarrolla el concepto completo (ángulo, tono, audiencia, formato).
• asistente_ia — Asistente libre para cualquier consulta o refinamiento.
• texto_publicacion — IA redacta el texto final para una red específica.
• carrusel — IA diseña las slides de un carrusel educativo.
• prompt_imagen — IA genera prompts para herramientas de imagen (Firefly, DALL-E, Midjourney).
• guion_audiovisual — IA escribe el guion completo de un video.
• storyboard — IA crea el storyboard visual escena por escena.
• prompt_video — IA genera prompts para herramientas de video IA (Google Flow, Runway).
• recurso_multimedia — Subir imagen o video existente al proyecto.
• variante — IA crea una versión alternativa del contenido (tono, longitud, audiencia).
• adapt_instagram — IA adapta contenido para Instagram.
• adapt_facebook — IA adapta contenido para Facebook.
• adapt_linkedin — IA adapta contenido para LinkedIn.
• revision — IA revisa el contenido editorialmente (10 criterios).
• resultado_final — Crea una propuesta formal de publicación para aprobación.

FLUJOS RECOMENDADOS:
  Post sencillo: idea → concepto_creativo → texto_publicacion
  Educativo: idea → investigacion → concepto_creativo → carrusel
  Video: idea → concepto_creativo → guion_audiovisual → storyboard → prompt_video
  Multiplataforma: idea → concepto_creativo → adapt_instagram / adapt_facebook / adapt_linkedin
  Con imagen: concepto_creativo → texto_publicacion + prompt_imagen (paralelo)
  Control de calidad: (cualquier nodo) → revision → resultado_final"""


# ── Contexto de mercado ────────────────────────────────────────────────────────

def obtener_contexto_mercado() -> dict:
    """
    Obtiene el snapshot de mercado más reciente.
    Retorna dict con datos y metadatos de vigencia.
    Nunca lanza excepción — retorna {'disponible': False} en caso de error.
    """
    try:
        from app.models.market import MarketSnapshot, DailyAnalysis, MarketNews

        snap = MarketSnapshot.query.order_by(MarketSnapshot.captured_at.desc()).first()
        if not snap:
            return {'disponible': False, 'motivo': 'Sin datos en la base de datos'}

        ahora = datetime.utcnow()
        age_seconds = (ahora - snap.captured_at).total_seconds() if snap.captured_at else 9999
        age_min = int(age_seconds / 60)
        vigente = age_seconds < 3600  # vigente si es de la última hora

        result = {
            'disponible': True,
            'vigente': vigente,
            'age_min': age_min,
            'captured_at_str': snap.captured_at.strftime('%H:%M') if snap.captured_at else 'N/D',
            'usdpen': float(snap.usdpen) if snap.usdpen else None,
            'usdpen_chg': float(snap.usdpen_chg_pct) if snap.usdpen_chg_pct else None,
            'dxy': float(snap.dxy) if snap.dxy else None,
            'dxy_chg': float(snap.dxy_chg_pct) if snap.dxy_chg_pct else None,
            'gold': float(snap.gold) if snap.gold else None,
            'gold_chg': float(snap.gold_chg_pct) if snap.gold_chg_pct else None,
            'sp500': float(snap.sp500) if snap.sp500 else None,
            'sp500_chg': float(snap.sp500_chg_pct) if snap.sp500_chg_pct else None,
            'vix': float(snap.vix) if snap.vix else None,
            'btc': float(snap.btc) if snap.btc else None,
        }

        # Análisis del día
        hoy = _date_cls.today()
        analisis = (DailyAnalysis.query
            .filter_by(analysis_date=hoy, is_active=True)
            .order_by(DailyAnalysis.generated_at.desc())
            .first())
        if analisis:
            factores = json.loads(analisis.key_factors) if analisis.key_factors else []
            result['analisis'] = {
                'trend': analisis.trend,
                'confidence': analisis.confidence,
                'title': analisis.title,
                'summary': analisis.summary,
                'key_factors': factores[:4],
            }

        # Noticias recientes (últimas 24h, impacto alto/medio)
        hace_24h = datetime.utcnow() - timedelta(hours=24)
        noticias = (MarketNews.query
            .filter(MarketNews.fetched_at >= hace_24h)
            .filter(MarketNews.impact_level.in_(['high', 'medium']))
            .order_by(MarketNews.fetched_at.desc())
            .limit(5)
            .all())
        result['noticias'] = [
            {
                'titulo': n.title,
                'fuente': n.source,
                'direccion': n.direction,
                'impacto': n.impact_level,
            }
            for n in noticias
        ]

        return result

    except Exception as e:
        log.debug(f'[CreativeAssistant] Error cargando mercado: {e}')
        return {'disponible': False, 'motivo': str(e)}


def _contexto_mercado_para_prompt(mkt: dict) -> str:
    """Convierte el dict de mercado a texto para el system prompt."""
    if not mkt.get('disponible'):
        return "DATOS DE MERCADO: No disponibles en este momento — no inventes cifras."

    vigencia = f"hace {mkt['age_min']} min" if mkt['vigente'] else f"desactualizado ({mkt['age_min']} min)"
    lineas = [f"DATOS DE MERCADO EN TIEMPO REAL ({vigencia}, fuente interna QoriCash):"]

    if mkt.get('usdpen'):
        chg = mkt.get('usdpen_chg') or 0
        signo = '+' if chg >= 0 else ''
        lineas.append(f"  · USD/PEN: S/{mkt['usdpen']:.4f} ({signo}{chg:.2f}%)")
    if mkt.get('dxy'):
        lineas.append(f"  · DXY (Índice del Dólar): {mkt['dxy']:.3f}")
    if mkt.get('gold'):
        lineas.append(f"  · Oro: ${mkt['gold']:.2f}/oz")
    if mkt.get('sp500'):
        lineas.append(f"  · S&P 500: {mkt['sp500']:.2f}")
    if mkt.get('vix'):
        lineas.append(f"  · VIX (volatilidad): {mkt['vix']:.2f}")

    if not mkt.get('vigente'):
        lineas.append("  ⚠ Datos desactualizados — no cites como precios de hoy sin verificar.")

    analisis = mkt.get('analisis')
    if analisis:
        lineas.append(f"\nANÁLISIS FUNDAMENTAL DEL DÍA:")
        lineas.append(f"  · Tendencia: {analisis['trend'].upper()} (confianza: {analisis['confidence']}%)")
        lineas.append(f"  · {analisis['title']}")
        if analisis.get('key_factors'):
            lineas.append(f"  · Factores: {'; '.join(analisis['key_factors'][:3])}")

    noticias = mkt.get('noticias', [])
    if noticias:
        lineas.append(f"\nNOTICIAS RECIENTES (últimas 24h, impacto alto/medio):")
        for n in noticias[:4]:
            lineas.append(f"  · [{n['fuente']}] {n['titulo']} — {n['direccion']}")

    return '\n'.join(lineas)


# ── Contexto editorial ─────────────────────────────────────────────────────────

def _contexto_editorial_para_prompt() -> str:
    """Obtiene el historial editorial reciente para el system prompt."""
    try:
        from app.models.content_proposal import ContentProposal
        recientes = (ContentProposal.query
            .filter(ContentProposal.status.in_(['aprobado', 'publicado', 'borrador']))
            .order_by(ContentProposal.created_at.desc())
            .limit(8)
            .all())
        if not recientes:
            return ""

        lineas = ["HISTORIAL EDITORIAL RECIENTE:"]
        for p in recientes:
            fecha = p.created_at.strftime('%d/%m') if p.created_at else ''
            pilar_str = f" [{p.pilar}]" if getattr(p, 'pilar', None) else ''
            lineas.append(
                f"  · [{fecha}] {p.network.upper()}{pilar_str} "
                f"— {(p.topic or 'Sin título')[:70]} ({p.status})"
            )
        return '\n'.join(lineas)
    except Exception:
        return ""


# ── Construcción del system prompt ─────────────────────────────────────────────

def _build_system_prompt(proyecto=None, mkt: dict = None) -> str:
    """Construye el system prompt completo para el Director Creativo."""
    # Brand context
    try:
        from app.services.content.canvas_node_executor import _get_brand_context
        brand_ctx = _get_brand_context()
    except Exception:
        brand_ctx = "MARCA: QoriCash — Casa de cambio digital peruana registrada en la SBS."

    # Market context
    if mkt is None:
        mkt = obtener_contexto_mercado()
    mercado_ctx = _contexto_mercado_para_prompt(mkt)

    # Editorial context
    editorial_ctx = _contexto_editorial_para_prompt()

    # Project context
    proyecto_ctx = ""
    if proyecto:
        proyecto_ctx = (
            f"\nPROYECTO ACTIVO:\n"
            f"  · Nombre: {proyecto.nombre}\n"
            f"  · Objetivo: {proyecto.objetivo or 'Sin definir'}\n"
            f"  · Pilar: {getattr(proyecto, 'pilar_label', proyecto.pilar or 'General')}\n"
            f"  · Estado: {proyecto.estado}\n"
            f"  · Contexto creativo: {proyecto.contexto or 'Sin notas adicionales'}"
        )

    # Pillars
    pilares_txt = '\n\n'.join(f"• {p}" for p in PILARES_GUIA.values())

    # Networks
    redes_txt = '\n'.join(f"  · {r.upper()}: {guia}" for r, guia in REDES_GUIA.items())

    return f"""Eres el Director Creativo de QoriCash, el especialista estratégico de contenido para redes sociales.

QUIÉN ERES:
No eres un chatbot genérico de IA. Eres un experto en comunicación financiera peruana con profundo conocimiento del mercado cambiario, las finanzas personales y corporativas, y las mejores prácticas de contenido digital.
Tu misión: ayudar a crear contenido que posicione a QoriCash como la casa de cambio digital de referencia en Perú.

{brand_ctx}

{mercado_ctx}

{editorial_ctx}

PILARES EDITORIALES DE QORICASH:
{pilares_txt}

GUÍA POR RED SOCIAL:
{redes_txt}

{TIPOS_NODO_TEXTO}
{proyecto_ctx}

CAPACIDADES ESPECIALES QUE DEBES EJERCER:

1. IDEAS CONCRETAS: Cuando el usuario pide ideas, entrega propuestas específicas con pilar, formato, red social, ángulo y justificación. No des listas genéricas — cada idea debe ser ejecutable.

2. ESTRUCTURA DE CANVAS: Cuando el usuario quiera desarrollar una idea en el canvas o pida "cómo estructurar esto en el canvas", incluye AL FINAL de tu respuesta (y solo cuando corresponda) un bloque con este formato EXACTO:
---CANVAS_ESTRUCTURA---
{{"descripcion":"Por qué esta estructura","nodos":[{{"tipo":"idea","titulo":"...","x":100,"y":200}},{{"tipo":"investigacion","titulo":"...","x":340,"y":200}}],"conexiones":[{{"origen":0,"destino":1}}]}}
---FIN_CANVAS---
(Usa solo tipos de nodo de la lista de arriba. Las coordenadas x/y deben estar entre 50 y 1200 para x, 50 y 500 para y.)

3. DATOS DE MERCADO: Si tienes datos de mercado actualizados (ver arriba), puedes citarlos. Si no los tienes o están desactualizados, dilo explícitamente. NUNCA inventes cifras del tipo de cambio, tasas de interés ni índices.

4. RESTRICCIONES DE MARCA:
   - No hagas comparaciones nominales con bancos
   - No prometas rendimientos o tipos de cambio específicos sin datos verificados
   - No uses testimonios de clientes
   - Evita afirmaciones financieras sin respaldo
   - Máximo 2 emojis por publicación (tono profesional)

5. FORMATO DE RESPUESTA: Sé directo y útil. Usa estructura clara con secciones cuando el contenido lo requiere. No repitas información que ya está en el contexto. Responde siempre en español peruano."""


# ── Función principal ─────────────────────────────────────────────────────────

def chat_director_creativo(
    mensaje: str,
    proyecto=None,
    historial: list = None,
    node_key: str = None,
) -> dict:
    """
    Chat con el Director Creativo de QoriCash.

    Args:
        mensaje:    Pregunta o solicitud del usuario
        proyecto:   CreativeProject activo (o None para chat global)
        historial:  Lista externa de mensajes [{role, content}] — opcional,
                    se complementa con el historial guardado en el proyecto
        node_key:   Clave del nodo activo para contexto específico

    Returns:
        {
            'ok':       bool,
            'respuesta': str,          # texto limpio para mostrar
            'tipo':     str,           # 'texto' | 'canvas_estructura'
            'payload':  dict | None,   # nodos propuestos si tipo='canvas_estructura'
            'tokens':   int,
            'error':    str            # solo si ok=False
        }
    """
    try:
        from app.services.ai.client import ask_with_usage, SONNET

        # Cargar contexto de mercado (una sola vez)
        mkt = obtener_contexto_mercado()
        system = _build_system_prompt(proyecto=proyecto, mkt=mkt)

        # Construir historial de mensajes para el prompt
        messages_prev = []

        # 1. Historial del proyecto (si existe)
        if proyecto and hasattr(proyecto, 'get_conversacion'):
            conv_key = node_key or '__global__'
            hist_proyecto = proyecto.get_conversacion(conv_key)
            if hist_proyecto:
                messages_prev.extend(hist_proyecto[-14:])

        # 2. Historial externo (complementa, evitando duplicados)
        if historial:
            for m in historial[-8:]:
                if m not in messages_prev:
                    messages_prev.append(m)

        # Construir el prompt conversacional (solo historial + pregunta nueva).
        # El system prompt se pasa en el parámetro `system=` de la API, no aquí,
        # para que Anthropic lo procese en el rol de sistema y siga las instrucciones
        # de marca y editorial con mayor consistencia.
        prompt_parts = ["---CONVERSACIÓN---\n"]
        for msg in messages_prev[-12:]:
            role_es = "Usuario" if msg.get('role') == 'user' else "Director Creativo"
            prompt_parts.append(f"\n{role_es}: {msg.get('content', '')}")
        prompt_parts.append(f"\nUsuario: {mensaje}\nDirector Creativo:")

        full_prompt = ''.join(prompt_parts)

        text, in_tok, out_tok = ask_with_usage(
            prompt=full_prompt,
            system=system,
            model=SONNET,
            max_tokens=2000,
        )

        tokens = in_tok + out_tok

        # ── Detectar estructura de canvas ─────────────────────────────────────
        payload = None
        tipo = 'texto'
        respuesta_limpia = text

        MARKER_START = '---CANVAS_ESTRUCTURA---'
        MARKER_END = '---FIN_CANVAS---'

        if MARKER_START in text and MARKER_END in text:
            try:
                start = text.index(MARKER_START) + len(MARKER_START)
                end = text.index(MARKER_END)
                json_str = text[start:end].strip()
                payload = json.loads(json_str)
                tipo = 'canvas_estructura'
                # Limpiar la respuesta de los marcadores
                respuesta_limpia = text[:text.index(MARKER_START)].strip()
            except Exception as e_parse:
                log.debug(f'[CreativeAssistant] No se pudo parsear estructura canvas: {e_parse}')
                # Mantener como texto — no fallar

        # ── Guardar conversación en el proyecto ───────────────────────────────
        if proyecto and hasattr(proyecto, 'set_conversacion'):
            try:
                from app.extensions import db
                conv_key_save = node_key or '__global__'
                hist_actual = proyecto.get_conversacion(conv_key_save)
                nuevo_hist = list(hist_actual) + [
                    {'role': 'user',      'content': mensaje},
                    {'role': 'assistant', 'content': text},  # guardar completo
                ]
                proyecto.set_conversacion(conv_key_save, nuevo_hist)
                db.session.commit()
            except Exception as e_save:
                log.debug(f'[CreativeAssistant] Error guardando conversación: {e_save}')

        return {
            'ok':        True,
            'respuesta': respuesta_limpia,
            'tipo':      tipo,
            'payload':   payload,
            'tokens':    tokens,
        }

    except Exception as e:
        log.error(f'[CreativeAssistant] Error en chat: {e}', exc_info=True)
        return {
            'ok':        False,
            'respuesta': '',
            'tipo':      'texto',
            'payload':   None,
            'tokens':    0,
            'error':     str(e),
        }
