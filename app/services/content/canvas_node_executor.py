"""
Canvas Node Executor — Estudio Creativo QoriCash.

Recibe un nodo del canvas (tipo + datos de inputs) y lo ejecuta
usando los agentes existentes o el cliente IA directamente.

Principios:
  - Cada nodo se ejecuta individualmente (no en cascada automática).
  - Los resultados previos se conservan (ver CreativeProject.add_resultado_historico).
  - Las llamadas IA usan ask_with_usage() del cliente compartido (evita conflicto eventlet/httpx).
  - No se ejecuta automaticamente nada sin acción explícita del usuario.
  - El contexto de marca (BrandConfig) se inyecta en todas las llamadas IA.
  - Los nodos de pilar 'mercados' reciben contexto real de MarketSnapshot cuando disponible.
"""
import json
import logging
from typing import Any

log = logging.getLogger(__name__)

# ── Tipos de nodo ─────────────────────────────────────────────────────────────

TIPOS_NODO = {
    'idea':                'Idea creativa',
    'fuente_info':         'Fuente de información',
    'investigacion':       'Investigación de actualidad',
    'concepto_creativo':   'Concepto creativo',
    'direccion_artistica': 'Dirección artística',
    'asistente_ia':        'Asistente IA',
    'texto_publicacion':   'Texto de publicación',
    'carrusel':            'Carrusel educativo',
    'prompt_imagen':       'Prompt de imagen',
    'guion_audiovisual':   'Guion audiovisual',
    'storyboard':          'Storyboard',
    'prompt_video':        'Prompt de video (Google Flow)',
    'recurso_multimedia':  'Recurso multimedia',
    'variante':            'Variante de contenido',
    'adapt_instagram':     'Adaptación para Instagram',
    'adapt_facebook':      'Adaptación para Facebook',
    'adapt_linkedin':      'Adaptación para LinkedIn',
    'revision':            'Revisión editorial',
    'resultado_final':     'Resultado final',
}

# Nodos que requieren llamada IA
_NODOS_IA = {
    'investigacion', 'concepto_creativo', 'direccion_artistica', 'asistente_ia',
    'texto_publicacion', 'carrusel', 'prompt_imagen', 'guion_audiovisual',
    'storyboard', 'prompt_video', 'variante', 'adapt_instagram', 'adapt_facebook',
    'adapt_linkedin', 'revision',
}

# Nodos que solo almacenan datos del usuario
_NODOS_DATOS = {'idea', 'fuente_info', 'recurso_multimedia'}

# Nodo terminal
_NODO_TERMINAL = 'resultado_final'


# ── Executor principal ────────────────────────────────────────────────────────

def ejecutar_nodo(
    proyecto_id: int,
    node_key: str,
    node_type: str,
    node_data: dict,
    input_context: dict,
    instruccion_adicional: str = '',
) -> dict:
    """
    Ejecuta un nodo del canvas y retorna el resultado.

    Args:
        proyecto_id: ID del CreativeProject
        node_key: Clave única del nodo en el canvas (Drawflow ID)
        node_type: Tipo de nodo (ver TIPOS_NODO)
        node_data: Datos actuales del nodo (contenido previo, configuración)
        input_context: Contexto recopilado de los nodos conectados como inputs
        instruccion_adicional: Instrucción extra del usuario para esta ejecución

    Returns:
        {
            'ok': bool,
            'resultado': str | dict,  # contenido generado
            'tipo': str,              # tipo de nodo ejecutado
            'tokens_usados': int,
            'error': str,             # si ok=False
        }
    """
    if node_type not in TIPOS_NODO:
        return {'ok': False, 'error': f'Tipo de nodo desconocido: {node_type}'}

    # Nodos de datos puros — no requieren ejecución IA
    if node_type in _NODOS_DATOS:
        contenido = node_data.get('content', node_data.get('texto', ''))
        return {
            'ok': True,
            'resultado': contenido,
            'tipo': node_type,
            'tokens_usados': 0,
        }

    # Nodo terminal — crea ContentProposal
    if node_type == _NODO_TERMINAL:
        return _ejecutar_resultado_final(proyecto_id, node_key, node_data, input_context)

    # Dirección artística — delega al servicio especializado
    if node_type == 'direccion_artistica':
        return _ejecutar_direccion_artistica(
            proyecto_id=proyecto_id,
            node_key=node_key,
            node_data=node_data,
            input_context=input_context,
            instruccion_adicional=instruccion_adicional,
        )

    # Nodos IA
    if node_type in _NODOS_IA:
        return _ejecutar_nodo_ia(
            proyecto_id=proyecto_id,
            node_key=node_key,
            node_type=node_type,
            node_data=node_data,
            input_context=input_context,
            instruccion_adicional=instruccion_adicional,
        )

    return {'ok': False, 'error': f'No hay executor para tipo: {node_type}'}


def _get_brand_context() -> str:
    """Carga BrandConfig como string de contexto para los prompts."""
    try:
        from app.models.content_pipeline import BrandConfig
        brand = BrandConfig.get_current()
        beneficios = '\n'.join(f'  - {b}' for b in brand.benefits_list[:6])
        prohibidos = '\n'.join(f'  - {p}' for p in brand.claims_list[:5])
        return (
            f"MARCA: QoriCash\n"
            f"BENEFICIOS VERIFICADOS:\n{beneficios}\n"
            f"AFIRMACIONES PROHIBIDAS:\n{prohibidos}\n"
            f"TONO: {brand.tone_guide or 'Profesional, cercano, español peruano. Máx 2 emojis por publicación.'}"
        )
    except Exception:
        return "MARCA: QoriCash — Casa de cambio digital peruana registrada en la SBS."


def _get_market_context_text() -> str:
    """
    Obtiene datos de mercado reales para enriquecer nodos del pilar 'mercados'.
    Retorna texto vacío si no hay datos disponibles — no falla nunca.
    """
    try:
        from app.services.content.creative_assistant import obtener_contexto_mercado, _contexto_mercado_para_prompt
        mkt = obtener_contexto_mercado()
        return _contexto_mercado_para_prompt(mkt)
    except Exception:
        return ""


def _build_prompt_para_nodo(
    node_type: str,
    node_data: dict,
    input_context: dict,
    instruccion_adicional: str,
    brand_context: str,
    market_context: str = '',
) -> str:
    """Construye el prompt específico para cada tipo de nodo."""

    # Texto de inputs conectados
    inputs_text = ''
    if input_context:
        partes = []
        for key, val in input_context.items():
            if val and str(val).strip():
                partes.append(f'[{key}]: {str(val)[:800]}')
        inputs_text = '\n\n'.join(partes) if partes else ''

    extra = f'\nINSTRUCCIÓN ADICIONAL: {instruccion_adicional}' if instruccion_adicional else ''

    # Incluir contexto de mercado en nodos relevantes
    mkt_section = f'\n{market_context}\n' if market_context and node_type in (
        'investigacion', 'concepto_creativo', 'texto_publicacion',
        'carrusel', 'asistente_ia'
    ) else ''

    if node_type == 'investigacion':
        tema = node_data.get('tema', inputs_text or 'mercado cambiario peruano')
        return f"""{brand_context}
{mkt_section}
Eres el Investigador de QoriCash. Investiga el siguiente tema y proporciona:
1. Resumen del contexto actual (3-5 puntos clave)
2. Datos relevantes y verificables (con fuentes si las tienes)
3. Implicancias para el tipo de cambio sol/dólar o para los clientes de QoriCash
4. Ángulos de contenido que se podrían desarrollar (3 sugerencias específicas)

TEMA: {tema}
{extra}

Responde de forma estructurada y profesional. No inventes cifras — si citas datos del mercado, usa los provistos arriba o indica que son estimados."""

    elif node_type == 'concepto_creativo':
        return f"""{brand_context}
{mkt_section}
Eres el Director Creativo de QoriCash. Basándote en el siguiente contexto,
desarrolla un concepto creativo completo para una publicación:

CONTEXTO:
{inputs_text or node_data.get('idea', 'publicación para QoriCash')}

Entrega:
1. CONCEPTO: Idea central en 1-2 oraciones
2. ÁNGULO CREATIVO: Enfoque diferenciador (por qué esto es relevante HOY)
3. TONO: Cómo hablar (formal/cercano/educativo/emocional)
4. AUDIENCIA: A quién va dirigido específicamente
5. MENSAJE CLAVE: La única idea que debe quedar en la mente
6. FORMATO RECOMENDADO: (post/carrusel/reel/video) + red social específica
7. RESTRICCIONES: Qué evitar en este contenido
{extra}"""

    elif node_type == 'asistente_ia':
        pregunta = node_data.get('pregunta', instruccion_adicional or '¿Cómo puedo ayudarte?')
        return f"""{brand_context}
{mkt_section}
Eres el asistente creativo de QoriCash. Tienes acceso al siguiente contexto del proyecto:

CONTEXTO DEL PROYECTO:
{inputs_text or 'Sin contexto adicional aún.'}

PREGUNTA/SOLICITUD:
{pregunta}

Responde de forma útil, creativa y alineada con la identidad de QoriCash.
Puedes sugerir ideas, proponer mejoras, explorar ángulos diferentes o responder preguntas."""

    elif node_type == 'texto_publicacion':
        red = node_data.get('red_social', 'instagram')
        reglas = {
            'linkedin': 'Tono profesional, párrafos cortos separados por líneas en blanco, sin emojis excesivos, hasta 1300 caracteres. Primera línea: inicio de idea interesante.',
            'instagram': 'Primera línea: gancho que detenga el scroll (máx 125 chars). Párrafos cortos 1-3 líneas. Máx 3-4 emojis. Hashtags al final. Hasta 2200 caracteres.',
            'facebook': 'Conversacional, directo, hasta 500 caracteres óptimos. Pregunta al final si aplica.',
        }.get(red, 'Adaptar al formato de la red especificada.')

        return f"""{brand_context}
{mkt_section}
Eres el Editor de Contenido de QoriCash. Redacta el texto final para una publicación en {red.upper()}.

CONTEXTO Y CONCEPTO:
{inputs_text or node_data.get('concepto', 'publicación para QoriCash')}

REGLAS PARA {red.upper()}:
{reglas}

REGLAS GENERALES:
- No inventar datos ni cotizaciones
- Incluir CTA si corresponde al pilar comercial
- Español peruano, sin tecnicismos sin explicación
- Máximo 2 emojis por publicación
{extra}

Entrega SOLO el texto de la publicación, listo para copiar y publicar."""

    elif node_type == 'carrusel':
        return f"""{brand_context}
{mkt_section}
Eres el Creativo de QoriCash. Diseña el contenido de un carrusel educativo para Instagram.

TEMA:
{inputs_text or node_data.get('tema', 'educación financiera')}

Estructura:
- Slide 1 (PORTADA): Título gancho + subtítulo
- Slides 2-5 (CONTENIDO): Un punto clave por slide. Título + 2-3 líneas de texto.
- Slide final (CTA): Llamado a la acción hacia QoriCash

Responde con esta estructura JSON:
{{
  "titulo_carrusel": "...",
  "slides": [
    {{"numero": 1, "tipo": "portada", "titulo": "...", "subtitulo": "...", "texto": ""}},
    {{"numero": 2, "tipo": "contenido", "titulo": "...", "subtitulo": "", "texto": "..."}},
    {{"numero": 3, "tipo": "contenido", "titulo": "...", "subtitulo": "", "texto": "..."}},
    {{"numero": 4, "tipo": "contenido", "titulo": "...", "subtitulo": "", "texto": "..."}},
    {{"numero": 5, "tipo": "contenido", "titulo": "...", "subtitulo": "", "texto": "..."}},
    {{"numero": 6, "tipo": "cta", "titulo": "...", "subtitulo": "...", "texto": ""}}
  ]
}}
{extra}

Responde SOLO con el JSON."""

    elif node_type == 'prompt_imagen':
        estilo = node_data.get('estilo', 'fotográfico profesional')
        return f"""{brand_context}

Eres el Director de Arte de QoriCash. Genera un prompt profesional para crear una imagen.

CONCEPTO/CONTEXTO:
{inputs_text or node_data.get('concepto', 'imagen corporativa QoriCash')}

ESTILO DESEADO: {estilo}

Entrega:
1. DESCRIPCIÓN EN ESPAÑOL: Qué debe mostrar la imagen (para el equipo)
2. PROMPT EN INGLÉS: Optimizado para herramientas de IA (Firefly, DALL-E, Midjourney)
   - Incluir: sujeto, composición, iluminación, estilo, atmósfera, colores
3. NEGATIVE PROMPT EN INGLÉS: Elementos a evitar
4. ESPECIFICACIONES: Formato recomendado (16:9, 1:1, 4:5) + resolución
{extra}"""

    elif node_type == 'guion_audiovisual':
        duracion = node_data.get('duracion', '60 segundos')
        return f"""{brand_context}

Eres el Guionista Audiovisual de QoriCash. Escribe un guion para un video de {duracion}.

CONCEPTO:
{inputs_text or node_data.get('concepto', 'video institucional QoriCash')}

Responde con este JSON:
{{
  "titulo": "...",
  "duracion_total": "{duracion}",
  "formato": "vertical 9:16",
  "narrativa_general": "...",
  "escenas": [
    {{
      "numero": 1,
      "duracion": "5s",
      "descripcion_visual": "...",
      "dialogo_voz": "...",
      "texto_pantalla": "...",
      "musica_ambiente": "...",
      "movimiento_camara": "..."
    }}
  ],
  "cta_final": "...",
  "elementos_a_evitar": ["..."]
}}
{extra}

Responde SOLO con el JSON."""

    elif node_type == 'storyboard':
        return f"""{brand_context}

Eres el Director Visual de QoriCash. Basándote en el guion, crea el storyboard.

GUION:
{inputs_text or node_data.get('guion', 'video QoriCash')}

Responde con este JSON:
{{
  "escenas": [
    {{
      "numero": 1,
      "descripcion_visual": "Plano detallado: qué se ve, composición, profundidad",
      "angulo_camara": "frontal / picado / contrapicado / perfil",
      "movimiento": "estático / paneo / dolly in / travelling",
      "iluminacion": "natural cálida / estudio / golden hour / contraluz",
      "colores_dominantes": ["descripción"],
      "elementos_clave": ["qué debe destacar"],
      "texto_en_pantalla": "...",
      "continuidad": "cómo conecta con la escena anterior"
    }}
  ],
  "paleta_general": "descripción de la estética visual del video",
  "referencias_esteticas": ["referencia 1", "referencia 2"]
}}
{extra}

Responde SOLO con el JSON."""

    elif node_type == 'prompt_video':
        return f"""{brand_context}

Eres el experto en prompts audiovisuales de QoriCash para herramientas de generación de video IA
(Google Flow, Runway, Kling, Pika). Basándote en el storyboard o guion:

STORYBOARD/GUION:
{inputs_text or node_data.get('storyboard', 'video QoriCash')}

Para cada escena genera:
1. PROMPT EN ESPAÑOL: Descripción para el equipo
2. PROMPT EN INGLÉS: Optimizado para herramientas de generación

Responde con este JSON:
{{
  "concepto_general": "...",
  "escenas": [
    {{
      "numero": 1,
      "prompt_es": "...",
      "prompt_en": "A professional shot of... cinematic lighting...",
      "aspect_ratio": "9:16",
      "duracion_estimada": "5s",
      "elementos_evitar": ["text overlay", "logos"]
    }}
  ],
  "prompt_imagen_referencia_en": "Still frame reference: ...",
  "notas_produccion": "..."
}}
{extra}

Responde SOLO con el JSON."""

    elif node_type == 'variante':
        tipo_variante = node_data.get('tipo_variante', 'tono alternativo')
        opciones = "tono más directo, tono más educativo, versión más corta, versión más emocional, enfoque diferente"
        return f"""{brand_context}

Eres el Editor de QoriCash. Crea una variante alternativa del siguiente contenido.

CONTENIDO ORIGINAL:
{inputs_text or node_data.get('original', '')}

TIPO DE VARIANTE: {tipo_variante}
(Opciones disponibles: {opciones})

REGLAS DE PRESERVACIÓN — obligatorias, sin excepciones:
- Conserva TODOS los hechos, cifras, porcentajes, fechas y tipos de cambio del original exactamente como aparecen.
- Conserva la audiencia objetivo y la plataforma indicada en el original.
- Conserva el alcance del mensaje: si el original habla de empresas importadoras, la variante también habla de empresas importadoras.
- Conserva las fuentes citadas (si las hay).
- NO añadas datos, afirmaciones o beneficios que no estén en el original.

LO QUE SÍ PUEDES CAMBIAR:
- Tono (más directo, más educativo, más cercano, más formal).
- Estructura y orden de las ideas.
- Longitud de los párrafos y oraciones.
- Apertura y cierre del texto.

Entrega la variante completa lista para usar. No expliques los cambios, solo entrega el contenido final.
{extra}"""

    elif node_type == 'adapt_instagram':
        return f"""{brand_context}

Adapta el siguiente contenido para Instagram.

CONTENIDO BASE:
{inputs_text or node_data.get('contenido', '')}

REGLAS INSTAGRAM:
- Primera línea: gancho que detenga el scroll (máx 125 chars antes del "más")
- Párrafos cortos: 1-3 líneas máximo
- Emojis: máx 3-4, solo si refuerzan el mensaje
- Hashtags: 5-10 al final, mezcla de amplios (#finanzas) y específicos (#cambiodolar)
- Longitud total: 150-500 palabras ideal
- CTA al final: claro y directo
{extra}

Responde con el texto completo listo para publicar en Instagram."""

    elif node_type == 'adapt_facebook':
        return f"""{brand_context}

Adapta el siguiente contenido para Facebook.

CONTENIDO BASE:
{inputs_text or node_data.get('contenido', '')}

REGLAS FACEBOOK:
- Tono conversacional y cercano
- Párrafos cortos y directos
- Longitud ideal: 100-300 palabras
- Una pregunta al final para generar comentarios (si aplica)
- Pocos hashtags (1-3 máximo)
{extra}

Responde con el texto completo listo para publicar en Facebook."""

    elif node_type == 'adapt_linkedin':
        return f"""{brand_context}

Adapta el siguiente contenido para LinkedIn.

CONTENIDO BASE:
{inputs_text or node_data.get('contenido', '')}

REGLAS LINKEDIN:
- Tono profesional pero humano
- Primera línea: inicio de idea que genera curiosidad (sin "clickbait")
- Estructura: idea → desarrollo → aprendizaje/reflexión → CTA
- Párrafos de 1-3 líneas con espacio visual entre ellos
- Longitud: 500-1200 palabras para mayor alcance orgánico
- 3-5 hashtags al final
- Audiencia: profesionales de finanzas, tesorería, gerencia general
{extra}

Responde con el texto completo listo para publicar en LinkedIn."""

    elif node_type == 'revision':
        return f"""{brand_context}

Eres el Revisor Editorial de QoriCash. Evalúa el siguiente contenido.

CONTENIDO A REVISAR:
{inputs_text or node_data.get('contenido', '')}

Evalúa con SI/NO y una observación breve cada criterio:
1. VERACIDAD: ¿Los datos son verificables o se indica que son estimados?
2. VIGENCIA: ¿La información es actual y relevante para hoy?
3. COHERENCIA DE MARCA: ¿Usa el tono correcto y evita términos prohibidos de BrandConfig?
4. CLARIDAD: ¿Un lector no especializado entiende el mensaje?
5. ORIGINALIDAD: ¿No es una paráfrasis literal de otra fuente?
6. CALIDAD EDITORIAL: ¿Ortografía, gramática y redacción son correctas?
7. ADAPTACIÓN A RED: ¿El formato respeta las mejores prácticas de la plataforma?
8. AFIRMACIONES FINANCIERAS: ¿Evita promesas de rendimiento, garantías de tipo de cambio o cifras sin fuente?
9. UTILIDAD PRÁCTICA: ¿Aporta valor real al lector?
10. ALINEACIÓN CON QORICASH: ¿Contribuye al objetivo de posicionamiento?

REGLA DE APROBACIÓN — aplicar antes de escribir el JSON:
- Si VERACIDAD es NO → aprobado DEBE ser false y bloqueo DEBE describir el dato no respaldado.
- Si AFIRMACIONES FINANCIERAS es NO → aprobado DEBE ser false y bloqueo DEBE describir la afirmación problemática.
- Si COHERENCIA DE MARCA es NO → aprobado DEBE ser false y bloqueo DEBE describir la infracción.
- Si los tres criterios anteriores son SI pero otros criterios son NO → aprobado puede ser true con sugerencias de mejora.
- Cuando aprobado es false, bloqueo NUNCA puede ser null; debe indicar exactamente qué corregir.

Responde con este JSON:
{{
  "aprobado": false,
  "criterios": [
    {{"nombre": "VERACIDAD", "resultado": "SI", "observacion": "..."}}
  ],
  "resumen": "Una línea: qué tan listo está este contenido para publicar",
  "sugerencias": ["mejora 1", "mejora 2"],
  "bloqueo": null
}}

Nota: el valor de "aprobado" en el ejemplo es solo un marcador de posición; determínalo aplicando la regla anterior, no copiando el ejemplo.

Responde SOLO con el JSON."""

    # Fallback genérico
    return f"""{brand_context}

Genera el contenido para el nodo tipo '{node_type}' de QoriCash.

CONTEXTO:
{inputs_text or 'Sin contexto adicional.'}

{f'INSTRUCCIÓN: {instruccion_adicional}' if instruccion_adicional else ''}

Responde con el contenido solicitado."""


def _ejecutar_direccion_artistica(
    proyecto_id: int,
    node_key: str,
    node_data: dict,
    input_context: dict,
    instruccion_adicional: str,
) -> dict:
    """Delega la direccion artistica al art_direction_service."""
    try:
        from app.services.content.art_direction_service import generar_direccion_artistica
        from app.models.creative_project import CreativeProject
        from app.extensions import db

        # Bloquear la fila del proyecto serializa llamadas concurrentes al mismo
        # proyecto+nodo en PostgreSQL: la segunda espera hasta que la primera
        # confirme, garantizando que el SELECT de idempotencia vea la propuesta
        # ya creada. En SQLite la cláusula FOR UPDATE se omite silenciosamente;
        # la garantía real bajo concurrencia proviene de PostgreSQL.
        proyecto = (
            CreativeProject.query
            .filter_by(id=proyecto_id)
            .with_for_update()
            .first()
        )

        # Concepto: preferir input conectado, luego dato del nodo
        inputs_text = ''
        for val in input_context.values():
            if val and str(val).strip():
                inputs_text = str(val)[:1200]
                break
        concepto = inputs_text or node_data.get('texto', node_data.get('notas', '')) or 'concepto visual QoriCash'

        result = generar_direccion_artistica(
            concepto=concepto,
            proyecto=proyecto,
            instruccion=instruccion_adicional,
        )

        if result['ok']:
            # Guardar historial si había resultado previo
            prev = node_data.get('resultado', '')
            if prev and proyecto:
                prev_str = json.dumps(prev, ensure_ascii=False) if isinstance(prev, dict) else str(prev)
                proyecto.add_resultado_historico(node_key, prev_str[:5000])
                db.session.commit()

            return {
                'ok':           True,
                'resultado':    result['resultado'],
                'tipo':         'direccion_artistica',
                'tokens_usados': result.get('tokens_usados', 0),
            }
        return {'ok': False, 'error': result.get('error', 'Error desconocido'), 'tipo': 'direccion_artistica', 'tokens_usados': 0}

    except Exception as e:
        log.error(f'[Canvas] Error en direccion_artistica proyecto={proyecto_id}: {e}', exc_info=True)
        return {'ok': False, 'error': str(e), 'tipo': 'direccion_artistica', 'tokens_usados': 0}


# Criterios del nodo `revision` que bloquean la aprobación si resultan en "NO".
# Si el modelo devuelve aprobado:true pero alguno de estos criterios es "NO",
# el servicio corrige la respuesta antes de devolverla al frontend.
_CRITERIOS_BLOQUEANTES = frozenset({
    'VERACIDAD',
    'AFIRMACIONES FINANCIERAS',
    'COHERENCIA DE MARCA',
})


def _enforce_revision_rules(resultado: Any) -> Any:
    """
    Validación en código de las reglas de aprobación del nodo `revision`.
    Se aplica DESPUÉS de parsear la respuesta del modelo.

    Solo actúa cuando el modelo declara aprobado:true. Si aprobado ya es False,
    la respuesta se devuelve sin modificar.

    Reglas (en orden de evaluación):
    1. Si resultado no es un dict → devolver sin cambios.
    2. Si aprobado no es True → devolver sin cambios.
    3. Si criterios no es una lista no vacía → forzar aprobado:False, bloqueo con motivo.
    4. Si falta cualquier criterio crítico en la lista → forzar aprobado:False, bloqueo con motivo.
    5. Si algún criterio crítico tiene resultado no interpretable (no "SI"/"NO")
       → forzar aprobado:False, bloqueo con motivo.
    6. Si algún criterio crítico tiene resultado "NO" → forzar aprobado:False, bloqueo con motivo.
    7. Si los tres criterios críticos están presentes y en "SI" → aprobado:True sin cambios.

    En todos los rechazos: si el modelo ya proporcionó un bloqueo descriptivo, se respeta.
    Contrato de salida sin cambios: {aprobado, criterios, resumen, sugerencias, bloqueo}
    """
    if not isinstance(resultado, dict):
        return resultado

    # Solo intervenir cuando el modelo declara aprobación
    if not resultado.get('aprobado', False):
        return resultado

    def _rechazar(motivo: str) -> dict:
        copia = dict(resultado)
        copia['aprobado'] = False
        if not copia.get('bloqueo'):
            copia['bloqueo'] = motivo
        return copia

    criterios = resultado.get('criterios')

    # Regla 3: criterios ausentes o vacíos
    if not isinstance(criterios, list) or len(criterios) == 0:
        return _rechazar(
            'Revisión incompleta: falta la evaluación de criterios. Repetir la revisión.'
        )

    # Construir mapa nombre_crítico → resultado interpretado ('SI'|'NO'|None)
    evaluados: dict = {}
    for c in criterios:
        if not isinstance(c, dict):
            continue
        nombre = str(c.get('nombre', '')).upper().strip()
        if nombre in _CRITERIOS_BLOQUEANTES:
            val = str(c.get('resultado', '')).upper().strip()
            evaluados[nombre] = val if val in ('SI', 'NO') else None

    # Regla 4: algún criterio crítico ausente
    faltantes = [n for n in _CRITERIOS_BLOQUEANTES if n not in evaluados]
    if faltantes:
        return _rechazar(
            f'Revisión incompleta: criterio(s) crítico(s) sin evaluar: '
            f'{", ".join(sorted(faltantes))}. Repetir la revisión.'
        )

    # Regla 5: algún criterio crítico con resultado no interpretable
    no_interpretables = [n for n, v in evaluados.items() if v is None]
    if no_interpretables:
        return _rechazar(
            f'Revisión incompleta: resultado no interpretable en criterio(s): '
            f'{", ".join(sorted(no_interpretables))}. Repetir la revisión.'
        )

    # Regla 6: algún criterio crítico en "NO"
    fallidos = [n for n, v in evaluados.items() if v == 'NO']
    if fallidos:
        return _rechazar(
            f'Criterio(s) bloqueante(s) no superado(s): {", ".join(sorted(fallidos))}. '
            'Corregir antes de publicar.'
        )

    # Regla 7: los tres criterios críticos están en "SI" → aprobación válida
    return resultado


def _ejecutar_nodo_ia(
    proyecto_id: int,
    node_key: str,
    node_type: str,
    node_data: dict,
    input_context: dict,
    instruccion_adicional: str,
) -> dict:
    """Ejecuta un nodo que requiere llamada IA."""
    try:
        from app.services.ai.client import ask_with_usage, SONNET, AnthropicCreditsError, AnthropicOverloadError
        from app.models.creative_project import CreativeProject
        from app.extensions import db

        brand_context = _get_brand_context()

        # Obtener contexto de mercado para nodos que lo usan
        market_ctx = ''
        if node_type in ('investigacion', 'concepto_creativo', 'texto_publicacion', 'carrusel'):
            market_ctx = _get_market_context_text()

        prompt = _build_prompt_para_nodo(
            node_type, node_data, input_context, instruccion_adicional,
            brand_context, market_context=market_ctx,
        )

        texto, in_tok, out_tok = ask_with_usage(
            prompt=prompt,
            system='',
            model=SONNET,
            max_tokens=3000,
        )
        tokens_total = in_tok + out_tok

        # Para nodos JSON, intentar parsear
        resultado_parsed = texto
        _NODOS_JSON = {'carrusel', 'guion_audiovisual', 'storyboard', 'prompt_video', 'revision'}
        if node_type in _NODOS_JSON:
            try:
                clean = texto
                # Limpiar bloques markdown
                if '```' in clean:
                    import re
                    m = re.search(r'```(?:json)?\s*([\s\S]+?)```', clean)
                    if m:
                        clean = m.group(1).strip()
                    else:
                        clean = clean.replace('```json', '').replace('```', '').strip()
                resultado_parsed = json.loads(clean)
            except Exception:
                pass  # Dejar como texto si no parsea

        # Validación en código: corregir respuestas contradictorias del nodo revision
        if node_type == 'revision' and isinstance(resultado_parsed, dict):
            resultado_parsed = _enforce_revision_rules(resultado_parsed)

        # Guardar versión anterior en historial antes de sobrescribir
        try:
            proyecto = db.session.get(CreativeProject, proyecto_id)
            if proyecto:
                contenido_prev = node_data.get('resultado', '')
                if contenido_prev:
                    if isinstance(contenido_prev, dict):
                        contenido_prev = json.dumps(contenido_prev, ensure_ascii=False)
                    proyecto.add_resultado_historico(node_key, str(contenido_prev)[:5000])
                    db.session.commit()
        except Exception as e_hist:
            log.debug(f'[Canvas] No se pudo guardar historial nodo {node_key}: {e_hist}')

        return {
            'ok':           True,
            'resultado':    resultado_parsed,
            'tipo':         node_type,
            'tokens_usados': tokens_total,
        }

    except Exception as e:
        from app.services.ai.client import AnthropicCreditsError, AnthropicOverloadError
        if isinstance(e, AnthropicCreditsError):
            log.warning(f'[Canvas] Sin créditos API — nodo {node_type}/{node_key}')
            return {'ok': False, 'error': str(e), 'tipo': node_type, 'tokens_usados': 0,
                    'error_tipo': 'sin_creditos'}
        if isinstance(e, AnthropicOverloadError):
            log.warning(f'[Canvas] API sobrecargada — nodo {node_type}/{node_key}')
            return {'ok': False, 'error': str(e), 'tipo': node_type, 'tokens_usados': 0,
                    'error_tipo': 'sobrecargada'}
        log.error(f'[Canvas] Error ejecutando nodo {node_type}/{node_key}: {e}', exc_info=True)
        return {
            'ok':           False,
            'error':        str(e),
            'tipo':         node_type,
            'tokens_usados': 0,
        }


def _ejecutar_resultado_final(
    proyecto_id: int,
    node_key: str,
    node_data: dict,
    input_context: dict,
) -> dict:
    """
    Nodo terminal: crea un ContentProposal con el contenido del nodo.
    No aprueba automáticamente — deja en status='borrador' para revisión manual.

    Idempotente por (proyecto_id, nodo_origen): si ya existe una propuesta
    activa (no archivada) para este proyecto+nodo, actualiza su contenido y
    la devuelve en lugar de crear un duplicado. Esto protege contra retries
    causados por pérdida de respuesta en el cliente.
    """
    try:
        from app.models.content_proposal import ContentProposal
        from app.models.creative_project import CreativeProject
        from app.extensions import db
        from app.utils.formatters import now_peru

        proyecto = db.session.get(CreativeProject, proyecto_id)

        # Recopilar contenido del input
        contenido = ''
        for val in input_context.values():
            if val and str(val).strip():
                contenido = str(val)
                break

        # Si no hay input, usar el contenido del nodo mismo
        if not contenido:
            contenido = node_data.get('contenido', node_data.get('texto', ''))

        red_social = node_data.get('red_social', 'instagram')
        formato = node_data.get('formato', 'post')
        pilar = node_data.get('pilar') or (proyecto.pilar if proyecto else 'marca')

        network_map = {
            'instagram': 'instagram',
            'facebook':  'facebook',
            'linkedin':  'linkedin',
            'whatsapp':  'instagram',
            'youtube':   'reel',
        }
        network = network_map.get(red_social, 'instagram')

        # Idempotencia: buscar propuesta existente no archivada para este nodo
        existente = ContentProposal.query.filter_by(
            proyecto_id = proyecto_id,
            nodo_origen = node_key,
        ).filter(ContentProposal.status != 'archivado').first()

        if existente:
            # Actualizar contenido (el usuario puede haber modificado el nodo)
            existente.text_body   = contenido[:5000] if contenido else ''
            existente.topic       = node_data.get('titulo', proyecto.nombre if proyecto else 'Sin título')[:200]
            existente.network     = network
            existente.red_social  = red_social
            existente.formato     = formato
            existente.pilar       = pilar
            existente.updated_at  = now_peru()
            db.session.commit()
            p = existente
            log.info(f'[Canvas] resultado_final: propuesta existente #{p.id} actualizada (proyecto={proyecto_id}, nodo={node_key})')
        else:
            p = ContentProposal(
                network     = network,
                text_body   = contenido[:5000] if contenido else '',
                topic       = node_data.get('titulo', proyecto.nombre if proyecto else 'Sin título')[:200],
                status      = 'borrador',
                pipeline_id = None,
                proyecto_id = proyecto_id,
                pilar       = pilar,
                red_social  = red_social,
                formato     = formato,
                nodo_origen = node_key,
            )
            db.session.add(p)
            db.session.commit()

        return {
            'ok': True,
            'resultado': {
                'propuesta_id': p.id,
                'mensaje': (
                    f'Propuesta #{p.id} creada en estado Borrador. '
                    f'Revísala en /contenido/{p.id} antes de aprobar.'
                ),
                'url': f'/contenido/{p.id}',
            },
            'tipo': 'resultado_final',
            'tokens_usados': 0,
        }

    except Exception as e:
        log.error(f'[Canvas] Error en resultado_final proyecto={proyecto_id}: {e}', exc_info=True)
        return {'ok': False, 'error': str(e), 'tipo': 'resultado_final', 'tokens_usados': 0}


# ── Chat con el proyecto ───────────────────────────────────────────────────────

def chat_con_proyecto(
    proyecto_id: int,
    mensaje: str,
    node_key: str = None,
    historial_externo: list = None,
) -> dict:
    """
    Chat con el Director Creativo en el contexto de un proyecto.
    Delega a creative_assistant.chat_director_creativo().

    Args:
        proyecto_id: ID del CreativeProject
        mensaje: Pregunta o solicitud del usuario
        node_key: Clave del nodo activo (para contexto específico), o None para contexto global
        historial_externo: Historial enviado desde el cliente (complementa el guardado en DB)

    Returns:
        {'ok': bool, 'respuesta': str, 'tipo': str, 'payload': dict|None, 'tokens': int, 'error': str}
    """
    try:
        from app.services.content.creative_assistant import chat_director_creativo
        from app.models.creative_project import CreativeProject
        from app.extensions import db

        proyecto = db.session.get(CreativeProject, proyecto_id)
        if not proyecto:
            return {'ok': False, 'error': 'Proyecto no encontrado', 'respuesta': '', 'tipo': 'texto', 'payload': None, 'tokens': 0}

        return chat_director_creativo(
            mensaje=mensaje,
            proyecto=proyecto,
            historial=historial_externo,
            node_key=node_key,
        )

    except Exception as e:
        log.error(f'[Canvas] Error en chat proyecto={proyecto_id}: {e}', exc_info=True)
        return {'ok': False, 'error': str(e), 'respuesta': '', 'tipo': 'texto', 'payload': None, 'tokens': 0}
