"""
Motor de ideas creativas diarias para el Estudio Creativo de QoriCash.

Genera propuestas de contenido distribuidas entre los 5 pilares estratégicos,
enriquecidas con datos de mercado reales (MarketSnapshot, DailyAnalysis, MarketNews)
cuando están disponibles.

No ejecuta automaticamente — se llama desde la vista del Estudio Creativo
o bajo demanda via API.
"""
import json
import logging
from datetime import date, datetime, timedelta

log = logging.getLogger(__name__)

# ── Pilares y distribución diaria ────────────────────────────────────────────

PILARES = {
    'mercados':    'Mercados y economía',
    'educacion':   'Educación financiera',
    'marca':       'Marca y posicionamiento',
    'comercial':   'Comercial y captación',
    'interaccion': 'Interacción con la comunidad',
}

# Distribución por defecto: 7 ideas balanceadas
DISTRIBUCION_DIARIA = [
    'mercados', 'mercados',
    'educacion', 'educacion',
    'marca',
    'comercial',
    'interaccion',
]

# ── Banco de ideas curadas por pilar ─────────────────────────────────────────

_IDEAS_BASE = {
    'mercados': [
        {
            'titulo': 'Movimiento del dólar hoy',
            'descripcion': 'Explicar brevemente por qué subió o bajó el dólar hoy, en términos que cualquier empresario o persona natural pueda entender.',
            'objetivo': 'Posicionar a QoriCash como fuente de información confiable sobre el mercado cambiario peruano.',
            'publico': 'Importadores, exportadores y personas naturales que realizan operaciones con dólares.',
            'angulo': 'Dato relevante del día + contexto breve + implicancia para empresas peruanas.',
            'formatos': ['post_instagram', 'carrusel_instagram', 'post_linkedin'],
            'redes': ['instagram', 'linkedin'],
            'valor': 'Genera confianza y demuestra que QoriCash está al tanto del mercado en tiempo real.',
        },
        {
            'titulo': 'Dato económico de la semana',
            'descripcion': 'Un indicador económico relevante (inflación, decisión de la FED, reservas internacionales, etc.) explicado de forma accesible.',
            'objetivo': 'Educar a la audiencia sobre economía global y su relación con el tipo de cambio.',
            'publico': 'Empresas con operaciones en divisas y personas interesadas en finanzas.',
            'angulo': 'Qué significa este dato para el dólar en Perú y cómo afecta a nuestros clientes.',
            'formatos': ['post_linkedin', 'carrusel_instagram'],
            'redes': ['linkedin', 'instagram'],
            'valor': 'Demuestra conocimiento técnico y construye autoridad en el mercado cambiario.',
        },
        {
            'titulo': 'Contexto macro: semana financiera',
            'descripcion': 'Resumen de los principales eventos financieros de la semana y su impacto en el tipo de cambio sol/dólar.',
            'objetivo': 'Ofrecer un panorama económico semanal que ayude a los clientes a tomar mejores decisiones.',
            'publico': 'Tesoreros, gerentes financieros y empresas que operan con divisas.',
            'angulo': 'Análisis profesional con datos verificados, sin especulación.',
            'formatos': ['post_linkedin', 'post_facebook'],
            'redes': ['linkedin', 'facebook'],
            'valor': 'Posiciona a QoriCash como asesor financiero más que simple casa de cambio.',
        },
        {
            'titulo': 'Impacto del DXY en el sol peruano',
            'descripcion': 'Explicar qué es el índice del dólar (DXY) y por qué su movimiento afecta el tipo de cambio sol/dólar.',
            'objetivo': 'Educar sobre indicadores avanzados que influyen en el TC.',
            'publico': 'Personas interesadas en entender los factores detrás del tipo de cambio.',
            'angulo': 'Correlación visual: cuando el DXY sube, ¿qué pasa con el PEN?',
            'formatos': ['carrusel_instagram', 'post_linkedin'],
            'redes': ['instagram', 'linkedin'],
            'valor': 'Contenido diferenciador que demuestra análisis profundo.',
        },
    ],
    'educacion': [
        {
            'titulo': '¿Por qué el dólar tiene diferente precio en cada lugar?',
            'descripcion': 'Explicar de forma simple por qué el tipo de cambio varía entre bancos, casas de cambio y el mercado informal.',
            'objetivo': 'Educar sobre el spread cambiario y posicionar la transparencia de QoriCash.',
            'publico': 'Personas naturales y pequeñas empresas que no entienden las diferencias de precio.',
            'angulo': 'Comparativa didáctica: banco vs casa de cambio vs mercado paralelo.',
            'formatos': ['carrusel_instagram', 'reel'],
            'redes': ['instagram', 'facebook'],
            'valor': 'Ayuda a los seguidores a tomar mejores decisiones y genera confianza en QoriCash.',
        },
        {
            'titulo': 'Tip de ahorro: cambia tus dólares al mejor momento',
            'descripcion': 'Consejos prácticos y verificables sobre cuándo y cómo cambiar divisas para obtener un mejor tipo de cambio.',
            'objetivo': 'Ofrecer valor práctico que posicione a QoriCash como aliado financiero de sus clientes.',
            'publico': 'Personas naturales, viajeros y pequeñas empresas.',
            'angulo': 'Consejo concreto + explicación del por qué + cómo aplicarlo con QoriCash.',
            'formatos': ['post_instagram', 'historia_instagram', 'post_facebook'],
            'redes': ['instagram', 'facebook'],
            'valor': 'Contenido útil y compartible que genera recordación de marca.',
        },
        {
            'titulo': 'Cómo funciona el tipo de cambio corporativo',
            'descripcion': 'Explicar qué es el TC corporativo, quién puede acceder a él y cómo beneficia a las empresas.',
            'objetivo': 'Captar la atención de empresas con RUC que no conocen esta opción.',
            'publico': 'Gerentes financieros, tesoreros y dueños de empresas importadoras/exportadoras.',
            'angulo': 'Comparativa directa entre TC retail vs TC corporativo con ejemplo numérico educativo.',
            'formatos': ['post_linkedin', 'carrusel_instagram'],
            'redes': ['linkedin', 'instagram'],
            'valor': 'Genera leads calificados B2B y posiciona la propuesta de valor corporativa.',
        },
        {
            'titulo': '¿Qué es la FED y por qué nos afecta?',
            'descripcion': 'Explicar de forma accesible qué es la Reserva Federal de EE.UU., cómo sus decisiones afectan el dólar y qué significa para el Perú.',
            'objetivo': 'Educar sobre economía global en términos que cualquier persona pueda comprender.',
            'publico': 'Audiencia general interesada en entender las noticias económicas.',
            'angulo': 'Narrativa sencilla: qué es → qué hace → por qué importa en Perú → qué significa para tu cambio.',
            'formatos': ['carrusel_instagram', 'reel'],
            'redes': ['instagram', 'youtube'],
            'valor': 'Contenido educativo de alto impacto que genera compartidos y recordación de marca.',
        },
        {
            'titulo': 'Inflación y tipo de cambio: ¿cómo se relacionan?',
            'descripcion': 'Explicar la relación entre la inflación peruana, la inflación americana y el tipo de cambio sol/dólar.',
            'objetivo': 'Desmitificar conceptos económicos complejos para la audiencia.',
            'publico': 'Pymes, importadores y personas con ahorros en dólares.',
            'angulo': 'Ejemplo numérico simple: si la inflación sube, ¿el dólar también?',
            'formatos': ['carrusel_instagram', 'post_linkedin'],
            'redes': ['instagram', 'linkedin'],
            'valor': 'Demuestra expertise y genera recordación de QoriCash como fuente educativa.',
        },
    ],
    'marca': [
        {
            'titulo': 'QoriCash: confianza respaldada por la SBS',
            'descripcion': 'Comunicar la solidez y seguridad de QoriCash destacando su registro en el padrón de casas de cambio de la SBS.',
            'objetivo': 'Generar confianza en clientes potenciales que dudan sobre la seguridad de las casas de cambio digitales.',
            'publico': 'Personas y empresas que realizan su primera operación de cambio digital.',
            'angulo': 'No testimonial ni comparativo. Datos verificables + tono profesional.',
            'formatos': ['post_instagram', 'post_linkedin', 'historia_instagram'],
            'redes': ['instagram', 'linkedin'],
            'valor': 'Elimina una barrera de entrada crítica: la desconfianza hacia casas de cambio no tradicionales.',
        },
        {
            'titulo': 'El proceso de QoriCash en 3 pasos',
            'descripcion': 'Mostrar de forma visual y clara cómo es la experiencia de cambiar divisas con QoriCash: cotización, transferencia, recepción.',
            'objetivo': 'Reducir la fricción de nuevos clientes al hacer visible la simplicidad del proceso.',
            'publico': 'Personas que nunca han usado una casa de cambio digital.',
            'angulo': 'Visual clean, proceso minimalista, enfoque en seguridad y velocidad.',
            'formatos': ['carrusel_instagram', 'reel', 'video_institucional'],
            'redes': ['instagram', 'facebook'],
            'valor': 'Convierte la curiosidad en acción al demostrar cuán simple es el proceso.',
        },
        {
            'titulo': 'Concepto visual de QoriCash',
            'descripcion': 'Pieza visual que representa los valores de QoriCash: precisión, agilidad, confianza y tecnología aplicada al mercado cambiario.',
            'objetivo': 'Construir identidad visual de marca sin contenido comercial directo.',
            'publico': 'Audiencia general — refuerza la presencia de marca.',
            'angulo': 'Cinematográfico, sin texto en la imagen, solo la esencia de la marca.',
            'formatos': ['imagen_conceptual', 'reel', 'historia_instagram'],
            'redes': ['instagram', 'facebook'],
            'valor': 'Genera reconocimiento de marca y diferenciación visual en el feed.',
        },
    ],
    'comercial': [
        {
            'titulo': 'Cotiza tu tipo de cambio ahora',
            'descripcion': 'Llamado a la acción directo para personas y empresas que necesitan cambiar divisas hoy.',
            'objetivo': 'Generar conversiones directas desde redes sociales hacia qoricash.pe o WhatsApp.',
            'publico': 'Personas y empresas con necesidad de cambio inmediata.',
            'angulo': 'TC del día + CTA claro + proceso en 3 pasos. Sin saturar con información.',
            'formatos': ['post_instagram', 'historia_instagram', 'post_facebook'],
            'redes': ['instagram', 'facebook'],
            'valor': 'Conversión directa. Alto ROI en temporadas de movimiento cambiario.',
        },
        {
            'titulo': 'Empresas: más USD, menos costos',
            'descripcion': 'Propuesta de valor específica para empresas que operan con divisas regularmente y buscan optimizar sus costos de cambio.',
            'objetivo': 'Captar leads B2B y posicionar el TC corporativo de QoriCash.',
            'publico': 'CFOs, tesoreros y dueños de empresas importadoras, exportadoras y de servicios internacionales.',
            'angulo': 'Propuesta de ahorro mensual estimado. Sin comparaciones nominales con bancos.',
            'formatos': ['post_linkedin', 'carrusel_linkedin'],
            'redes': ['linkedin'],
            'valor': 'Leads de mayor calidad y ticket promedio más alto.',
        },
        {
            'titulo': 'Fin de mes: optimiza tu cierre cambiario',
            'descripcion': 'Contenido dirigido a empresas con operaciones en divisas que realizan cierres contables mensuales.',
            'objetivo': 'Captar empresas que buscan mejorar su tipo de cambio en el cierre de mes.',
            'publico': 'Contadores, tesoreros y gerentes financieros de pymes.',
            'angulo': 'Propuesta práctica: cuánto pueden ahorrar mejorando su TC en el cierre mensual.',
            'formatos': ['post_linkedin', 'post_facebook'],
            'redes': ['linkedin', 'facebook'],
            'valor': 'Alta relevancia al final de cada mes. Contenido de alto valor para B2B.',
        },
    ],
    'interaccion': [
        {
            'titulo': '¿A qué hora cambias tus dólares?',
            'descripcion': 'Pregunta a la comunidad sobre sus hábitos de cambio para generar conversación y datos de comportamiento.',
            'objetivo': 'Aumentar el alcance orgánico a través de respuestas, compartidos y guardados.',
            'publico': 'Toda la audiencia de QoriCash.',
            'angulo': 'Pregunta simple + 3-4 opciones de respuesta en la historia o formato encuesta.',
            'formatos': ['historia_instagram', 'encuesta_instagram'],
            'redes': ['instagram'],
            'valor': 'Genera datos de audiencia, aumenta alcance orgánico y humaniza la marca.',
        },
        {
            'titulo': 'Fill in the blank: Cuando el dólar sube...',
            'descripcion': 'Publicación interactiva donde los seguidores completan la frase según su experiencia.',
            'objetivo': 'Generar comentarios, aumentar el engagement y crear comunidad alrededor del tema cambiario.',
            'publico': 'Toda la audiencia — especialmente personas que siguen el dólar cotidianamente.',
            'angulo': 'Ligero, divertido pero con contexto financiero relevante.',
            'formatos': ['post_instagram', 'historia_instagram'],
            'redes': ['instagram', 'facebook'],
            'valor': 'Alto engagement orgánico sin costo adicional. Genera algoritmo favorable.',
        },
        {
            'titulo': '¿Sabías esto sobre el sol peruano?',
            'descripcion': 'Dato curioso o poco conocido sobre la historia, fortaleza o comportamiento del sol peruano.',
            'objetivo': 'Sorprender positivamente a la audiencia y generar compartidos.',
            'publico': 'Audiencia general interesada en Perú y finanzas.',
            'angulo': 'Dato verificado + contexto en 2-3 líneas. Tono cercano y accesible.',
            'formatos': ['post_instagram', 'historia_instagram'],
            'redes': ['instagram', 'facebook'],
            'valor': 'Contenido fácilmente compartible que amplía el alcance orgánico de la cuenta.',
        },
        {
            'titulo': 'Mini-quiz: ¿Cuánto sabes de tipo de cambio?',
            'descripcion': '3 preguntas sencillas sobre el dólar y el mercado cambiario para generar participación.',
            'objetivo': 'Aumentar el engagement y posicionar a QoriCash como fuente educativa.',
            'publico': 'Audiencia general curiosa sobre finanzas.',
            'angulo': 'Pregunta + 3 opciones + revelar respuesta al día siguiente.',
            'formatos': ['historia_instagram', 'encuesta_instagram'],
            'redes': ['instagram'],
            'valor': 'Alto engagement en historias. Genera expectativa para el día siguiente.',
        },
    ],
}


# ── Funciones principales ─────────────────────────────────────────────────────

def generar_ideas_del_dia(
    n_por_pilar: dict = None,
    tema_libre: str = None,
    pilar_filtro: str = None,
    red_filtro: str = None,
) -> list[dict]:
    """
    Genera ideas creativas para el día.

    Args:
        n_por_pilar:  dict opcional {pilar: n_ideas}. Por defecto usa DISTRIBUCION_DIARIA.
        tema_libre:   si se provee, genera ideas sobre ese tema específico via IA.
        pilar_filtro: si se provee, filtra solo ideas de ese pilar.
        red_filtro:   si se provee, filtra ideas que incluyan esa red social.

    Returns:
        Lista de dicts con la estructura de cada idea.
    """
    # Si se pide un tema libre, usar IA con contexto de mercado
    if tema_libre:
        return _generar_ideas_ia_enriquecidas(tema_libre)

    # Ideas base curadas + enriquecimiento contextual
    ideas = []
    _conteo = {}
    for pilar in DISTRIBUCION_DIARIA:
        _conteo[pilar] = _conteo.get(pilar, 0) + 1

    if n_por_pilar:
        _conteo = n_por_pilar

    hoy = date.today()
    for pilar, n in _conteo.items():
        banco = _IDEAS_BASE.get(pilar, [])
        offset = hoy.toordinal() % max(len(banco), 1)
        for i in range(n):
            idx = (offset + i) % len(banco) if banco else 0
            if banco:
                idea = dict(banco[idx])
                idea['pilar'] = pilar
                idea['pilar_label'] = PILARES[pilar]
                idea['id'] = f'{pilar}_{hoy.isoformat()}_{i}'
                ideas.append(idea)

    # Enriquecer con datos de mercado reales
    ideas = _enriquecer_con_mercado(ideas)

    # Aplicar filtros si se piden
    if pilar_filtro:
        ideas = [i for i in ideas if i.get('pilar') == pilar_filtro]
    if red_filtro:
        ideas = [i for i in ideas if red_filtro in (i.get('redes') or [])]

    return ideas


def generar_ideas_por_pilar(pilar: str, n: int = 3) -> list[dict]:
    """
    Genera n ideas curadas para un pilar específico.

    Args:
        pilar: uno de los 5 pilares (mercados, educacion, marca, comercial, interaccion)
        n: número de ideas a generar

    Returns:
        Lista de dicts de ideas
    """
    if pilar not in PILARES:
        return []

    banco = _IDEAS_BASE.get(pilar, [])
    if not banco:
        return []

    hoy = date.today()
    offset = hoy.toordinal() % max(len(banco), 1)
    ideas = []
    for i in range(min(n, len(banco))):
        idx = (offset + i) % len(banco)
        idea = dict(banco[idx])
        idea['pilar'] = pilar
        idea['pilar_label'] = PILARES[pilar]
        idea['id'] = f'{pilar}_{hoy.isoformat()}_{i}'
        ideas.append(idea)

    return _enriquecer_con_mercado(ideas)


def generar_ideas_por_red(red_social: str, n: int = 5) -> list[dict]:
    """
    Genera ideas optimizadas para una red social específica.

    Args:
        red_social: 'instagram', 'facebook', 'linkedin'
        n: número de ideas

    Returns:
        Lista de dicts de ideas que incluyen esa red
    """
    todas = generar_ideas_del_dia()
    filtradas = [i for i in todas if red_social in (i.get('redes') or [])]

    if not filtradas:
        return todas[:n]

    # Priorizar las más relevantes para la red
    # LinkedIn: priorizar mercados y educacion
    # Instagram: priorizar educacion, interaccion
    # Facebook: priorizar interaccion, comercial
    orden_red = {
        'linkedin':  ['mercados', 'educacion', 'comercial', 'marca', 'interaccion'],
        'instagram': ['educacion', 'interaccion', 'mercados', 'marca', 'comercial'],
        'facebook':  ['interaccion', 'comercial', 'educacion', 'mercados', 'marca'],
    }
    orden = orden_red.get(red_social, [])
    if orden:
        filtradas.sort(key=lambda x: orden.index(x.get('pilar', '')) if x.get('pilar') in orden else 99)

    return filtradas[:n]


# ── Enriquecimiento con datos de mercado ──────────────────────────────────────

def _enriquecer_con_mercado(ideas: list[dict]) -> list[dict]:
    """
    Enriquece las ideas del pilar 'mercados' con datos reales del módulo de mercado.
    No falla si no hay datos — devuelve ideas originales sin modificar.
    """
    try:
        from app.models.market import MarketSnapshot, DailyAnalysis

        snap = MarketSnapshot.query.order_by(MarketSnapshot.captured_at.desc()).first()
        if not snap:
            return ideas

        # Verificar vigencia (máximo 2 horas)
        from datetime import timezone
        ahora = datetime.utcnow()
        age_min = (ahora - snap.captured_at).total_seconds() / 60 if snap.captured_at else 9999
        if age_min > 120:
            return ideas  # Datos muy desactualizados, no enriquecer

        tc = float(snap.usdpen) if snap.usdpen else None
        tc_chg = float(snap.usdpen_chg_pct) if snap.usdpen_chg_pct else None

        # Análisis del día para enriquecimiento
        analisis = None
        try:
            hoy = date.today()
            analisis = (DailyAnalysis.query
                .filter_by(analysis_date=hoy, is_active=True)
                .order_by(DailyAnalysis.generated_at.desc())
                .first())
        except Exception:
            pass

        for idea in ideas:
            if idea.get('pilar') == 'mercados' and tc:
                signo = '+' if (tc_chg or 0) >= 0 else ''
                chg_str = f" ({signo}{tc_chg:.2f}%)" if tc_chg is not None else ''
                idea['contexto_mercado'] = f'TC actual: S/{tc:.4f}{chg_str}'
                idea['fuente_mercado'] = 'MarketSnapshot — QoriCash'
                idea['data_vigente'] = True

                # Enriquecer el angulo con tendencia del día si disponible
                if analisis:
                    tendencia_txt = {
                        'alza': 'El dólar sube hoy',
                        'baja': 'El dólar baja hoy',
                        'estable': 'El dólar se mantiene estable hoy',
                    }.get(analisis.trend, '')
                    if tendencia_txt and 'angulo' in idea:
                        idea['angulo_sugerido'] = (
                            f"{tendencia_txt} ({analisis.confidence}% confianza). "
                            f"{analisis.title or ''}"
                        )

    except Exception as e:
        log.debug(f'[IdeasDiarias] Error enriqueciendo con mercado: {e}')

    return ideas


# ── Ideas via IA ──────────────────────────────────────────────────────────────

def _generar_ideas_ia_enriquecidas(tema: str, n: int = 5) -> list[dict]:
    """
    Genera ideas sobre un tema específico usando el Director Creativo IA.
    Incluye contexto de mercado real cuando disponible.
    """
    try:
        from app.services.ai.client import ask_json, SONNET
        from app.models.content_pipeline import BrandConfig

        # Contexto de marca
        try:
            brand = BrandConfig.get_current()
            beneficios = '\n'.join(f'- {b}' for b in brand.benefits_list[:5])
            tono = brand.tone_guide or 'Profesional, cercano, en español peruano'
        except Exception:
            beneficios = '- Casa de cambio digital\n- Registro SBS\n- Mejores tasas'
            tono = 'Profesional, cercano, en español peruano'

        # Contexto de mercado real
        mkt_ctx = ''
        try:
            from app.services.content.creative_assistant import obtener_contexto_mercado, _contexto_mercado_para_prompt
            mkt = obtener_contexto_mercado()
            if mkt.get('disponible'):
                mkt_ctx = f"\n\n{_contexto_mercado_para_prompt(mkt)}"
        except Exception:
            pass

        prompt = f"""Eres el director creativo de QoriCash, una casa de cambio digital peruana.

CONTEXTO DE MARCA:
- Beneficios verificados: {beneficios}
- Tono: {tono}
{mkt_ctx}

SOLICITUD: Genera {n} ideas de contenido creativo sobre el tema: "{tema}"

Distribuye entre estos pilares si el tema lo permite:
- mercados (noticias económicas, tipo de cambio)
- educacion (tips financieros, explicaciones)
- marca (posicionamiento QoriCash)
- comercial (captación de clientes)
- interaccion (engagement con la comunidad)

Formato JSON (array):
[
  {{
    "titulo": "Título atractivo",
    "descripcion": "Descripción clara de qué trata la publicación",
    "objetivo": "Qué se quiere lograr",
    "publico": "A quién va dirigido",
    "angulo": "Enfoque diferenciador",
    "formatos": ["post_instagram", "carrusel_instagram"],
    "redes": ["instagram", "linkedin"],
    "valor": "Por qué esta idea es valiosa para la audiencia",
    "pilar": "mercados"
  }}
]

Solo responde con el JSON, sin texto adicional."""

        hoy = date.today().isoformat()
        ideas = ask_json(prompt, model=SONNET, max_tokens=2000)

        if not isinstance(ideas, list):
            ideas = [ideas] if isinstance(ideas, dict) else []

        for i, idea in enumerate(ideas):
            pilar = idea.get('pilar', 'marca')
            idea['pilar_label'] = PILARES.get(pilar, pilar)
            idea['id'] = f'ia_{hoy}_{i}'
            idea.setdefault('pilar', 'marca')

        return ideas

    except Exception as e:
        log.warning(f'[IdeasDiarias] Error generando via IA: {e}')
        return []
